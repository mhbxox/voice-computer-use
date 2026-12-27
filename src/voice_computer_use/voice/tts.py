"""Local offline TTS: Piper (English/Persian voices) with spd-say/espeak fallback.

Supports enable/disable toggle, script-aware voice selection (Persian vs English),
selected voice in Settings, cancel/overlap, and echo-guard callbacks.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from voice_computer_use.config.settings import load_settings

_PERSIAN_RE = re.compile(r"[\u0600-\u06FF]")
VOICE_CHOICES = [
    "auto", "fa_IR-amir-medium", "fa_IR-reza_ibrahim-medium",
    "en_US-lessac-medium", "fa", "en",
]


def has_persian(text: str) -> bool:
    return bool(_PERSIAN_RE.search(text or ""))


def piper_bin() -> str | None:
    found = shutil.which("piper")
    if found:
        return found
    for cand in (Path(sys.executable).parent / "piper",
                 Path.home() / ".local/bin/piper"):
        if cand.exists() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def _voice_dirs() -> list[Path]:
    dirs = []
    if os.environ.get("PIPER_VOICES_DIR"):
        dirs.append(Path(os.environ["PIPER_VOICES_DIR"]).expanduser())
    dirs += [Path.home() / ".local/share/piper-voices", Path("/usr/share/piper-voices")]
    return dirs


def resolve_piper_voice(settings: dict | None = None, text: str = "") -> Path | None:
    """Find an available Piper .onnx voice file, preferring Persian for Persian text."""
    cfg = settings or load_settings()
    voice = str(cfg.get("tts", {}).get("voice", "auto") or "auto")
    is_fa = has_persian(text)

    def find(name: str) -> Path | None:
        if not name or name in ("auto", "fa", "en", "en-us", "en-gb"):
            return None
        raw = Path(os.path.expanduser(name))
        candidates = [raw]
        if raw.suffix != ".onnx":
            candidates.insert(0, raw.with_suffix(".onnx"))
        for base in _voice_dirs():
            candidates.append(base / name)
            if not name.endswith(".onnx"):
                candidates.append(base / f"{name}.onnx")
        for c in candidates:
            if c.exists() and c.is_file():
                return c
        return None

    preferred: list[str] = []
    if voice not in ("auto", "fa", "en", "en-us", "en-gb"):
        preferred.append(voice)
    if is_fa or voice == "fa":
        preferred += ["fa_IR-amir-medium", "fa_IR-reza_ibrahim-medium",
                      "fa_IR-ganji-medium"]
    else:
        preferred += ["en_US-lessac-medium", "en_GB-alan-medium"]
    for name in preferred:
        p = find(name)
        if p:
            return p
    # fallback: any available voice in dirs (prefer fa_ for Persian, en_ otherwise)
    if text and not is_fa and voice in ("auto", ""):
        return None  # let non-Persian text use spd-say/espeak if no English Piper voice
    if text and not is_fa and voice in ("en", "en-us", "en-gb"):
        return None  # explicit English voice without an English Piper model
    available: list[Path] = []
    for base in _voice_dirs():
        if base.is_dir():
            available += sorted(base.glob("*.onnx"))
    if available:
        if is_fa or voice == "fa" or not text:
            fa = [p for p in available if p.name.startswith("fa")]
            if fa:
                return fa[0]
            if not text:
                return available[0]
        en = [p for p in available if p.name.startswith("en")]
        if en:
            return en[0]
    return None


def available_engine(settings: dict | None = None, text: str = "") -> str | None:
    cfg = settings or load_settings()
    tcfg = cfg.get("tts", {})
    eng = str(tcfg.get("engine", "auto") or "auto").lower()
    if eng in ("auto", "piper"):
        if piper_bin() and resolve_piper_voice(cfg, text) is not None:
            return "piper"
    if shutil.which("spd-say"):
        return "spd-say"
    if shutil.which("espeak-ng"):
        return "espeak-ng"
    if shutil.which("espeak"):
        return "espeak"
    return None


def _spd_language(cfg: dict, text: str) -> str:
    voice = str(cfg.get("tts", {}).get("voice", "auto") or "auto").lower()
    if voice.startswith("fa") or voice in ("auto", ""):
        return "fa" if has_persian(text) or voice.startswith("fa") else "en"
    if voice.startswith("en-"):
        return voice
    if voice == "en":
        return "en"
    return "fa" if has_persian(text) else "en"


def list_voices() -> list[str]:
    """Voice choices exposed to UI/CLI."""
    voices = list(VOICE_CHOICES)
    for base in _voice_dirs():
        if base.is_dir():
            for p in sorted(base.glob("*.onnx")):
                name = p.stem
                if name not in voices:
                    voices.append(name)
    return voices


def voice_choices() -> list[str]:
    return list_voices()


class TTSWorker:
    """Single background TTS thread; new speech cancels current speech."""

    def __init__(self, on_start=None, on_done=None):
        self.on_start = on_start
        self.on_done = on_done
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._text = ""
        self._seq = 0
        self._proc: subprocess.Popen | None = None
        self._stop = False
        self._thread: threading.Thread | None = None

    def _ensure(self):
        if self._thread is None or not self._thread.is_alive():
            self._stop = False
            self._thread = threading.Thread(target=self._run, daemon=True, name="tts-worker")
            self._thread.start()

    def speak(self, text: str, on_start=None, on_done=None) -> None:
        text = (text or "").strip()
        if not text:
            return
        with self._lock:
            self._seq += 1
            self._text = text
            self._start_cb = on_start
            self._done_cb = on_done
        self._ensure()
        self._cancel_current()
        self._wake.set()

    def _cancel_current(self):
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        if shutil.which("spd-say"):
            try:
                subprocess.run(["spd-say", "-C"], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=1)
            except Exception:
                pass

    def stop(self) -> None:
        with self._lock:
            self._seq += 1
            self._text = ""
        self._cancel_current()

    def shutdown(self) -> None:
        self._stop = True
        self.stop()
        self._wake.set()

    def _run(self):
        while not self._stop:
            self._wake.wait(timeout=0.5)
            self._wake.clear()
            if self._stop:
                break
            with self._lock:
                text = self._text
                seq = self._seq
                start_cb = getattr(self, "_start_cb", None)
                done_cb = getattr(self, "_done_cb", None)
                self._text = ""
            if not text:
                continue
            cfg = load_settings()
            if not cfg.get("tts", {}).get("enabled", False):
                continue
            if start_cb:
                try:
                    start_cb()
                except Exception:
                    pass
            try:
                self._speak_blocking(text, cfg)
            except Exception:
                pass
            with self._lock:
                is_latest = (seq == self._seq)
            if is_latest:
                if done_cb:
                    try:
                        done_cb()
                    except Exception:
                        pass
                if self.on_done:
                    try:
                        self.on_done()
                    except Exception:
                        pass

    def _play_file(self, wav: str) -> None:
        player = shutil.which("pw-play") or shutil.which("paplay") or shutil.which("aplay")
        if not player:
            return
        proc = subprocess.Popen([player, wav], stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        self._proc = proc
        try:
            proc.wait(timeout=90)
        except subprocess.TimeoutExpired:
            try:
                proc.terminate()
            except Exception:
                pass

    def _speak_piper(self, text: str, cfg: dict, voice_path: Path) -> None:
        piper = piper_bin()
        if not piper:
            return
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            wav = tf.name
        try:
            rate = float(cfg.get("tts", {}).get("rate", 0.0) or 0.0)
            cmd = [piper, "--model", str(voice_path), "--output-file", wav]
            if rate:
                length_scale = max(0.6, min(1.8, 1.0 - (rate / 100.0) * 0.35))
                cmd += ["--length-scale", f"{length_scale:.2f}"]
            r = subprocess.run(cmd, input=text, capture_output=True, text=True, timeout=60)
            if r.returncode == 0 and Path(wav).exists() and Path(wav).stat().st_size > 100:
                self._play_file(wav)
        finally:
            try:
                os.unlink(wav)
            except Exception:
                pass

    def _speak_blocking(self, text: str, cfg: dict):
        tcfg = cfg.get("tts", {})
        engine = available_engine(cfg, text)
        if engine is None:
            return
        voice = str(tcfg.get("voice", "auto") or "auto")
        rate = float(tcfg.get("rate", 0.0) or 0.0)
        volume = float(tcfg.get("volume", 0.0) or 0.0)
        if engine == "piper":
            voice_path = resolve_piper_voice(cfg, text)
            if voice_path is not None:
                self._speak_piper(text, cfg, voice_path)
                return
        if engine == "spd-say":
            lang = _spd_language(cfg, text)
            args = ["spd-say", "-w", "-l", lang]
            if voice and voice not in ("auto", "en", "fa", "en-us", "en-gb") and not voice.startswith(("en_", "fa_")) and not voice.startswith("en-"):
                args = ["spd-say", "-w", "-y", voice]
            if rate:
                args += ["-r", str(int(max(-100, min(100, rate))))]
            if volume:
                args += ["-i", str(int(max(-100, min(100, volume))))]
            args.append(text)
        else:
            args = [engine, "-v", "fa" if has_persian(text) else "en", "-s", "150", text]
        proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._proc = proc
        try:
            proc.wait(timeout=90)
        except subprocess.TimeoutExpired:
            try:
                proc.terminate()
            except Exception:
                pass

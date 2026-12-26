"""Local offline TTS with enable/disable toggle, voice selection and cancel."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from voice_computer_use.config.settings import load_settings


def available_engine(settings: dict | None = None) -> str | None:
    cfg = settings or load_settings()
    tcfg = cfg.get("tts", {})
    eng = str(tcfg.get("engine", "auto") or "auto").lower()
    voice = str(tcfg.get("voice", "") or "")
    if eng in ("auto", "piper"):
        piper = shutil.which("piper")
        voice_path = Path(os.path.expanduser(voice)) if voice and (
            voice.endswith(".onnx") or os.sep in voice) else None
        if piper and voice_path and voice_path.exists():
            return "piper"
    if shutil.which("spd-say"):
        return "spd-say"
    if shutil.which("espeak-ng"):
        return "espeak-ng"
    if shutil.which("espeak"):
        return "espeak"
    return None


def list_voices() -> list[str]:
    """Voice choices exposed to UI. For spd-say we accept language or voice name."""
    voices = ["en", "en-us", "en-gb", "fa"]
    if shutil.which("spd-say"):
        try:
            r = subprocess.run(["spd-say", "-L"], capture_output=True, text=True, timeout=3)
            langs = set()
            for line in (r.stdout or "").splitlines()[1:80]:
                parts = line.split()
                if len(parts) >= 2 and len(parts[-2]) == 2 and parts[-2].islower():
                    langs.add(parts[-2])
            for lang in sorted(langs):
                if lang.startswith("en") or lang == "fa":
                    if lang not in voices:
                        voices.append(lang)
        except Exception:
            pass
    return voices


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

    def _speak_blocking(self, text: str, cfg: dict):
        tcfg = cfg.get("tts", {})
        engine = available_engine(cfg)
        if engine is None:
            return
        voice = str(tcfg.get("voice", "en") or "en")
        rate = float(tcfg.get("rate", 0.0) or 0.0)
        volume = float(tcfg.get("volume", 0.0) or 0.0)
        if engine == "piper":
            voice_path = Path(os.path.expanduser(voice))
            if not voice_path.exists():
                voice_path = Path.home() / ".local/share/piper-voices" / voice
            if not voice_path.exists():
                voice_path = voice_path.with_suffix(".onnx")
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                wav = tf.name
            try:
                r = subprocess.run(["piper", "--model", str(voice_path), "--output_file", wav],
                                   input=text, capture_output=True, text=True, timeout=30)
                if r.returncode == 0 and Path(wav).exists():
                    player = shutil.which("pw-play") or shutil.which("paplay") or shutil.which("aplay")
                    if player:
                        proc = subprocess.Popen([player, wav], stdout=subprocess.DEVNULL,
                                                stderr=subprocess.DEVNULL)
                        self._proc = proc
                        try:
                            proc.wait(timeout=60)
                        except subprocess.TimeoutExpired:
                            proc.terminate()
            finally:
                try:
                    os.unlink(wav)
                except Exception:
                    pass
            return
        if engine == "spd-say":
            args = ["spd-say", "-w", "-l", "en"]
            if voice and voice not in ("en", "default"):
                if voice.startswith("en-"):
                    args = ["spd-say", "-w", "-l", voice]
                elif voice == "fa":
                    args = ["spd-say", "-w", "-l", "fa"]
                else:
                    args = ["spd-say", "-w", "-y", voice]
            if rate:
                args += ["-r", str(int(max(-100, min(100, rate))))]
            if volume:
                args += ["-i", str(int(max(-100, min(100, volume))))]
            args.append(text)
        else:
            args = [engine, "-s", "150", text]
        proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self._proc = proc
        try:
            proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            try:
                proc.terminate()
            except Exception:
                pass

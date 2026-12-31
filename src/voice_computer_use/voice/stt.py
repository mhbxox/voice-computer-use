"""Local Persian/English STT.

Default engine: Telegram TinyASR (en-fa GGUF) through the local audio.cpp CLI.
Fallback engine: faster-whisper with the Persian fine-tuned turbo model (int8).

Engine selection can be overridden with ``STT_ENGINE=whisper`` (or ``auto`` /
``tinyasr``). TinyASR paths can be overridden with ``TINYASR_CLI`` and
``TINYASR_MODEL``.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

MODEL_ID = os.environ.get("STT_MODEL", "MohammadBeigi/faster-whisper-large-v3-turbo-persian-int8")
TINYASR_DEFAULT_MODEL = "~/.local/share/tinyasr/tinyasr-en-fa-q4_0.gguf"
TINYASR_DEFAULT_CLI = "~/app/audio.cpp/build/bin/audiocpp_cli"
INITIAL_PROMPT = (
    "اوپن کد، ابسیدین، بریو، جمینی، کلود، تلگرام، وی اس کد، افورت، پرامپت، سشن، "
    "تولتیپ، اینونتوری، کوئست لاگ، اسکیل، کرافتینگ، سورس، اکشن پوینت، ژورنال، "
    "OpenCode, Obsidian, Brave, Gemini, Claude, effort, prompt, session, model, "
    "tooltip, inventory, quest log, crafting, skill, skills, source, AP, action points, "
    "journal, map, Bottles, Steam, menu, settings, load, save, dialogue, trade, recipe, "
    "item, weapon, armor, Divinity Original Sin 2, Fort Joy, Kalias, tooltips"
)

_model = None
_model_cpu = None
_TRANSCRIBE_LOCK = threading.RLock()


def _load(device: str = "cuda"):
    global _model, _model_cpu
    from faster_whisper import WhisperModel
    if device == "cuda":
        if _model is None:
            _model = WhisperModel(MODEL_ID, device="cuda", compute_type="int8")
        return _model
    if _model_cpu is None:
        _model_cpu = WhisperModel(MODEL_ID, device="cpu", compute_type="int8")
    return _model_cpu


def _do_transcribe(m, path, language):
    segs, info = m.transcribe(str(path), language=language, beam_size=5, vad_filter=True,
                              initial_prompt=INITIAL_PROMPT)
    text = "".join(s.text for s in segs).strip()
    return text, (info.language if info else language)


def tinyasr_cli() -> str | None:
    """Return the audio.cpp CLI executable if available."""
    raw = os.environ.get("TINYASR_CLI")
    if raw:
        p = Path(os.path.expanduser(raw))
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
        return shutil.which(raw) or None
    cand = Path(os.path.expanduser(TINYASR_DEFAULT_CLI))
    if cand.is_file() and os.access(cand, os.X_OK):
        return str(cand)
    return shutil.which("audiocpp_cli")


def tinyasr_model() -> Path | None:
    """Return the TinyASR en-fa GGUF model path if available."""
    raw = os.environ.get("TINYASR_MODEL") or TINYASR_DEFAULT_MODEL
    p = Path(os.path.expanduser(raw))
    return p if p.is_file() else None


def tinyasr_available() -> bool:
    return bool(tinyasr_cli() and tinyasr_model())


def _use_tinyasr() -> bool:
    engine = (os.environ.get("STT_ENGINE") or os.environ.get("VOICE_STT_ENGINE") or "auto").strip().lower()
    if engine in ("whisper", "faster-whisper", "faster_whisper"):
        return False
    return tinyasr_available()


def _tinyasr_language(language: str | None) -> str:
    lang = (language or "fa").strip().lower()
    if lang.startswith("en"):
        return "en"
    if lang.startswith("fa") or lang.startswith("per"):
        return "fa"
    return "fa"


def _parse_tinyasr_output(stdout: str) -> str:
    text = ""
    for line in (stdout or "").splitlines():
        if line.startswith("text_output="):
            text = line[len("text_output="):].strip()
    return text


def _transcribe_tinyasr(path: str | Path, language: str | None):
    cli = tinyasr_cli()
    model = tinyasr_model()
    if not cli or not model:
        raise RuntimeError("TinyASR CLI or model not found")
    lang = _tinyasr_language(language)
    timeout = float(os.environ.get("TINYASR_TIMEOUT_S", "60") or 60)
    cmd = [
        cli, "--task", "asr", "--family", "tinyasr", "--model", str(model),
        "--backend", os.environ.get("TINYASR_BACKEND", "cpu"),
        "--threads", os.environ.get("TINYASR_THREADS", "4"),
        "--audio", str(path), "--language", lang,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              start_new_session=True)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"TinyASR timed out after {timeout:g}s")
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        msg = detail[-1] if detail else f"rc={proc.returncode}"
        raise RuntimeError(f"TinyASR failed: {msg[:240]}")
    return _parse_tinyasr_output(proc.stdout), lang


def _transcribe_whisper(path: str | Path, language: str | None):
    lang_arg = None if language in (None, "", "auto") else language
    try:
        text, lang = _do_transcribe(_load("cuda"), path, lang_arg)
        device = "cuda"
    except Exception:
        # GPU busy/OOM (e.g. another model loaded): fall back to CPU int8
        text, lang = _do_transcribe(_load("cpu"), path, lang_arg)
        device = "cpu"
    return text, lang, device


def transcribe_wav(path: str | Path, language: str | None = "fa") -> dict:
    t0 = time.time()
    with _TRANSCRIBE_LOCK:
        if _use_tinyasr():
            try:
                text, lang = _transcribe_tinyasr(path, language)
                return {"ok": bool(text), "text": text, "language": lang, "device": "cpu",
                        "latency_s": round(time.time() - t0, 2),
                        "model": Path(tinyasr_model() or TINYASR_DEFAULT_MODEL).stem,
                        "engine": "tinyasr"}
            except Exception:
                # Keep the assistant usable if TinyASR is missing/broken: fall back.
                pass
        text, lang, device = _transcribe_whisper(path, language)
    return {"ok": bool(text), "text": text, "language": lang, "device": device,
            "latency_s": round(time.time() - t0, 2), "model": MODEL_ID,
            "engine": "whisper"}


def record_wav(seconds: float = 6.0, path: str | Path = "/tmp/opencode/voice-panel.wav") -> str:
    import sounddevice as sd
    import numpy as np
    import wave
    frames = int(16000 * seconds)
    audio = sd.rec(frames, samplerate=16000, channels=1, dtype="int16")
    sd.wait()
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes(audio.tobytes())
    return str(path)

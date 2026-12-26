"""Local Persian STT: faster-whisper with Persian fine-tuned turbo (int8, CUDA).

Requires nvidia cublas/cudnn wheel libs on LD_LIBRARY_PATH (see scripts/run_panel.sh).
"""
from __future__ import annotations

import os
import time
from pathlib import Path

MODEL_ID = os.environ.get("STT_MODEL", "MohammadBeigi/faster-whisper-large-v3-turbo-persian-int8")
INITIAL_PROMPT = (
    "اوپن کد، ابسیدین، بریو، جمینی، کلود، تلگرام، وی اس کد، افورت، پرامپت، سشن، "
    "OpenCode, Obsidian, Brave, Gemini, Claude, effort, prompt, session, model"
)

_model = None
_model_cpu = None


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


def transcribe_wav(path: str | Path, language: str = "fa") -> dict:
    t0 = time.time()
    try:
        text, lang = _do_transcribe(_load("cuda"), path, language)
        device = "cuda"
    except Exception:
        # GPU busy/OOM (e.g. another model loaded): fall back to CPU int8
        text, lang = _do_transcribe(_load("cpu"), path, language)
        device = "cpu"
    return {"ok": bool(text), "text": text, "language": lang, "device": device,
            "latency_s": round(time.time() - t0, 2), "model": MODEL_ID}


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

"""Audio capture helpers + endpointing VAD (webrtcvad + adaptive RMS)."""
from __future__ import annotations

import math

try:
    import webrtcvad  # type: ignore
except Exception:  # pragma: no cover
    webrtcvad = None


def _flatten_samples(values) -> list:
    """Flatten nested lists/arrays (e.g. sounddevice shape (320, 1)) to scalars."""
    if hasattr(values, "tolist"):
        values = values.tolist()
    out: list = []
    stack = [values]
    while stack:
        item = stack.pop()
        if isinstance(item, (list, tuple)):
            for sub in reversed(item):
                stack.append(sub)
        else:
            out.append(item)
    return out


class VADTracker:
    """Frame-based speech end detector.

    Feed 20ms 16kHz mono int16 frames (320 samples) into ``process_frame``;
    it returns ``{level, speech, stop_reason, ...}``. ``stop_reason`` is one of
    ``"silence"``, ``"initial_silence"``, ``"max_duration"`` or ``None``.
    """

    def __init__(self, silence_ms: int = 800, initial_silence_ms: int = 6000,
                 min_speech_ms: int = 250, max_duration_s: int = 20,
                 aggressiveness: int = 2, sample_rate: int = 16000):
        self.silence_ms = max(100, int(silence_ms))
        self.initial_silence_ms = max(500, int(initial_silence_ms))
        self.min_speech_ms = max(0, int(min_speech_ms))
        self.max_duration_s = max(1, int(max_duration_s))
        self.sample_rate = int(sample_rate)
        self.aggr = max(0, min(3, int(aggressiveness)))
        self._vad = webrtcvad.Vad(self.aggr) if webrtcvad is not None else None
        self.frame_ms = 0.0
        self.elapsed_ms = 0.0
        self.speech_ms = 0.0
        self.silence_run_ms = 0.0
        self.noise_rms = 0.015
        self.ever_spoke = False
        self.stop_reason: str | None = None
        self._done = False

    def process_frame(self, frame, block_ms: int | None = None) -> dict:
        """Process one int16 mono frame (numpy array or bytes)."""
        if self._done:
            return {"level": 0.0, "speech": False, "stop_reason": self.stop_reason,
                    "elapsed_ms": self.elapsed_ms, "speech_ms": self.speech_ms}
        if isinstance(frame, (bytes, bytearray)):
            raw = bytes(frame)
            n = len(raw) // 2
            if n:
                samples = [int.from_bytes(raw[i:i + 2], "little", signed=True)
                           for i in range(0, len(raw), 2)]
            else:
                samples = []
        else:
            try:
                raw_samples = frame.astype("float32").tolist() if hasattr(frame, "astype") else frame
                samples = _flatten_samples(raw_samples)
                # numpy int16 -> floats 0..1 (flattening handles (N, 1) mic frames)
                if hasattr(frame, "dtype") and "int" in str(frame.dtype):
                    samples = [v / 32768.0 for v in samples]
            except Exception:
                samples = []
            raw = b""
            try:
                raw = frame.tobytes() if hasattr(frame, "tobytes") else b""
            except Exception:
                raw = b""
        n = max(1, len(samples))
        rms = math.sqrt(sum((float(x) ** 2) for x in samples) / n) if samples else 0.0
        if samples and max(abs(float(x)) for x in samples) > 1.5:
            # raw int16-like list passed directly
            rms = rms / 32768.0
        level = min(1.0, rms * 20.0)

        frame_ms = float(block_ms) if block_ms else (
            max(10.0, (len(samples) / self.sample_rate) * 1000.0) if samples else 20.0)
        if self.frame_ms == 0.0:
            self.frame_ms = frame_ms
        self.elapsed_ms += frame_ms

        # WebRTC VAD needs exact 10/20/30ms PCM16 frames
        vad_speech = False
        if self._vad is not None and raw:
            for ms in (20, 30, 10):
                nbytes = int(self.sample_rate * ms / 1000) * 2
                if len(raw) == nbytes:
                    try:
                        vad_speech = bool(self._vad.is_speech(raw, self.sample_rate))
                    except Exception:
                        vad_speech = False
                    break
        adapt_threshold = max(0.012, min(0.12, self.noise_rms * 2.8 + 0.008))
        rms_speech = rms >= adapt_threshold
        is_speech = bool(vad_speech and rms_speech) or (rms > adapt_threshold * 1.8)
        if not is_speech:
            self.noise_rms = 0.94 * self.noise_rms + 0.06 * min(rms, 0.2)

        if is_speech:
            self.ever_spoke = True
            self.speech_ms += frame_ms
            self.silence_run_ms = 0.0
        elif self.speech_ms > 0.0:
            self.silence_run_ms += frame_ms
            # Ignore very short noise blips that never reach min_speech_ms
            if self.speech_ms < self.min_speech_ms and self.silence_run_ms >= self.silence_ms:
                self.speech_ms = 0.0
                self.silence_run_ms = 0.0
                self.ever_spoke = False

        reason = None
        if self.elapsed_ms >= self.max_duration_s * 1000.0:
            reason = "max_duration"
        elif self.speech_ms >= self.min_speech_ms and self.silence_run_ms >= self.silence_ms:
            reason = "silence"
        elif self.speech_ms < self.min_speech_ms and self.elapsed_ms >= self.initial_silence_ms:
            reason = "initial_silence"
        if reason:
            self.stop_reason = reason
            self._done = True
        return {"level": level, "speech": is_speech, "stop_reason": reason,
                "elapsed_ms": round(self.elapsed_ms, 1),
                "speech_ms": round(self.speech_ms, 1),
                "level_raw": round(rms, 4)}

    @property
    def done(self) -> bool:
        return self._done


def microphone_probe(ms: int = 150) -> dict:
    """Short non-blocking-ish mic probe used by doctor."""
    try:
        import numpy as np
        import sounddevice as sd

        dev = sd.query_devices(kind="input")
        frames = int(16000 * max(0.05, ms / 1000.0))
        rec = sd.rec(frames, samplerate=16000, channels=1, dtype="int16")
        sd.wait()
        rms = float(np.sqrt(np.mean((rec.astype(np.float32) / 32768.0) ** 2))) if len(rec) else 0.0
        return {"ok": True, "device": dev.get("name", ""), "rms": round(rms, 5),
                "sample_rate": 16000}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}

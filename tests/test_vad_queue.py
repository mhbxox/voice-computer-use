import threading
import time

import numpy as np

from voice_computer_use.voice.audio_capture import VADTracker
from voice_computer_use.voice.command_queue import CommandQueue


def _frame(amp: int, n: int = 320):
    return np.full(n, amp, dtype=np.int16)


def test_vad_stops_after_trailing_silence():
    v = VADTracker(silence_ms=200, initial_silence_ms=2000, min_speech_ms=60,
                   max_duration_s=5)
    reason = None
    for _ in range(15):  # 300ms loud speech
        info = v.process_frame(_frame(12000))
        reason = info["stop_reason"]
        assert reason is None
    assert v.speech_ms > 200
    for _ in range(20):  # silence should trigger after >=200ms
        info = v.process_frame(_frame(0))
        reason = info["stop_reason"]
        if reason:
            break
    assert reason == "silence"


def test_vad_initial_silence_timeout():
    v = VADTracker(silence_ms=200, initial_silence_ms=500, min_speech_ms=60,
                   max_duration_s=5)
    reason = None
    for _ in range(30):  # 600ms ambient noise below threshold
        info = v.process_frame(_frame(100))
        reason = info["stop_reason"]
        if reason:
            break
    assert reason == "initial_silence"


def test_vad_max_duration_fallback():
    v = VADTracker(silence_ms=5000, initial_silence_ms=5000, min_speech_ms=60,
                   max_duration_s=1)
    reason = None
    for _ in range(60):
        info = v.process_frame(_frame(14000))
        reason = info["stop_reason"]
        if reason:
            break
    assert reason == "max_duration"


def test_vad_short_blip_does_not_end_as_speech():
    v = VADTracker(silence_ms=200, initial_silence_ms=1000, min_speech_ms=250,
                   max_duration_s=5)
    v.process_frame(_frame(15000))  # one 20ms blip < min_speech
    reason = None
    for _ in range(15):
        info = v.process_frame(_frame(0))
        reason = info["stop_reason"]
        assert reason != "silence"
    assert v.speech_ms == 0.0


def test_command_queue_fifo_order_and_worker_serial():
    seen = []
    done = threading.Event()

    def worker(item):
        seen.append(item)
        time.sleep(0.01)
        if len(seen) == 3:
            done.set()

    q = CommandQueue(maxsize=5, worker=worker)
    assert q.submit("a") and q.submit("b") and q.submit("c")
    assert done.wait(2.0)
    assert seen == ["a", "b", "c"]


def test_command_queue_bounded_and_clear_pending():
    entered = threading.Event()
    release = threading.Event()
    seen = []

    def worker(item):
        seen.append(item)
        entered.set()
        release.wait(2.0)

    q = CommandQueue(maxsize=2, worker=worker)
    assert q.submit("active")
    assert entered.wait(1.0)
    assert q.submit("queued1")
    assert q.submit("queued2")
    assert not q.submit("queued3")  # bounded pending queue full (active is running)
    assert q.clear_pending() == 2
    assert q.depth() == 0
    release.set()
    time.sleep(0.05)
    assert seen == ["active"]  # active command was never dropped


def test_vad_handles_2d_single_channel_microphone_frames():
    """sounddevice InputStream(channels=1) yields shape (N, 1); VAD must see speech."""
    v = VADTracker(silence_ms=200, initial_silence_ms=2000, min_speech_ms=60,
                   max_duration_s=5)
    speech = np.full((320, 1), 12000, dtype=np.int16)
    silence = np.zeros((320, 1), dtype=np.int16)
    reason = None
    saw_speech = False
    level = 0.0
    for _ in range(15):
        info = v.process_frame(speech)
        saw_speech = saw_speech or info["speech"]
        level = max(level, info["level"])
        reason = info["stop_reason"]
        assert reason is None
    assert saw_speech and level > 0.01
    assert v.speech_ms > 200
    for _ in range(20):
        info = v.process_frame(silence)
        reason = info["stop_reason"]
        if reason:
            break
    assert reason == "silence"


def test_vad_flattens_2d_float_arrays():
    v = VADTracker(silence_ms=200, initial_silence_ms=2000, min_speech_ms=40,
                   max_duration_s=5)
    frame = np.full((320, 1), 0.35, dtype=np.float32)
    for _ in range(5):
        info = v.process_frame(frame)
    assert info["speech"] is True and v.speech_ms >= 80

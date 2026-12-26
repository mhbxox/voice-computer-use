import time

from voice_computer_use.config import settings as S
from voice_computer_use.voice import tts


def test_tts_available_engine_and_voices(monkeypatch):
    import shutil
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/spd-say" if name == "spd-say" else None)
    assert tts.available_engine() == "spd-say"
    voices = tts.list_voices()
    assert "en" in voices and "fa" in voices


def test_tts_worker_speaks_when_enabled_and_skips_when_disabled(monkeypatch):
    events = []
    S.update_settings({"tts": {"enabled": True, "voice": "en"}})
    w = tts.TTSWorker()
    monkeypatch.setattr(w, "_speak_blocking", lambda text, cfg: events.append(("speak", text)))
    w.speak("Hello world",
            on_start=lambda: events.append("start"),
            on_done=lambda: events.append("done"))
    deadline = time.time() + 2
    while time.time() < deadline and "done" not in events:
        time.sleep(0.01)
    assert events == ["start", ("speak", "Hello world"), "done"]
    S.set_path("tts.enabled", False)
    events.clear()
    w.speak("should not speak",
            on_start=lambda: events.append("start"),
            on_done=lambda: events.append("done"))
    time.sleep(0.15)
    assert events == []
    w.shutdown()

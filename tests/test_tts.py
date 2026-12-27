import time

from voice_computer_use.config import settings as S
from voice_computer_use.voice import tts


def test_tts_available_engine_and_voices(monkeypatch, tmp_path):
    import shutil
    monkeypatch.setattr(tts, "piper_bin", lambda: None)
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/spd-say" if name == "spd-say" else None)
    assert tts.available_engine() == "spd-say"
    voices = tts.list_voices()
    assert "en" in voices and "fa" in voices and "auto" in voices


def test_persian_piper_voice_resolution_and_language(monkeypatch, tmp_path):
    voice_dir = tmp_path / "voices"
    voice_dir.mkdir()
    (voice_dir / "fa_IR-amir-medium.onnx").write_bytes(b"fake")
    monkeypatch.setenv("PIPER_VOICES_DIR", str(voice_dir))
    monkeypatch.setattr(tts, "piper_bin", lambda: "/usr/bin/piper")
    S.update_settings({"tts": {"engine": "auto", "voice": "auto"}})
    assert tts.has_persian("سلام تولتیپ")
    assert tts.resolve_piper_voice(text="سلام تولتیپ").name == "fa_IR-amir-medium.onnx"
    assert tts.available_engine(text="سلام تولتیپ") == "piper"
    # English without an English Piper voice falls back to spd-say if available
    monkeypatch.setattr(tts.shutil, "which", lambda name: "/usr/bin/spd-say" if name == "spd-say" else None)
    assert tts.resolve_piper_voice(text="hello") is None
    assert tts.available_engine(text="hello") == "spd-say"
    cfg = {"tts": {"voice": "auto"}}
    assert tts._spd_language(cfg, "سلام") == "fa"
    # explicitly selected Persian voice still uses Piper for Latin-only text
    S.update_settings({"tts": {"engine": "auto", "voice": "fa"}})
    assert tts.resolve_piper_voice(text="hello tooltip").name == "fa_IR-amir-medium.onnx"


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

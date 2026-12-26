from voice_computer_use.config import settings as S
from voice_computer_use.voice import wake_daemon
from voice_computer_use.voice.orchestrator import handle_text


def test_pretrained_hey_jarvis_model_loads_and_predicts():
    m = wake_daemon._load_ow_model("hey_jarvis")
    assert m is not None
    import numpy as np
    scores = m.predict(np.zeros(1280, dtype=np.int16))
    assert isinstance(scores, dict) and scores
    assert wake_daemon._prediction_score({"a": 0.1, "b": 0.7}) == 0.7
    assert "hey_jarvis" in S.WAKE_MODELS


def test_trigger_launches_panel_only_when_not_running(monkeypatch):
    launched = []
    monkeypatch.setattr(wake_daemon, "_launch_panel", lambda: launched.append("launch"))
    monkeypatch.setattr(wake_daemon, "_panel_send", lambda payload, timeout=0.6: None)
    wake_daemon._trigger_panel()
    assert launched == ["launch"]
    monkeypatch.setattr(wake_daemon, "_panel_send",
                        lambda payload, timeout=0.6: {"ok": True, "state": "idle"})
    wake_daemon._trigger_panel()
    assert launched == ["launch"]


def test_wake_voice_toggle_and_model_selection():
    r = handle_text("حالت wake word رو روشن کن", execute=False, allow_planner=False)
    assert r["intent"] == "setting_update" and r["path"] == "wake_word.enabled" and r["value"] is True
    r = handle_text("wake word model hey_mycroft", execute=True, allow_planner=False)
    assert r["intent"] == "setting_update" and r["value"] == "hey_mycroft"
    assert S.get_path("wake_word.model") == "hey_mycroft"
    assert S.get_path("wake_word.phrase") == "hey mycroft"

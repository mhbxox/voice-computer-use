from voice_computer_use.diagnostics.doctor import run_doctor
from voice_computer_use.diagnostics import doctor


def test_doctor_report_single_json_schema():
    rep = run_doctor(save=True)
    assert set(rep.keys()) == {"ok", "timestamp", "summary", "checks"}
    assert isinstance(rep["ok"], bool)
    assert isinstance(rep["timestamp"], str)
    s = rep["summary"]
    assert s["total"] == len(rep["checks"]) == 12
    assert s["ok"] + s["warn"] + s["fail"] == s["total"]
    names = {c["name"] for c in rep["checks"]}
    assert names == {
        "portal_daemon", "atspi_bus", "microphone", "stt_model", "planner",
        "vad", "wake_word", "tts", "virtual_input", "runtime_libs",
        "config_and_state", "security_policy",
    }
    for c in rep["checks"]:
        assert c["status"] in ("ok", "warn", "fail")
        assert isinstance(c["detail"], str)
        assert isinstance(c["latency_ms"], (int, float))
        assert isinstance(c["paths"], list)
    assert doctor.LATEST_PATH.exists()


def test_doctor_report_excludes_sensitive_values():
    rep = run_doctor(save=False)
    import json
    blob = json.dumps(rep, ensure_ascii=False).lower()
    for forbidden in ("restore_token", "password", "clipboard"):
        assert forbidden not in blob

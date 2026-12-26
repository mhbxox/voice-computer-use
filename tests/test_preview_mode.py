import time

from voice_computer_use.config import settings as S
from voice_computer_use.execution import bridges
from voice_computer_use.voice import orchestrator as o


def test_preview_requires_approval_and_executes_once(monkeypatch):
    S.update_settings({"preview": {"enabled": True, "timeout_s": 120}})
    calls = []
    monkeypatch.setattr(bridges, "launch_app",
                        lambda did: (calls.append(did) or {"ok": True, "activated": True}))
    r = o.handle_text("تلگرام رو باز کن", execute=True, allow_planner=False)
    assert r.get("pending") is True and r.get("intent") == "preview"
    assert calls == []
    assert "Preview:" in r["reply"] and "Telegram" in r["reply"]
    r2 = o.handle_text("yes", execute=True, allow_planner=False)
    assert calls == ["org.telegram.desktop.desktop"]
    assert r2.get("preview_approved") is True and r2["intent"] == "app_launch"
    # pending cleared, another yes does not re-execute
    r3 = o.handle_text("yes", execute=True, allow_planner=False)
    assert calls == ["org.telegram.desktop.desktop"]
    assert r3.get("intent") != "app_launch"


def test_preview_deny_cancels(monkeypatch):
    S.update_settings({"preview": {"enabled": True, "timeout_s": 120}})
    calls = []
    monkeypatch.setattr(bridges, "launch_app",
                        lambda did: (calls.append(did) or {"ok": True, "activated": True}))
    o.handle_text("تلگرام رو باز کن", execute=True, allow_planner=False)
    r = o.handle_text("no", execute=True, allow_planner=False)
    assert r["intent"] == "preview_cancelled" and calls == []
    assert o.has_pending_preview() is False


def test_preview_ttl_two_minutes_auto_cancel(monkeypatch):
    S.update_settings({"preview": {"enabled": True, "timeout_s": 120}})
    calls = []
    monkeypatch.setattr(bridges, "launch_app",
                        lambda did: (calls.append(did) or {"ok": True, "activated": True}))
    r = o.handle_text("تلگرام رو باز کن", execute=True, allow_planner=False)
    pend = o.get_pending_preview()
    assert pend and pend["expires_in"] == 120
    o._PENDING_PREVIEW["created"] = time.time() - 121
    r2 = o.handle_text("yes", execute=True, allow_planner=False)
    assert r2["intent"] == "preview_expired" and calls == []
    assert o.has_pending_preview() is False


def test_preview_unrelated_command_waits(monkeypatch):
    S.update_settings({"preview": {"enabled": True, "timeout_s": 120}})
    calls = []
    monkeypatch.setattr(bridges, "launch_app",
                        lambda did: (calls.append(did) or {"ok": True, "activated": True}))
    o.handle_text("تلگرام رو باز کن", execute=True, allow_planner=False)
    r = o.handle_text("وی اس کد رو بذار سمت چپ", execute=True, allow_planner=False)
    assert r["intent"] == "preview_pending" and calls == []


def test_preview_readonly_doctor_bypasses(monkeypatch):
    S.update_settings({"preview": {"enabled": True, "timeout_s": 120}})
    calls = []
    from voice_computer_use.diagnostics import doctor as doc

    def fake_doctor(save=True):
        calls.append("doctor")
        return {"ok": True, "timestamp": "t", "summary": {"total": 1, "ok": 1, "warn": 0, "fail": 0},
                "checks": []}

    monkeypatch.setattr(doc, "run_doctor", fake_doctor)
    monkeypatch.setattr(doc, "LATEST_PATH", __import__("pathlib").Path("/tmp/opencode/doctor-test.json"))
    r = o.handle_text("doctor", execute=True, allow_planner=False)
    assert calls == ["doctor"] and r["intent"] == "doctor" and not r.get("pending")
    assert o.has_pending_preview() is False


def test_preview_approve_persian_phrase(monkeypatch):
    S.update_settings({"preview": {"enabled": True, "timeout_s": 120}})
    calls = []
    monkeypatch.setattr(bridges, "launch_app",
                        lambda did: (calls.append(did) or {"ok": True, "activated": True}))
    o.handle_text("تلگرام رو باز کن", execute=True, allow_planner=False)
    r = o.handle_text("بله انجام بده", execute=True, allow_planner=False)
    assert calls == ["org.telegram.desktop.desktop"] and r.get("preview_approved") is True

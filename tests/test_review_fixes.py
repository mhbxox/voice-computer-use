"""Regression tests for the LLM-brain review fixes:

- panel/settings infrastructure commands bypass the brain (deterministic)
- Stop really cancels an in-flight brain model call (Popen kill)
- observe_screen / opencode_prompt receive the cancel event
- separate rotating brain OpenCode session
- waiting task continuation is injected into the prompt and resolved
- write_file path allowlist + per-tool audit
- BRAIN_TIMEOUT does not fall back into a second legacy run
"""
from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path

import pytest

from voice_computer_use.execution import bridges, screen_capture
from voice_computer_use.security import policy
from voice_computer_use.voice import brain, computer_agent, orchestrator as orch
from voice_computer_use.voice import task_manager, tools, vision


class _FakeHangProc:
    """Popen stand-in whose communicate() hangs until kill() is called."""

    def __init__(self):
        self.pid = 424242
        self.killed = False
        self.returncode = None

    def communicate(self, timeout=None):
        if not self.killed:
            raise subprocess.TimeoutExpired(cmd="fake", timeout=timeout)
        self.returncode = -9
        return ("", "")

    def kill(self):
        self.killed = True


# --------------------------------------------------------------- brain cancel

def test_call_opencode_cancel_kills_child(monkeypatch):
    fake = _FakeHangProc()
    monkeypatch.setattr(brain.subprocess, "Popen", lambda *a, **k: fake)
    monkeypatch.setattr(
        "voice_computer_use.voice.opencode_cli.find_opencode_exe",
        lambda: "/bin/true")
    cancel = threading.Event()
    cancel.set()
    out = brain._call_opencode("prompt", task_text="hi", timeout=30,
                               cancel_event=cancel)
    assert out["ok"] is False
    assert out["error_code"] == "BRAIN_CANCELLED"
    assert fake.killed is True


def test_send_opencode_prompt_cancel_kills_child(monkeypatch):
    fake = _FakeHangProc()
    monkeypatch.setattr(bridges.subprocess, "Popen", lambda *a, **k: fake)
    monkeypatch.setattr(
        "voice_computer_use.voice.opencode_cli.find_opencode_exe",
        lambda: "/bin/true")
    cancel = threading.Event()
    cancel.set()
    out = bridges.send_opencode_prompt("hi", cancel_event=cancel)
    assert out["ok"] is False
    assert out["error_code"] == "CANCELLED"
    assert fake.killed is True


def test_observe_screen_passes_cancel_and_brain_session(monkeypatch):
    monkeypatch.setattr(screen_capture, "capture_screenshot",
                        lambda *a, **k: {"ok": True, "path": "/tmp/x.png",
                                         "width": 800, "height": 600})
    seen: dict = {}

    def fake_analyze(question, path, mode=None, image_size=None, **kw):
        seen.update(kw)
        return {"ok": True, "reply": "here"}

    monkeypatch.setattr(vision, "analyze_screen", fake_analyze)
    cancel = threading.Event()
    res = tools.execute_tool("observe_screen", {"question": "what do you see?"},
                             cancel_event=cancel)
    assert res["ok"] is True
    assert seen.get("cancel_event") is cancel
    assert str(seen.get("session_id") or "").startswith("ses_brain_")


# --------------------------------------------------------------- brain session

def test_brain_session_separate_and_rotates(monkeypatch):
    deleted: list[str] = []
    monkeypatch.setattr(computer_agent, "_BRAIN_SESSION_ID", None)
    monkeypatch.setattr(computer_agent, "_BRAIN_SESSION_CALLS", 0)
    monkeypatch.setattr(computer_agent, "_delete_opencode_session",
                        lambda sid: deleted.append(sid) or True)
    first = computer_agent.get_or_create_brain_session_id()
    assert first.startswith("ses_brain_")
    assert first != computer_agent.get_or_create_session_id()
    computer_agent.note_brain_session_call(limit=2)
    computer_agent.note_brain_session_call(limit=2)
    second = computer_agent.current_brain_session_id()
    assert second and second != first
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and first not in deleted:
        time.sleep(0.02)
    assert first in deleted


# --------------------------------------------------------------- write_file

def test_write_file_path_allowlist(tmp_path):
    denied_etc = bridges.write_file("/etc/voice-test-x.txt", "x")
    assert denied_etc["ok"] is False
    assert denied_etc["error_code"] == "PATH_NOT_ALLOWED"
    denied_cfg = bridges.write_file(
        str(Path.home() / ".config" / "voice-test" / "x.txt"), "x")
    assert denied_cfg["ok"] is False
    assert denied_cfg["error_code"] == "PATH_NOT_ALLOWED"
    ok = bridges.write_file(str(tmp_path / "sub" / "a.txt"), "hello")
    assert ok["ok"] is True
    assert (tmp_path / "sub" / "a.txt").read_text(encoding="utf-8") == "hello"


# --------------------------------------------------------------- tool audit

def test_execute_tool_audits_every_call(monkeypatch):
    calls: list[tuple] = []
    monkeypatch.setattr(policy, "audit",
                        lambda tool, decision, detail, policy_=None:
                        calls.append((tool, decision, detail)))
    tools.execute_tool("wait", {"seconds": 0})
    tools.execute_tool("no_such_tool", {})
    by_tool = {(t, d.get("tool")): d for t, d, _detail in
               [(a, b, c) for a, b, c in calls] for d in [_detail]}
    wait_entries = [c for c in calls if c[2].get("tool") == "wait"]
    assert wait_entries and wait_entries[0][1] == "allowed"
    assert wait_entries[0][2].get("args") == ["seconds"]
    unknown = [c for c in calls if c[2].get("tool") == "no_such_tool"]
    assert unknown and unknown[0][1] == "denied"
    assert unknown[0][2].get("error_code") == "UNKNOWN_TOOL"
    assert by_tool  # sanity: audit shape above already consumed


# --------------------------------------------------------------- continuation

def test_brain_continuation_resolves_waiting_task(monkeypatch):
    monkeypatch.setenv("VOICE_BRAIN_MODE", "llm")
    caller = brain.make_fake_caller([
        {"reply": "کدوم تلگرام رو ببندم؟", "tool_calls": [], "ask": True},
        {"reply": "", "tool_calls": [{"name": "close_app",
                                     "arguments": {"app": "telegram"}}]},
        {"reply": "تلگرام بسته شد.", "tool_calls": []},
    ])
    monkeypatch.setattr(brain, "MODEL_CALLER", caller)
    monkeypatch.setattr(bridges, "close_app",
                        lambda did: {"ok": True, "closed": 1, "desktop_id": did})

    first = orch.handle_text("تلگرام رو ببند", execute=True)
    assert first.get("asked") is True
    prev_id = first.get("task_id")
    assert prev_id
    mgr = task_manager.get_manager()
    prev = mgr.get(prev_id)
    assert prev is not None and prev.state == "waiting_user"

    second = orch.handle_text("همینی که بازه", execute=True)
    assert second.get("ok") is True
    # the second prompt must carry the previous task + its pending question
    prompts = [c["prompt"] for c in caller.calls]
    assert any("Pending question" in p and "کدوم تلگرام" in p for p in prompts)
    prev_after = mgr.get(prev_id)
    assert prev_after is not None and prev_after.state == "done"


# --------------------------------------------------------------- panel bypass

def test_panel_close_bypasses_brain(monkeypatch):
    monkeypatch.setenv("VOICE_BRAIN_MODE", "llm")
    caller = brain.make_fake_caller([{"reply": "باید ببندم.", "tool_calls": []}])
    monkeypatch.setattr(brain, "MODEL_CALLER", caller)
    seen: dict = {}

    def fake_panel_control(payload):
        seen.update(payload)
        return {"ok": True}

    monkeypatch.setattr(orch, "_panel_control", fake_panel_control)
    res = orch.handle_text("پنل رو ببند", execute=True)
    assert caller.calls == []
    assert seen.get("action") == "close_panel"
    assert res["intent"] == "close_panel"
    assert res["ok"] is True


def test_settings_status_bypasses_brain(monkeypatch):
    monkeypatch.setenv("VOICE_BRAIN_MODE", "llm")
    caller = brain.make_fake_caller([{"reply": "وضعیت اینه.", "tool_calls": []}])
    monkeypatch.setattr(brain, "MODEL_CALLER", caller)
    res = orch.handle_text("تنظیمات رو نشون بده", execute=True)
    assert caller.calls == []
    assert res["intent"] == "setting_query"


def test_brain_timeout_does_not_fall_back(monkeypatch):
    monkeypatch.setenv("VOICE_BRAIN_MODE", "llm")
    caller = brain.make_fake_caller([
        {"ok": False, "error_code": "BRAIN_TIMEOUT", "detail": "slow"}])
    monkeypatch.setattr(brain, "MODEL_CALLER", caller)

    def _boom(*a, **k):  # legacy engine must NOT run after a brain timeout
        raise AssertionError("legacy fallback ran after BRAIN_TIMEOUT")

    monkeypatch.setattr(orch, "_handle_core", _boom)
    res = orch.handle_text("یه کاری بکن برام", execute=True)
    assert res["ok"] is False
    assert res.get("error_code") == "BRAIN_TIMEOUT"


def test_brain_mode_defaults_to_llm(monkeypatch):
    monkeypatch.delenv("VOICE_BRAIN_MODE", raising=False)
    assert brain.brain_mode() == "llm"

"""Orchestrator <-> LLM brain integration (fake model caller, no network)."""
from __future__ import annotations

import json

import pytest

from voice_computer_use.execution import bridges
from voice_computer_use.voice import brain, orchestrator as o, tools


@pytest.fixture()
def fake_tools(monkeypatch):
    executed = []

    def fake_execute(name, args=None, **kw):
        executed.append({"name": name, "arguments": args or {}})
        return {"ok": True, "tool": name}

    monkeypatch.setattr(tools, "execute_tool", fake_execute)
    if hasattr(brain, "execute_tool"):
        monkeypatch.setattr(brain, "execute_tool", fake_execute)
    monkeypatch.setattr(bridges, "active_window", lambda: None)
    monkeypatch.setattr(bridges, "list_windows", lambda: [])
    return executed


def _caller(monkeypatch, responses):
    queue = list(responses)

    def call(prompt, effort=None, task_text=""):
        item = queue.pop(0) if queue else {"reply": "Done.", "tool_calls": []}
        if isinstance(item, dict) and item.get("ok") is False:
            return item
        return {"ok": True, "text": json.dumps(item, ensure_ascii=False),
                "model": "fake"}

    monkeypatch.setattr(brain, "MODEL_CALLER", call)
    return queue


@pytest.fixture()
def llm_mode(monkeypatch):
    monkeypatch.setenv("VOICE_BRAIN_MODE", "llm")


def test_brain_mode_noisy_persian_close_via_tool(fake_tools, llm_mode, monkeypatch):
    _caller(monkeypatch, [
        {"reply": "", "tool_calls": [{"name": "close_app", "arguments": {"app": "telegram"}}]},
        {"reply": "تلگرام بسته شد.", "tool_calls": []},
    ])
    res = o.handle_text("تبگرام رو ببند", execute=True)
    assert res.get("intent") == "brain"
    assert res.get("reply") == "تلگرام بسته شد."
    assert fake_tools == [{"name": "close_app", "arguments": {"app": "telegram"}}]
    assert res.get("state") == "done"


def test_brain_pure_chat_no_tools(fake_tools, llm_mode, monkeypatch):
    _caller(monkeypatch, [{"reply": "سلام! چطور می‌تونم کمک کنم؟", "tool_calls": []}])
    res = o.handle_text("سلام خوبی؟", execute=True)
    assert res.get("intent") == "brain"
    assert "سلام" in res.get("reply", "")
    assert fake_tools == []


def test_brain_ask_sets_waiting_state(fake_tools, llm_mode, monkeypatch):
    _caller(monkeypatch, [{"reply": "به چه کسی پیام بفرستم؟", "tool_calls": []}])
    res = o.handle_text("یه پیام بفرست", execute=True)
    assert res.get("intent") == "brain"
    assert res.get("asked") is True
    assert res.get("state") == "waiting_user"


def test_brain_unavailable_falls_back_to_legacy(monkeypatch, llm_mode):
    _caller(monkeypatch, [{"ok": False, "error_code": "BRAIN_UNAVAILABLE",
                            "detail": "no exe"}])
    closed = {}

    def fake_close(desktop_id, all_matches=True):
        closed["desktop_id"] = desktop_id
        return {"ok": True, "closed": 1}

    monkeypatch.setattr(bridges, "close_app", fake_close)
    res = o.handle_text("تلگرام رو ببند", execute=True)
    assert res.get("intent") == "app_close"
    assert closed.get("desktop_id") == "org.telegram.desktop.desktop"


def test_legacy_mode_unchanged(monkeypatch):
    monkeypatch.setenv("VOICE_BRAIN_MODE", "legacy")
    closed = {}

    def fake_close(desktop_id, all_matches=True):
        closed["desktop_id"] = desktop_id
        return {"ok": True, "closed": 1}

    monkeypatch.setattr(bridges, "close_app", fake_close)
    res = o.handle_text("تلگرام رو ببند", execute=True)
    assert res.get("intent") == "app_close"
    assert closed.get("desktop_id") == "org.telegram.desktop.desktop"

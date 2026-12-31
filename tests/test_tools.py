import threading
import time

import pytest

from voice_computer_use.execution import atspi_bridge, bridges, screen_capture, voice_input
from voice_computer_use.security import agent_guard, policy
from voice_computer_use.voice import tools


@pytest.fixture(autouse=True)
def _no_kill_switch(monkeypatch):
    monkeypatch.setattr(policy, "kill_active", lambda: False)


def test_resolve_app_aliases():
    assert tools.resolve_app("تلگرام")["name"] == "telegram"
    assert tools.resolve_app(" TG ")["desktop_id"] == "org.telegram.desktop.desktop"
    assert tools.resolve_app("com.brave.Browser.desktop")["name"] == "brave"
    assert tools.resolve_app("مرورگر")["name"] == "brave"
    assert tools.resolve_app("ابسیدین")["name"] == "obsidian"
    assert tools.resolve_app("اوپن کد")["name"] == "opencode"
    assert tools.resolve_app("وی اس کد")["name"] == "vscode"
    assert tools.resolve_app("no-such-app") is None
    assert tools.resolve_app("telegr") is None  # no fuzzy matching


def test_unknown_app_and_tool():
    out = tools.execute_tool("launch_app", {"app": "nope"})
    assert out["ok"] is False
    assert out["error_code"] == "UNKNOWN_APP"
    assert "telegram" in out["available"]

    out = tools.execute_tool("definitely_not_a_tool", {})
    assert out["ok"] is False
    assert out["error_code"] == "UNKNOWN_TOOL"
    assert out["tool"] == "definitely_not_a_tool"


def test_missing_argument():
    out = tools.execute_tool("launch_app", {})
    assert out["ok"] is False
    assert out["error_code"] == "MISSING_ARGUMENT"


def test_kill_switch_blocks(monkeypatch):
    monkeypatch.setattr(policy, "kill_active", lambda: True)
    called = []
    monkeypatch.setattr(bridges, "launch_app", lambda did: called.append(did) or {"ok": True})
    out = tools.execute_tool("launch_app", {"app": "telegram"})
    assert out["error_code"] == "KILL_SWITCH_ACTIVE"
    assert called == []


def test_cancel_blocks():
    event = threading.Event()
    event.set()
    out = tools.execute_tool("list_windows", {}, cancel_event=event)
    assert out["error_code"] == "CANCELLED"


def test_launch_and_close_pass_desktop_id(monkeypatch):
    seen = {}
    monkeypatch.setattr(bridges, "launch_app",
                        lambda did: seen.setdefault("launch", did) or {"ok": True, "launched": did})
    monkeypatch.setattr(bridges, "close_app",
                        lambda did: seen.setdefault("close", did) or {"ok": True})
    out = tools.execute_tool("launch_app", {"app": "تلگرام"})
    assert out["ok"] is True and out["tool"] == "launch_app"
    assert seen["launch"] == "org.telegram.desktop.desktop"
    out = tools.execute_tool("close_app", {"app": "brave"})
    assert out["ok"] is True
    assert seen["close"] == "com.brave.Browser.desktop"


def test_dangerous_hotkey_blocked(monkeypatch):
    assert agent_guard.is_dangerous_key("ctrl+alt+delete")
    calls = []
    monkeypatch.setattr(voice_input, "press_keys", lambda combo: calls.append(combo) or {"ok": True})
    out = tools.execute_tool("hotkey", {"keys": "ctrl+alt+delete"})
    assert out["ok"] is False
    assert out["error_code"] == "ACTION_BLOCKED"
    assert calls == []


def test_press_key_ok_path(monkeypatch):
    calls = []
    monkeypatch.setattr(voice_input, "press_keys",
                        lambda combo: calls.append(combo) or {"ok": True, "combo": combo})
    out = tools.execute_tool("press_key", {"key": "a"})
    assert out["ok"] is True
    assert calls == ["a"]


def test_wait_respects_cancel_quickly():
    event = threading.Event()
    timer = threading.Timer(0.2, event.set)
    start = time.monotonic()
    timer.start()
    try:
        out = tools.execute_tool("wait", {"seconds": 5}, cancel_event=event)
    finally:
        timer.cancel()
    assert out["error_code"] == "CANCELLED"
    assert time.monotonic() - start < 2.0


def test_wait_ok_and_clamped():
    out = tools.execute_tool("wait", {"seconds": 0.05})
    assert out["ok"] is True


def test_memory_write_read_forget(monkeypatch, tmp_path):
    monkeypatch.setenv("VOICE_LONGTERM_MEMORY_PATH", str(tmp_path / "mem.json"))
    out = tools.execute_tool("memory_write", {"key": "color", "value": "blue"})
    assert out["ok"] is True
    out = tools.execute_tool("memory_read", {"key": "color"})
    assert out["ok"] is True and out["value"] == "blue"
    out = tools.execute_tool("memory_read", {})
    assert any(e["key"] == "color" for e in out["entries"])
    out = tools.execute_tool("memory_forget", {"key": "color"})
    assert out["ok"] is True
    out = tools.execute_tool("memory_read", {"key": "color"})
    assert out["value"] is None


def test_click_ref_uses_last_snapshot(monkeypatch):
    snap = {
        "ok": True, "app": "Telegram", "window_title": "Saved Messages", "window_index": 0,
        "nodes": [{"ref": "e1", "role": "push button", "name": "Send",
                   "actions": ["click"], "bounds": [0, 0, 10, 10],
                   "path": [1, 2], "window_index": 0}],
        "text": "e1 push button Send",
    }
    monkeypatch.setattr(atspi_bridge, "snapshot", lambda query: snap)
    clicked = {}

    def fake_click(**kwargs):
        clicked.update(kwargs)
        return {"ok": True, "method": "atspi_action"}

    monkeypatch.setattr(atspi_bridge, "click_ref", fake_click)
    out = tools.execute_tool("atspi_snapshot", {"app": "telegram"})
    assert out["ok"] is True
    assert out["nodes"][0]["ref"] == "e1"

    out = tools.execute_tool("click_ref", {"ref": "e99"})
    assert out["error_code"] == "STALE_REF"

    out = tools.execute_tool("click_ref", {"ref": "e1"})
    assert out["ok"] is True
    assert clicked["app_query"] == "telegram"
    assert clicked["window_title"] == "Saved Messages"
    assert clicked["path"] == [1, 2]
    assert clicked["role"] == "push button"
    assert clicked["name"] == "Send"


def test_capture_screen_passthrough(monkeypatch):
    monkeypatch.setattr(screen_capture, "capture_screenshot",
                        lambda: {"ok": True, "path": "/tmp/shot.png", "width": 1920,
                                 "height": 1080, "uri": "file:///tmp/shot.png"})
    out = tools.execute_tool("capture_screen", {})
    assert out["ok"] is True
    assert out["path"] == "/tmp/shot.png"
    assert out["width"] == 1920
    assert "uri" not in out


def test_catalogue_for_prompt_contains_tools():
    cat = tools.catalogue_for_prompt()
    names = {entry["name"] for entry in cat}
    assert {"launch_app", "click_ref", "memory_write", "screen_agent"} <= names
    by_name = {entry["name"]: entry for entry in cat}
    assert by_name["launch_app"]["required"] == ["app"]
    assert all("description" in entry for entry in cat)


def test_annotate_uses_panel_rpc(monkeypatch):
    seen = {}

    def fake_rpc(payload, timeout=1.2):
        seen.update(payload)
        return {"ok": True}

    monkeypatch.setattr(tools, "_panel_rpc", fake_rpc)
    out = tools.execute_tool("annotate", {"marks": [{"x": 1, "y": 2}]})
    assert out["ok"] is True
    assert seen["cmd"] == "annotate"
    assert seen["duration_s"] == 8

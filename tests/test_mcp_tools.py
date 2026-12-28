"""Tests for the Skydive-agent / Screen Help / panel MCP tools in server.py.

Everything that could touch the real screen, portal, AT-SPI or panel socket
is monkeypatched; audit logs go to tmp_path.
"""
import json

import pytest

import voice_computer_use.server as srv
from voice_computer_use.security import policy as pol


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("COMPUTER_USE_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("VOICE_PANEL_SOCKET", str(tmp_path / "panel.sock"))
    monkeypatch.setattr(pol, "kill_active", lambda: False)
    yield


def call(name, *args, **kwargs):
    """Call a FastMCP-decorated tool directly, across FastMCP versions."""
    fn = None
    try:
        fn = srv.mcp._tool_manager.get_tool(name).fn
    except Exception:
        fn = getattr(srv, name, None)
    assert fn is not None, f"tool {name} not registered"
    return fn(*args, **kwargs)


# ---------------------------------------------------------------- registration

def test_tools_registered():
    names = set()
    try:
        names = {t.name for t in srv.mcp._tool_manager.list_tools()}
    except Exception:
        pass
    expected = {"screen_help", "computer_agent_task", "panel_state", "panel_move",
                "panel_close", "panel_force_kill", "agent_session_info",
                "stop_current_task"}
    assert expected <= names or expected <= {n for n in dir(srv) if not n.startswith("_")}


# ---------------------------------------------------------------- screen_help

def test_screen_help_happy(monkeypatch):
    from voice_computer_use.execution import screen_capture
    from voice_computer_use.voice import vision, computer_agent as ca

    seen = {}

    def fake_capture():
        return {"ok": True, "path": "/tmp/opencode/fake.png", "width": 1920, "height": 1080}

    def fake_analyze(question, image_path, **kw):
        seen.update(question=question, image_path=image_path, **kw)
        return {"ok": True, "text": "The button is top-left.", "model": "m1"}

    monkeypatch.setattr(screen_capture, "capture_screenshot", fake_capture)
    monkeypatch.setattr(vision, "analyze_screen", fake_analyze)
    monkeypatch.setattr(ca, "get_or_create_session_id", lambda: "ses_test123")
    monkeypatch.setattr(ca, "SESSION_TITLE", "TitleTest")

    r = call("screen_help", "where is the button?")
    assert r["ok"] is True
    assert r["reply"] == "The button is top-left."
    assert r["model"] == "m1"
    assert r["screenshot"]["path"] == "/tmp/opencode/fake.png"
    assert seen["mode"] == "guide"
    assert seen["image_size"] == (1920, 1080)
    assert seen["session_id"] == "ses_test123"
    assert seen["title"] == "TitleTest"
    assert seen["image_path"] == "/tmp/opencode/fake.png"


def test_screen_help_capture_error_passthrough(monkeypatch):
    from voice_computer_use.execution import screen_capture

    err = {"ok": False, "error_code": "SCREENSHOT_FAILED", "detail": "nope"}
    monkeypatch.setattr(screen_capture, "capture_screenshot", lambda: err)
    r = call("screen_help", "q?")
    assert r == err


def test_screen_help_vision_error(monkeypatch):
    from voice_computer_use.execution import screen_capture
    from voice_computer_use.voice import vision

    monkeypatch.setattr(screen_capture, "capture_screenshot",
                        lambda: {"ok": True, "path": "/tmp/x.png", "width": 10, "height": 10})
    monkeypatch.setattr(vision, "analyze_screen",
                        lambda *a, **k: {"ok": False, "error_code": "VISION_EMPTY", "detail": "empty"})
    r = call("screen_help", "q?")
    assert r["ok"] is False
    assert r["error_code"] == "VISION_EMPTY"
    assert r["screenshot"]["path"] == "/tmp/x.png"


# ---------------------------------------------------------------- agent task

def test_computer_agent_task_ignores_max_steps_when_unsupported(monkeypatch):
    from voice_computer_use.voice import computer_agent as ca

    def fake(task):  # no max_steps kwarg
        return {"ok": True, "reply": f"did: {task}", "intent": "computer_agent"}

    monkeypatch.setattr(ca, "run_computer_agent", fake)
    r = call("computer_agent_task", "open settings", max_steps=3)
    assert r["ok"] is True
    assert r["reply"] == "did: open settings"


def test_computer_agent_task_passes_max_steps_when_supported(monkeypatch):
    from voice_computer_use.voice import computer_agent as ca

    seen = {}

    def fake(task, *, max_steps=None):
        seen["max_steps"] = max_steps
        return {"ok": True, "reply": "ok"}

    monkeypatch.setattr(ca, "run_computer_agent", fake)
    r = call("computer_agent_task", "task", max_steps=7)
    assert r["ok"] is True
    assert seen["max_steps"] == 7


# ---------------------------------------------------------------- panel tools

def test_panel_state_not_running(monkeypatch, tmp_path):
    # Real _panel_rpc against a socket path under tmp_path that does not exist.
    monkeypatch.setenv("VOICE_PANEL_SOCKET", str(tmp_path / "nope" / "panel.sock"))
    r = call("panel_state")
    assert r == {"ok": False, "error_code": "PANEL_NOT_RUNNING"}


def test_panel_rpc_helper_missing_socket(tmp_path, monkeypatch):
    monkeypatch.setenv("VOICE_PANEL_SOCKET", str(tmp_path / "absent.sock"))
    assert srv._panel_rpc({"cmd": "state"}, timeout=0.2) is None


def test_panel_tools_rpc_payloads(monkeypatch):
    sent = []

    def fake_rpc(payload, timeout=1.2):
        sent.append(payload)
        return {"ok": True, "cmd": payload["cmd"]}

    monkeypatch.setattr(srv, "_panel_rpc", fake_rpc)

    assert call("panel_state")["ok"] is True
    assert call("panel_move", "top-right") == {"ok": True, "cmd": "move_panel"}
    assert call("panel_close")["ok"] is True
    assert call("panel_force_kill")["ok"] is True
    assert sent == [
        {"cmd": "state"},
        {"cmd": "move_panel", "where": "top-right"},
        {"cmd": "close_panel"},
        {"cmd": "force_kill"},
    ]


def test_panel_move_invalid_position(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("rpc must not be called for invalid position")

    monkeypatch.setattr(srv, "_panel_rpc", boom)
    r = call("panel_move", "diagonal-moon")
    assert r["ok"] is False
    assert r["error_code"] == "INVALID_POSITION"


def test_panel_unavailable(monkeypatch):
    monkeypatch.setattr(srv, "_panel_rpc", lambda payload, timeout=1.2: None)
    for name, args in [("panel_state", ()), ("panel_move", ("left",)),
                       ("panel_close", ()), ("panel_force_kill", ())]:
        r = call(name, *args)
        assert r["ok"] is False and r["error_code"] == "PANEL_NOT_RUNNING", name


# ---------------------------------------------------------------- session info / stop

def test_agent_session_info_sanitized(monkeypatch, tmp_path):
    from voice_computer_use.voice import computer_agent as ca

    state = tmp_path / "agent_session.json"
    state.write_text(json.dumps({"session_id": "ses_file_secret", "pid": 4242}))
    monkeypatch.setenv("VOICE_AGENT_SESSION_PATH", str(state))
    monkeypatch.setattr(ca, "_LIFETIME_SESSION_ID", "ses_live")

    r = call("agent_session_info")
    assert r["ok"] is True
    assert r["session_id"] == "ses_live"
    assert r["title"] == ca.SESSION_TITLE
    assert r["state_file"]["exists"] is True
    assert r["state_file"]["path"] == str(state)
    assert r["state_file"]["pid"] == 4242
    assert r["state_file"]["has_session_id"] is True
    assert "ses_file_secret" not in json.dumps(r)


def test_agent_session_info_no_state_file(monkeypatch, tmp_path):
    monkeypatch.setenv("VOICE_AGENT_SESSION_PATH", str(tmp_path / "missing.json"))
    r = call("agent_session_info")
    assert r["state_file"]["exists"] is False
    assert r["state_file"]["pid"] is None
    assert r["state_file"]["has_session_id"] is False


def test_stop_current_task(monkeypatch):
    from voice_computer_use.voice import orchestrator

    calls = []
    monkeypatch.setattr(orchestrator, "cancel_current", lambda: calls.append(1) or True)
    r = call("stop_current_task")
    assert r == {"ok": True, "cancelled": True}
    assert calls == [1]


# ---------------------------------------------------------------- kill switch

def test_kill_switch_blocks_tools(monkeypatch):
    monkeypatch.setattr(pol, "kill_active", lambda: True)

    def boom(*a, **k):
        raise AssertionError("must not run under kill switch")

    monkeypatch.setattr(srv, "_panel_rpc", boom)
    assert call("panel_state")["error_code"] == "KILL_SWITCH_ACTIVE"
    assert call("panel_move", "left")["error_code"] == "KILL_SWITCH_ACTIVE"

    from voice_computer_use.voice import computer_agent as ca
    monkeypatch.setattr(ca, "run_computer_agent", boom)
    assert call("computer_agent_task", "x")["error_code"] == "KILL_SWITCH_ACTIVE"

    from voice_computer_use.execution import screen_capture
    monkeypatch.setattr(screen_capture, "capture_screenshot", boom)
    assert call("screen_help", "q")["error_code"] == "KILL_SWITCH_ACTIVE"

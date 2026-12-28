"""Tests for the crash-isolated AT-SPI bridge.  Never touches real AT-SPI:
the child runner is monkeypatched with fake payloads."""
import json
import subprocess
import sys

import pytest

from voice_computer_use.execution import atspi_bridge as B


def _fake_snapshot_payload(**over):
    payload = {
        "ok": True,
        "app": "Firefox",
        "window_title": "Inbox - Mozilla Firefox",
        "window_index": 1,
        "nodes": [
            {"ref": "e1", "role": "push button", "name": "Send",
             "actions": ["click", "press", "activate", "extra"],
             "bounds": [10, 20, 80, 24], "path": [0, 2], "window_index": 1},
            {"ref": "e2", "role": "password text", "name": "hunter2-secret",
             "actions": [], "bounds": [10, 60, 200, 24], "path": [0, 3],
             "window_index": 1},
            {"role": "entry", "name": "x" * 300, "actions": ["settext"],
             "bounds": "bogus", "path": (1, 0)},
        ],
    }
    payload.update(over)
    return payload


def test_snapshot_parsing_redaction_and_truncation(monkeypatch):
    seen = {}

    def fake(payload, timeout=3.0):
        seen["payload"] = payload
        seen["timeout"] = timeout
        return _fake_snapshot_payload()

    monkeypatch.setattr(B, "run_child", fake)
    snap = B.snapshot("fire", interactive_only=True, max_nodes=7, timeout=1.25)
    assert seen["payload"] == {"op": "snapshot", "app_query": "fire",
                               "interactive_only": True, "max_nodes": 7}
    assert seen["timeout"] == 1.25
    assert snap["ok"] is True
    assert snap["app"] == "Firefox"
    assert snap["window_title"] == "Inbox - Mozilla Firefox"
    assert snap["window_index"] == 1
    n1, n2, n3 = snap["nodes"]
    assert n1 == {"ref": "e1", "role": "push button", "name": "Send",
                  "actions": ["click", "press", "activate"],
                  "bounds": [10, 20, 80, 24], "path": [0, 2], "window_index": 1}
    # password name redacted even if the child leaked it
    assert n2["name"] == "[REDACTED]"
    # missing ref auto-assigned, long name capped at 120, bogus bounds -> None,
    # tuple path -> list, missing window_index -> snapshot-level index
    assert n3["ref"] == "e3"
    assert len(n3["name"]) == 120
    assert n3["bounds"] is None
    assert n3["path"] == [1, 0]
    assert n3["window_index"] == 1
    assert snap["text"] == "" or "Send" in snap["text"]  # generated when absent


def test_snapshot_text_from_child_preserved(monkeypatch):
    monkeypatch.setattr(B, "run_child",
                        lambda payload, timeout=3.0: _fake_snapshot_payload(text="hi"))
    assert B.snapshot("Firefox")["text"] == "hi"


def test_snapshot_generates_text_when_child_omits_it(monkeypatch):
    monkeypatch.setattr(B, "run_child", lambda payload, timeout=3.0: _fake_snapshot_payload())
    snap = B.snapshot("Firefox")
    assert '[e1] push button "Send" [actions: click,press,activate] @ (10,20,80,24)' in snap["text"]
    assert "[REDACTED]" in snap["text"]
    assert "hunter2" not in snap["text"]


@pytest.mark.parametrize("code", ["ATSPI_UNAVAILABLE", "ATSPI_TIMEOUT", "APP_NOT_FOUND"])
def test_snapshot_error_codes_preserved(monkeypatch, code):
    monkeypatch.setattr(B, "run_child",
                        lambda payload, timeout=3.0: {"ok": False, "error_code": code, "detail": "d"})
    snap = B.snapshot("nope")
    assert snap == {"ok": False, "error_code": code, "detail": "d"}


def test_snapshot_garbage_child_result(monkeypatch):
    monkeypatch.setattr(B, "run_child", lambda payload, timeout=3.0: None)
    snap = B.snapshot("x")
    assert snap["ok"] is False
    assert snap["error_code"] == "ATSPI_UNAVAILABLE"


def test_click_ref_success_and_payload(monkeypatch):
    seen = {}

    def fake(payload, timeout=3.0):
        seen.update(payload=payload, timeout=timeout)
        return {"ok": True, "method": "atspi_action:click"}

    monkeypatch.setattr(B, "run_child", fake)
    out = B.click_ref("Firefox", "Inbox", 1, [0, 2], "push button", "Send", timeout=2.0)
    assert out == {"ok": True, "method": "atspi_action:click"}
    assert seen["timeout"] == 2.0
    assert seen["payload"] == {"op": "click", "app_query": "Firefox",
                               "window_title": "Inbox", "window_index": 1,
                               "path": [0, 2], "role": "push button", "name": "Send"}


@pytest.mark.parametrize("code", ["OBJECT_GONE", "STALE_REF", "NO_ACTION",
                                  "ATSPI_TIMEOUT", "ATSPI_UNAVAILABLE"])
def test_click_ref_errors(monkeypatch, code):
    monkeypatch.setattr(B, "run_child",
                        lambda payload, timeout=3.0: {"ok": False, "error_code": code, "detail": "x"})
    out = B.click_ref("a", "t", 0, [0], "push button", "B")
    assert out["ok"] is False
    assert out["error_code"] == code


def test_click_ref_missing_method_defaults(monkeypatch):
    monkeypatch.setattr(B, "run_child", lambda payload, timeout=3.0: {"ok": True})
    assert B.click_ref("a", "t", 0, [], "r", "n")["ok"] is True


def test_type_ref_success_and_payload(monkeypatch):
    seen = {}

    def fake(payload, timeout=3.0):
        seen.update(payload=payload, timeout=timeout)
        return {"ok": True, "method": "atspi_insert_text", "chars": 5}

    monkeypatch.setattr(B, "run_child", fake)
    out = B.type_ref("Firefox", "Inbox", 0, [1], "entry", "To", "hello",
                     clear_first=True, timeout=9.0)
    assert out == {"ok": True, "method": "atspi_insert_text", "chars": 5}
    assert seen["payload"]["op"] == "type"
    assert seen["payload"]["text"] == "hello"
    assert seen["payload"]["clear_first"] is True
    assert seen["timeout"] == 9.0


def test_type_ref_error(monkeypatch):
    monkeypatch.setattr(B, "run_child",
                        lambda payload, timeout=3.0: {"ok": False, "error_code": "OBJECT_GONE"})
    out = B.type_ref("a", "t", 0, [0], "entry", "x", "hi")
    assert out["ok"] is False and out["error_code"] == "OBJECT_GONE"


def test_run_child_parses_last_json_line(monkeypatch):
    class Proc:
        returncode = 0
        stdout = "noise\n" + json.dumps({"ok": True, "v": 1}) + "\n"
        stderr = ""

    calls = {}

    def fake_run(argv, **kw):
        calls.update(argv=argv, kw=kw)
        return Proc()

    monkeypatch.setattr(B.subprocess, "run", fake_run)
    out = B.run_child({"op": "snapshot"}, timeout=1.5)
    assert out == {"ok": True, "v": 1}
    assert calls["argv"] == [sys.executable, "-m",
                             "voice_computer_use.execution.atspi_bridge"]
    assert calls["kw"]["timeout"] == 1.5
    assert json.loads(calls["kw"]["input"]) == {"op": "snapshot"}


def test_run_child_timeout(monkeypatch):
    def raising(*a, **kw):
        raise subprocess.TimeoutExpired(cmd=a[0] if a else "x", timeout=kw.get("timeout"))

    monkeypatch.setattr(B.subprocess, "run", raising)
    out = B.run_child({"op": "snapshot"}, timeout=0.1)
    assert out["ok"] is False
    assert out["error_code"] == "ATSPI_TIMEOUT"


def test_run_child_signal_death_is_unavailable(monkeypatch):
    class Proc:
        returncode = -5  # SIGTRAP
        stdout = ""
        stderr = "trap"

    monkeypatch.setattr(B.subprocess, "run", lambda *a, **kw: Proc())
    out = B.run_child({"op": "snapshot"})
    assert out["error_code"] == "ATSPI_UNAVAILABLE"
    assert "signal" in out["detail"]


def test_run_child_bad_output_is_unavailable(monkeypatch):
    class Proc:
        returncode = 0
        stdout = "not json at all"
        stderr = ""

    monkeypatch.setattr(B.subprocess, "run", lambda *a, **kw: Proc())
    assert B.run_child({})["error_code"] == "ATSPI_UNAVAILABLE"


def test_format_snapshot_for_prompt():
    snap = _fake_snapshot_payload()
    snap["nodes"][1]["name"] = "[REDACTED]"
    snap["nodes"][2]["name"] = "x" * 300
    text = B.format_snapshot_for_prompt(snap)
    lines = text.splitlines()
    assert lines[0] == '[e1] push button "Send" [actions: click,press,activate] @ (10,20,80,24)'
    assert '[REDACTED]' in text


def test_format_redacts_password_even_if_unredacted():
    snap = _fake_snapshot_payload()  # node e2 carries a fake secret name
    text = B.format_snapshot_for_prompt(snap)
    assert "hunter2-secret" not in text
    assert "[REDACTED]" in text


def test_format_empty_and_not_ok():
    assert B.format_snapshot_for_prompt({"ok": False, "error_code": "APP_NOT_FOUND"}) == ""
    assert B.format_snapshot_for_prompt({"ok": True, "nodes": []}) == ""
    assert B.format_snapshot_for_prompt({}) == ""
    assert B.format_snapshot_for_prompt(None) == ""  # type: ignore[arg-type]


def test_format_truncation():
    snap = {"ok": True, "nodes": [
        {"ref": f"e{i}", "role": "push button", "name": f"Button number {i}",
         "actions": ["click"], "bounds": [i, i, 10, 10], "path": [i]}
        for i in range(1, 200)]}
    text = B.format_snapshot_for_prompt(snap, max_chars=300)
    assert len(text) <= 300
    assert text.startswith('[e1] push button "Button number 1"')
    # truncation lands on a whole line (no partial trailing line)
    assert text.splitlines()[-1].endswith(")")


def test_format_truncation_tiny_budget():
    snap = {"ok": True, "nodes": [
        {"ref": "e1", "role": "push button", "name": "A very long button name here",
         "actions": [], "bounds": None, "path": []}]}
    text = B.format_snapshot_for_prompt(snap, max_chars=20)
    assert len(text) <= 20


def test_child_dispatch_unknown_op_and_bad_payload():
    assert B._child_dispatch({"op": "bogus"})["error_code"] == "ATSPI_UNAVAILABLE"
    assert B._child_dispatch("nope")["ok"] is False
    assert B._child_dispatch({})["ok"] is False


def test_child_help_exits_cleanly_without_atspi():
    proc = subprocess.run(
        [sys.executable, "-m", "voice_computer_use.execution.atspi_bridge", "--help"],
        capture_output=True, text=True, timeout=10)
    assert proc.returncode == 0
    assert "stdin" in proc.stdout


def test_child_bad_stdin_json_one_line():
    proc = subprocess.run(
        [sys.executable, "-m", "voice_computer_use.execution.atspi_bridge"],
        input="not-json", capture_output=True, text=True, timeout=10)
    assert proc.returncode == 0
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    assert len(lines) == 1
    assert json.loads(lines[0])["error_code"] == "ATSPI_UNAVAILABLE"

"""Brain loop tests: fake MODEL_CALLER + fake tools/task-manager, no network."""
import json
import sys
import threading
import types

import pytest

from voice_computer_use.voice import brain

TOOL_NAMES = {"open_app", "screen_agent", "alt_tool", "chat_tool", "known_tool"}


class FakeTaskManager:
    def __init__(self):
        self.tasks = {}
        self._n = 0

    def create(self, raw_text, model=""):
        self._n += 1
        tid = f"task-{self._n}"
        self.tasks[tid] = {"id": tid, "raw_text": raw_text, "model": model,
                           "state": "understanding", "history": [], "pending": None,
                           "interpretation": "", "reply": None, "error_code": None}
        return dict(self.tasks[tid])

    def get(self, tid):
        t = self.tasks.get(tid)
        return dict(t) if t else None

    def update(self, tid, **f):
        if tid in self.tasks:
            self.tasks[tid].update(f)
        return self.get(tid)

    def append_history(self, tid, entry):
        if tid in self.tasks:
            self.tasks[tid]["history"].append(entry)

    def set_pending(self, tid, question):
        if tid in self.tasks:
            self.tasks[tid]["pending"] = question
            self.tasks[tid]["state"] = "waiting_user"

    def clear_pending(self, tid):
        if tid in self.tasks:
            self.tasks[tid]["pending"] = None

    def complete(self, tid, reply):
        if tid in self.tasks:
            self.tasks[tid].update(state="done", reply=reply, pending=None)

    def fail(self, tid, error_code, reply):
        if tid in self.tasks:
            self.tasks[tid].update(state="failed", error_code=error_code, reply=reply)

    def cancel(self, tid):
        if tid in self.tasks:
            self.tasks[tid].update(state="cancelled")

    def format_for_prompt(self, task=None):
        if isinstance(task, dict) and task.get("id") in self.tasks:
            t = self.tasks[task["id"]]
            return f"state={t['state']} pending={t.get('pending')}"
        return ""


def make_tools(monkeypatch, behaviours=None):
    """Inject a fake voice.tools module. behaviours: name -> dict | callable."""
    behaviours = behaviours or {}
    calls = []
    mod = types.ModuleType("voice_computer_use.voice.tools")
    mod.TOOLS = {n: {"description": n} for n in TOOL_NAMES}
    mod.APP_CATALOGUE = {
        "telegram": {"label": "Telegram"},
        "brave": {"label": "Brave"},
    }
    mod.catalogue_for_prompt = lambda: [
        {"name": n, "description": f"do {n}", "required": []} for n in sorted(TOOL_NAMES)
    ]
    mod.resolve_app = lambda app: {"app": app}

    def execute_tool(name, args, *, cancel_event=None, progress=None):
        calls.append((name, dict(args or {})))
        b = behaviours.get(name, {"ok": True})
        if callable(b):
            return b(name, args)
        return dict(b)

    mod.execute_tool = execute_tool
    monkeypatch.setitem(sys.modules, "voice_computer_use.voice.tools", mod)
    return mod, calls


@pytest.fixture()
def loop_env(monkeypatch):
    """Fixed context + fresh fake task manager; MODEL_CALLER set per-test."""
    monkeypatch.setattr(brain, "build_context", lambda *a, **k: "fixed context")
    monkeypatch.setattr(brain, "MODEL_CALLER", None)
    return FakeTaskManager()


def run_loop(tm, monkeypatch, responses, text="hi", **kw):
    caller = brain.make_fake_caller(responses)
    monkeypatch.setattr(brain, "MODEL_CALLER", caller)
    kw.setdefault("task_manager_obj", tm)
    return brain.run_brain_loop(text, **kw), caller


# --------------------------------------------------------------- parsing
def test_parse_fenced_and_prose():
    fenced = '```json\n{"reply": "سلام", "tool_calls": []}\n```'
    out = brain.parse_brain_response(fenced)
    assert out == {"reply": "سلام", "tool_calls": []}
    prose = 'Sure! {"reply": "ok", "tool_calls": [{"name": "open_app", "arguments": {"app": "telegram"}}]} done'
    out = brain.parse_brain_response(prose)
    assert out["reply"] == "ok"
    assert out["tool_calls"] == [{"name": "open_app", "arguments": {"app": "telegram"}}]


def test_parse_singular_and_invalid_entries():
    out = brain.parse_brain_response(
        '{"reply": "x", "tool_call": {"name": "open_app", "arguments": {"app": "brave"}}}')
    assert out["tool_calls"] == [{"name": "open_app", "arguments": {"app": "brave"}}]
    out = brain.parse_brain_response(
        '{"reply": 42, "tool_calls": [{"arguments": {}}, "junk", {"name": "open_app"}, {"name": "open_app", "arguments": "bad"}]}')
    assert out["reply"] == ""
    assert out["tool_calls"] == [{"name": "open_app", "arguments": {}},
                                  {"name": "open_app", "arguments": {}}]
    assert brain.parse_brain_response("no json here") is None
    assert brain.parse_brain_response("") is None


def test_validate_unknown_tool_filtered(monkeypatch):
    make_tools(monkeypatch)
    valid, rejected = brain.validate_tool_calls([
        {"name": "open_app", "arguments": {"app": "telegram"}},
        {"name": "invented_tool", "arguments": {}},
    ])
    assert valid == [{"name": "open_app", "arguments": {"app": "telegram"}}]
    assert rejected == [{"name": "invented_tool", "error_code": "UNKNOWN_TOOL"}]


def test_make_fake_caller_queue():
    caller = brain.make_fake_caller([{"reply": "a", "tool_calls": []}, '{"reply": "b", "tool_calls": []}'])
    r1 = caller("p1", "medium", "hi")
    assert r1["ok"] and json.loads(r1["text"])["reply"] == "a"
    r2 = caller("p2", "low", "hi")
    assert json.loads(r2["text"])["reply"] == "b"
    assert caller("p3", "low", "hi")["ok"] is False
    assert [c["effort"] for c in caller.calls] == ["medium", "low", "low"]


def test_brain_mode_env(monkeypatch):
    monkeypatch.setenv("VOICE_BRAIN_MODE", "LLM")
    assert brain.brain_mode() == "llm"
    monkeypatch.setenv("VOICE_BRAIN_MODE", "Legacy")
    assert brain.brain_mode() == "legacy"


# --------------------------------------------------------------- build_context / prompt
def test_build_context_with_mocked_bridges(monkeypatch):
    make_tools(monkeypatch)
    from voice_computer_use.execution import bridges
    monkeypatch.setattr(bridges, "active_window",
                        lambda: {"app_id": "org.telegram.desktop", "title": "ت" * 200})
    monkeypatch.setattr(bridges, "list_windows", lambda: [
        {"app_id": f"app{i}", "title": f"win{i}"} for i in range(20)])
    from voice_computer_use.voice import memory
    monkeypatch.setattr(memory, "recent", lambda turns=2, max_chars=4000: [
        {"role": "user", "content": "سلام"}, {"role": "assistant", "content": "hello"}])
    # undo fixture override of build_context is not active here (plain test)
    ctx = brain.build_context("سلام")
    assert "org.telegram.desktop" in ctx
    assert "app11" in ctx and "app12" not in ctx  # max 12 windows
    assert "سلام" in ctx
    assert "telegram" in ctx  # app catalogue hints


def test_build_prompt_instructions(monkeypatch):
    make_tools(monkeypatch)
    p = brain.build_prompt("تلویام رو باز کن تبگرام")
    assert "ONLY" in p and "JSON" in p
    assert "تبگرام" in p
    assert "open_app" in p  # catalogue included
    assert "تلویام رو باز کن تبگرام" in p  # raw user text present


# --------------------------------------------------------------- loop
def test_pure_chat_done_no_tools(loop_env, monkeypatch):
    _, calls = make_tools(monkeypatch)
    res, caller = run_loop(loop_env, monkeypatch,
                           [{"reply": "Hello!", "tool_calls": []}], text="hello")
    assert res["ok"] and res["done"] and res["reply"] == "Hello!"
    assert res["tool_calls"] == [] and calls == []
    assert res["state"] == "done" and res["task_id"]
    task = loop_env.get(res["task_id"])
    assert task["state"] == "done" and task["reply"] == "Hello!"
    assert caller.calls[0]["effort"] == "medium"  # understand effort round 0


def test_tool_executes_then_done(loop_env, monkeypatch):
    _, calls = make_tools(monkeypatch, {"open_app": {"ok": True, "opened": "telegram"}})
    progress = []
    res, caller = run_loop(loop_env, monkeypatch, [
        {"reply": "", "tool_calls": [{"name": "open_app", "arguments": {"app": "telegram"}}]},
        {"reply": "Opened Telegram.", "tool_calls": []},
    ], text="open telegram", on_progress=progress.append)
    assert res["ok"] and res["done"] and res["reply"] == "Opened Telegram."
    assert calls == [("open_app", {"app": "telegram"})]
    assert res["tool_calls"] == [{"name": "open_app", "arguments": {"app": "telegram"}}]
    assert res["observations"][0]["ok"] is True
    assert "Tool: open_app" in progress
    assert caller.calls[1]["effort"] == "low"  # continuation effort


def test_ask_question_waiting_and_pending(loop_env, monkeypatch):
    make_tools(monkeypatch)
    res, _ = run_loop(loop_env, monkeypatch,
                      [{"reply": "Which chat?", "tool_calls": []}], text="search it")
    assert res["ok"] and res["asked"] and res["state"] == "waiting_user"
    assert loop_env.get(res["task_id"])["pending"] == "Which chat?"


def test_ask_flag_without_question_mark(loop_env, monkeypatch):
    make_tools(monkeypatch)
    res, _ = run_loop(loop_env, monkeypatch,
                      [{"reply": "کدوم گروه", "tool_calls": [], "ask": True}], text="گروه رو باز کن")
    assert res["asked"] and res["state"] == "waiting_user"


def test_screen_agent_asked_propagates(loop_env, monkeypatch):
    make_tools(monkeypatch, {"screen_agent": {"ok": True, "asked": True,
                                                "reply": "Which button?"}})
    res, _ = run_loop(loop_env, monkeypatch, [
        {"reply": "", "tool_calls": [{"name": "screen_agent", "arguments": {"task": "click save"}}]},
    ], text="save it")
    assert res["ok"] and res["asked"] and res["reply"] == "Which button?"
    assert loop_env.get(res["task_id"])["pending"] == "Which button?"


def test_tool_failure_fed_back_and_recovers(loop_env, monkeypatch):
    make_tools(monkeypatch, {
        "open_app": {"ok": False, "error_code": "APP_NOT_FOUND"},
        "alt_tool": {"ok": True},
    })
    res, caller = run_loop(loop_env, monkeypatch, [
        {"reply": "", "tool_calls": [{"name": "open_app", "arguments": {"app": "telegram"}}]},
        {"reply": "", "tool_calls": [{"name": "alt_tool", "arguments": {}}]},
        {"reply": "Done via alt.", "tool_calls": []},
    ], text="open telegram please do it")
    assert res["ok"] and res["done"] and res["reply"] == "Done via alt."
    assert "APP_NOT_FOUND" in json.dumps(res["observations"], ensure_ascii=False)
    # second prompt must contain the failure observation
    assert "APP_NOT_FOUND" in caller.calls[1]["prompt"]


def test_max_rounds_exhausted_human_failure(loop_env, monkeypatch):
    make_tools(monkeypatch, {"open_app": {"ok": False, "error_code": "APP_NOT_FOUND"}})
    res, _ = run_loop(loop_env, monkeypatch, [
        {"reply": "", "tool_calls": [{"name": "open_app", "arguments": {}}]},
        {"reply": "", "tool_calls": [{"name": "open_app", "arguments": {}}]},
    ], text="بازش کن", max_rounds=2)
    assert res["ok"] is False and res["state"] == "failed"
    assert res["error_code"] == "APP_NOT_FOUND"
    assert "APP_NOT_FOUND" not in res["reply"] and "MAX_ROUNDS" not in res["reply"]
    assert res["reply"]  # human Persian text


def test_cancel_between_rounds(loop_env, monkeypatch):
    cancel = threading.Event()

    def behaviour(name, args):
        cancel.set()
        return {"ok": True}

    make_tools(monkeypatch, {"open_app": behaviour})
    res, _ = run_loop(loop_env, monkeypatch, [
        {"reply": "", "tool_calls": [{"name": "open_app", "arguments": {}}]},
        {"reply": "should not happen", "tool_calls": []},
    ], text="open it now please", cancel_event=cancel)
    assert res["ok"] is False and res["error_code"] == "CANCELLED"
    assert res["state"] == "cancelled"


def test_cancel_before_start(loop_env, monkeypatch):
    make_tools(monkeypatch)
    cancel = threading.Event()
    cancel.set()
    res, caller = run_loop(loop_env, monkeypatch,
                           [{"reply": "hi", "tool_calls": []}], text="hi", cancel_event=cancel)
    assert res["error_code"] == "CANCELLED" and caller.calls == []


def test_dry_run_does_not_execute(loop_env, monkeypatch):
    _, calls = make_tools(monkeypatch)
    res, _ = run_loop(loop_env, monkeypatch, [
        {"reply": "Opening.", "tool_calls": [{"name": "open_app", "arguments": {"app": "telegram"}}]},
    ], text="open telegram", execute=False)
    assert res["ok"] and res["dry_run"] is True
    assert calls == []
    assert res["tool_calls"] == [{"name": "open_app", "arguments": {"app": "telegram"}}]
    assert res["state"] == "understanding"
    assert loop_env.get(res["task_id"])["state"] == "understanding"


def test_model_caller_failure(loop_env, monkeypatch):
    make_tools(monkeypatch)
    res, _ = run_loop(loop_env, monkeypatch,
                      [{"ok": False, "error_code": "BRAIN_TIMEOUT", "detail": "boom"}],
                      text="انجامش بده")
    assert res["ok"] is False and res["error_code"] == "BRAIN_TIMEOUT"
    assert "BRAIN_TIMEOUT" not in res["reply"]
    assert loop_env.get(res["task_id"])["state"] == "failed"


def test_parse_failure_retries_once_then_fails(loop_env, monkeypatch):
    make_tools(monkeypatch)
    res, caller = run_loop(loop_env, monkeypatch, ["not json", "still not json"], text="do it now")
    assert res["ok"] is False and res["error_code"] == "BRAIN_PARSE_FAILED"
    assert len(caller.calls) == 2
    assert "Respond with ONLY valid JSON." in caller.calls[1]["prompt"]


def test_unknown_tool_fed_back_then_done(loop_env, monkeypatch):
    make_tools(monkeypatch)
    res, caller = run_loop(loop_env, monkeypatch, [
        {"reply": "", "tool_calls": [{"name": "invented_tool", "arguments": {}}]},
        {"reply": "Sorry, done.", "tool_calls": []},
    ], text="do the thing now please")
    assert res["ok"] and res["done"]
    assert "UNKNOWN_TOOL" in caller.calls[1]["prompt"]
    assert res["observations"][-1]["error_code"] == "UNKNOWN_TOOL" or res["observations"]


def test_call_opencode_unavailable(monkeypatch):
    monkeypatch.setattr(brain, "find_opencode_exe", lambda: None, raising=False)
    # _call_opencode imports find_opencode_exe from opencode_cli module itself;
    # patch there too so both paths are covered.
    from voice_computer_use.voice import opencode_cli
    monkeypatch.setattr(opencode_cli, "find_opencode_exe", lambda: None)
    out = brain._call_opencode("prompt", task_text="hi")
    assert out["ok"] is False and out["error_code"] == "BRAIN_UNAVAILABLE"

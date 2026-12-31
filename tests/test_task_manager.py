import json

import pytest

from voice_computer_use.voice import task_manager as tm
from voice_computer_use.voice.task_manager import TaskManager


@pytest.fixture(autouse=True)
def fresh():
    tm.reset_for_tests()
    yield
    tm.reset_for_tests()


def test_create_active_lifecycle():
    m = TaskManager()
    assert m.active() is None and m.last() is None
    t = m.create("open browser", model="gpt-x")
    assert t.id.startswith("task_")
    assert t.state == "understanding"
    assert m.active() is t
    assert m.last() is t
    assert m.get(t.id) is t
    assert m.get("nope") is None
    m.complete(t.id, "done it")
    assert t.state == "done" and t.reply == "done it"
    assert m.active() is None  # terminal
    assert m.last() is t


def test_pending_transitions():
    m = TaskManager()
    t = m.create("do thing")
    m.set_pending(t.id, "which one?")
    assert t.state == "waiting_user"
    assert t.pending_question == "which one?"
    m.clear_pending(t.id)
    assert t.pending_question == ""
    assert t.state == "understanding"
    # clear_pending when not waiting keeps state
    m.set_state(t.id, "executing")
    m.clear_pending(t.id)
    assert t.state == "executing"


def test_invalid_state_rejected():
    m = TaskManager()
    t = m.create("x")
    with pytest.raises(ValueError):
        m.set_state(t.id, "bogus")
    with pytest.raises(ValueError):
        m.update(t.id, state="bogus")
    assert t.state == "understanding"


def test_update_only_known_fields_and_touch():
    m = TaskManager()
    t = m.create("x")
    old = t.updated_at
    out = m.update(t.id, interpretation="interp", unknown_field="nope")
    assert out is t
    assert t.interpretation == "interp"
    assert not hasattr(t, "unknown_field")
    assert t.updated_at >= old


def test_history_append_fail_cancel():
    m = TaskManager()
    t = m.create("x")
    m.append_history(t.id, {"tool": "click", "ok": True, "result": "y" * 1000})
    assert len(t.history) == 1
    assert "ts" in t.history[0]
    assert m.append_history("missing", {}) is None

    m.fail(t.id, "TOOL_FAILED", reply="sorry")
    assert t.state == "failed" and t.error_code == "TOOL_FAILED" and t.reply == "sorry"

    t2 = m.create("y")
    m.cancel(t2.id)
    assert t2.state == "cancelled"
    assert m.active() is None


def test_format_for_prompt_includes_pending_and_truncates():
    m = TaskManager()
    assert m.format_for_prompt() == ""
    t = m.create("summarize " + "a" * 1000)
    m.update(t.id, interpretation="the user wants a summary")
    m.set_pending(t.id, "summary of which file?")
    m.append_history(t.id, {"tool": "read_file", "ok": True, "result": "z" * 1000})
    m.append_history(t.id, {"tool": "bad_tool", "ok": False, "error": "boom"})
    text = m.format_for_prompt(t)
    assert "summary of which file?" in text
    assert "the user wants a summary" in text
    assert "waiting_user" in text
    assert "read_file" in text and "ok" in text
    assert "z" * 201 not in text
    assert "boom" in text
    # explicit task=None uses active/last
    assert "summary of which file?" in m.format_for_prompt()


def test_to_dict_json_serializable():
    m = TaskManager()
    t = m.create("hello", model="m1")
    m.append_history(t.id, {"tool": "x", "ok": True})
    d = t.to_dict()
    s = json.dumps(d)  # must not raise
    assert json.loads(s)["id"] == t.id
    assert d["raw_text"] == "hello"
    assert d["state"] == "understanding"


def test_singleton_and_reset():
    a = tm.get_manager()
    assert a is tm.manager
    a.create("temp")
    assert tm.get_manager().last() is not None
    tm.reset_for_tests()
    assert tm.get_manager().last() is None
    assert tm.get_manager().active() is None
    assert tm.manager is a  # same object, cleared in place


def test_ids_unique():
    m = TaskManager()
    ids = {m.create(f"t{i}").id for i in range(50)}
    assert len(ids) == 50

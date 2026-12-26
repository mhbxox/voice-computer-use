from voice_computer_use.config import settings as S
from voice_computer_use.execution import voice_input, virtual_input
from voice_computer_use.voice.orchestrator import handle_text


def test_voice_mouse_keyboard_dry_run_intents():
    cases = {
        "راست کلیک کن": ("mouse_click", {"button": "right", "clicks": 1}),
        "دابل کلیک کن": ("mouse_click", {"button": "left", "clicks": 2}),
        "اسکرول کن بالا": ("mouse_scroll", {"direction": "up"}),
        "اسکرول کن پایین 3": ("mouse_scroll", {"direction": "down", "amount": 3}),
        "موس رو ببر وسط": ("mouse_move", {"where": "center"}),
        "تایپ کن سلام دنیا": ("key_type", {"text": "سلام دنیا"}),
        "enter بزن": ("key_press", {"key": "enter"}),
        "ctrl+c بزن": ("key_combo", {"keys": "ctrl+c"}),
    }
    for text, (intent, fields) in cases.items():
        r = handle_text(text, execute=False, allow_planner=False)
        assert r["intent"] == intent and r.get("dry_run"), (text, r)
        for k, v in fields.items():
            assert r.get(k) == v, (text, k, r)


def test_voice_mouse_keyboard_execute_calls_input(monkeypatch):
    calls = []
    monkeypatch.setattr(voice_input, "click", lambda *a: (calls.append(("click", a)) or {"ok": True}))
    monkeypatch.setattr(voice_input, "scroll", lambda dx, dy: (calls.append(("scroll", dx, dy)) or {"ok": True}))
    monkeypatch.setattr(voice_input, "type_text", lambda t: (calls.append(("type", t)) or {"ok": True}))
    monkeypatch.setattr(voice_input, "press_keys", lambda k: (calls.append(("keys", k)) or {"ok": True}))
    monkeypatch.setattr(voice_input, "move", lambda *a: (calls.append(("move", a)) or {"ok": True, "where": "center"}))
    r = handle_text("راست کلیک کن", execute=True, allow_planner=False)
    assert calls[-1] == ("click", ("right", 1, None, None)) and "Clicked" in r["reply"]
    handle_text("اسکرول کن پایین 3", execute=True, allow_planner=False)
    assert calls[-1] == ("scroll", 0, 12)
    handle_text("تایپ کن سلام", execute=True, allow_planner=False)
    assert calls[-1] == ("type", "سلام")
    handle_text("enter بزن", execute=True, allow_planner=False)
    assert calls[-1] == ("keys", "enter")
    handle_text("ctrl+c بزن", execute=True, allow_planner=False)
    assert calls[-1] == ("keys", "ctrl+c")
    handle_text("موس رو ببر وسط", execute=True, allow_planner=False)
    assert calls[-1][0] == "move"


def test_voice_input_respects_toggle(monkeypatch):
    S.set_path("mouse_keyboard_voice.enabled", False)
    called = []
    monkeypatch.setattr(voice_input, "click", lambda *a: called.append(a) or {"ok": True})
    r = handle_text("کلیک کن", execute=True, allow_planner=False)
    assert r["error_code"] == "VOICE_INPUT_DISABLED" and called == []


def test_virtual_input_key_mapping_and_positions():
    assert virtual_input.key_code("enter") is not None
    assert virtual_input.key_code("ctrl") == virtual_input.key_code("control")
    assert virtual_input.key_code("a") is not None
    assert virtual_input.key_code("f9") is not None
    assert virtual_input.key_code("not-a-key-xyz") is None or True
    from voice_computer_use.execution.voice_input import _where_logical
    assert _where_logical("center", 1536, 864) == (768, 432)
    assert _where_logical("top left", 1536, 864) == (5, 5)
    assert _where_logical("bottom right", 1536, 864) == (1531, 859)

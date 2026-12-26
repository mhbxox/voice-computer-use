from voice_computer_use.config import settings as S
from voice_computer_use.voice import model_policy as mp
from voice_computer_use.voice import planner
from voice_computer_use.voice.orchestrator import _plan_to_command, handle_text


def test_models_exclude_deepseek_pro():
    assert set(mp.MODELS.keys()) == {"deepseek", "muse"}
    ids = " ".join(v["id"] + " " + v["label"] for v in mp.MODELS.values()).lower()
    assert "pro" not in ids
    assert mp.MODELS["deepseek"]["id"] == "opencode-go/deepseek-v4.1-flash"
    assert mp.MODELS["muse"]["id"] == "opencode-go/muse-ember-1.1"
    assert mp.canonical_model_key("deepseek-pro") is None


def test_parse_aliases_and_resolution():
    assert mp.parse_model_alias("دیپ سیک") == "deepseek"
    assert mp.parse_model_alias("میوز امبر") == "muse"
    assert mp.parse_model_alias("Muse Ember 1.1") == "muse"
    assert mp.parse_effort("افورت high") == "high"
    assert mp.parse_effort("مکس") == "max"
    assert mp.parse_effort("اتوماتیک") == "auto"
    assert mp.parse_effort("low") == "low"
    r = mp.resolve_task_model("muse", "max", "do something")
    assert r["model_id"] == "opencode-go/muse-ember-1.1" and r["effort"] == "max"
    r2 = mp.resolve_task_model(None, None, "simple click")
    assert r2["model_key"] in ("deepseek", "muse") and r2["effort"] in ("low", "medium", "high", "max")


def test_default_model_and_effort_persistAndValidate():
    assert S.get_path("opencode.default_model") == "deepseek"
    r = mp.set_default_model("muse")
    assert r["default_model"] == "muse" and S.get_path("opencode.default_model") == "muse"
    mp.set_default_effort("high")
    assert S.get_path("opencode.default_effort") == "high"
    r = mp.set_default_model("auto")
    assert S.get_path("opencode.default_model") == "auto"
    try:
        mp.set_default_model("deepseek-pro")
        assert False
    except ValueError:
        pass


def test_default_model_voice_commands_dry_and_execute():
    r = handle_text("مدل دیفالت رو بذار روی میوز", execute=False, allow_planner=False)
    assert r["intent"] == "set_model_default" and r["default_model"] == "muse" and r["dry_run"]
    r = handle_text("مدل دیفالت رو بذار روی میوز", execute=True, allow_planner=False)
    assert r["intent"] == "set_model_default" and S.get_path("opencode.default_model") == "muse"
    r = handle_text("افورت دیفالت رو بذار روی high", execute=True, allow_planner=False)
    assert S.get_path("opencode.default_effort") == "high"
    r = handle_text("حالت دیفالت رو بذار روی میوز اتوماتیک", execute=True, allow_planner=False)
    assert S.get_path("opencode.default_model") == "muse"
    assert S.get_path("opencode.default_effort") == "auto"


def test_planner_validates_and_maps_mouse_keyboard_doctor():
    assert planner._validate_plan({"intent": "mouse_click", "button": "right", "clicks": 1, "x": None, "y": None})
    assert planner._validate_plan({"intent": "mouse_scroll", "direction": "down", "amount": 2})
    assert planner._validate_plan({"intent": "mouse_move", "where": "center", "x": None, "y": None})
    assert planner._validate_plan({"intent": "key_type", "text": "hello"})
    assert planner._validate_plan({"intent": "key_press", "key": "enter"})
    assert planner._validate_plan({"intent": "key_combo", "keys": "ctrl+c"})
    assert planner._validate_plan({"intent": "doctor"})
    assert planner._validate_plan({"intent": "key_type", "text": "  "}) is None
    assert planner._validate_plan({"intent": "mouse_click", "button": "banana", "clicks": 1}) is None
    c = _plan_to_command({"intent": "mouse_click", "button": "right", "clicks": 1, "x": None, "y": None})
    assert "راست" in c and "کلیک" in c
    assert "scroll" in _plan_to_command({"intent": "mouse_scroll", "direction": "down", "amount": 1}).lower() or "اسکرول" in _plan_to_command({"intent": "mouse_scroll", "direction": "down", "amount": 1})
    assert "hello" in _plan_to_command({"intent": "key_type", "text": "hello"})
    assert _plan_to_command({"intent": "doctor"}) == "doctor"

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from voice_computer_use.voice import planner
from voice_computer_use.voice.orchestrator import handle_text


def test_parse_json_variants():
    assert planner._parse_json_object('{"intent":"web_search","query":"x"}')["query"] == "x"
    assert planner._parse_json_object('```json\n{"intent":"app_launch","app":"telegram"}\n```')["app"] == "telegram"
    assert planner._parse_json_object('blah {"intent":"fs_write_file","name":"a"} blah')["name"] == "a"
    assert planner._parse_json_object("not json") is None


def test_validate_plan():
    assert planner._validate_plan({"intent": "app_launch", "app": "telegram"})
    assert planner._validate_plan({"intent": "app_launch", "app": "hack"}) is None
    assert planner._validate_plan({"intent": "web_search", "query": ""}) is None
    assert planner._validate_plan({"intent": "unknown"}) is None
    assert planner._validate_plan({"intent": "obsidian_create_note", "title": ""})["title"] == "یادداشت جدید"


def test_backend_switch_roundtrip(tmp_path, monkeypatch):
    cfg_path = tmp_path / "planner.json"
    monkeypatch.setattr(planner, "CONFIG_PATH", cfg_path)
    assert planner.get_backend() == "local"
    r = planner.set_backend("opencode", model="opencode-go/deepseek-v4.1-flash")
    assert r["backend"] == "opencode"
    assert planner.get_backend() == "opencode"
    info = planner.backend_info()
    assert info["model"] == "opencode-go/deepseek-v4.1-flash"
    planner.set_backend("local")
    assert planner.get_backend() == "local"


def test_plan_opencode_parses_event_stream(monkeypatch):
    cfg = json.loads(json.dumps(planner.DEFAULT_CONFIG))
    cfg["opencode"]["model"] = "opencode-go/deepseek-v4.1-flash"
    _s = "\n".join([
        json.dumps({"type": "step_start"}),
        json.dumps({"type": "text", "part": {"type": "text",
                    "text": '{"intent":"web_search","query":"قیمت دلار"}'}}),
    ])
    class R:
        returncode = 0
        stdout = _s
        stderr = ""
    monkeypatch.setattr(planner.shutil, "which", lambda name: "/usr/bin/opencode")
    monkeypatch.setattr(planner.subprocess, "run", lambda *a, **k: R())
    plan = planner._plan_opencode("قیمت دلار رو سرچ کن", cfg, timeout=5)
    assert plan == {"intent": "web_search", "query": "قیمت دلار"}


def test_brain_switch_voice_commands(tmp_path, monkeypatch):
    monkeypatch.setattr(planner, "CONFIG_PATH", tmp_path / "planner.json")
    r = handle_text("مغزت رو بذار روی qwen", execute=False)
    assert r["intent"] == "set_brain" and r["backend"] == "local" and r["dry_run"]
    r = handle_text("مغزت رو بذار روی خودت", execute=False)
    assert r["intent"] == "set_brain" and r["backend"] == "opencode"
    r = handle_text("مغزت رو بذار روی qwen", execute=True)
    assert r["backend"] == "local"
    assert planner.get_backend() == "local"
    r = handle_text("مغزت چیه", execute=False)
    assert r["intent"] == "brain_info" and "local" in r["info"]["backend"]


def test_app_close_plan_mapping():
    from voice_computer_use.voice.orchestrator import _plan_to_command
    assert planner._validate_plan({"intent": "app_close", "app": "vscode"}) == {
        "intent": "app_close", "app": "vscode"}
    assert planner._validate_plan({"intent": "app_close", "app": "hack"}) is None
    cmd = _plan_to_command({"intent": "app_close", "app": "vscode"})
    assert "وی اس کد" in cmd and "ببند" in cmd


def test_window_plan_validation_and_mapping():
    from voice_computer_use.voice.orchestrator import _plan_to_command
    v = planner._validate_plan({"intent": "window_control", "action": "maximize", "app": "vscode"})
    assert v == {"intent": "window_control", "action": "maximize", "app": "vscode"}
    assert planner._validate_plan({"intent": "window_control", "action": "explode", "app": None}) is None
    assert planner._validate_plan({"intent": "window_control", "action": "minimize", "app": "hack"}) is None
    v = planner._validate_plan({"intent": "window_snap", "side": "left", "app": None})
    assert v == {"intent": "window_snap", "side": "left", "app": None}
    assert planner._validate_plan({"intent": "window_snap", "side": "up", "app": None}) is None
    v = planner._validate_plan({"intent": "window_split", "left_app": "vscode", "right_app": "telegram"})
    assert v == {"intent": "window_split", "left_app": "vscode", "right_app": "telegram"}
    assert "بزرگ" in _plan_to_command({"intent": "window_control", "action": "maximize", "app": "vscode"})
    assert "سمت چپ" in _plan_to_command({"intent": "window_snap", "side": "left", "app": None})
    assert "دو نیم" in _plan_to_command({"intent": "window_split", "left_app": None, "right_app": None})
    c = _plan_to_command({"intent": "window_split", "left_app": "vscode", "right_app": "telegram"})
    assert "وی اس کد" in c and "تلگرام" in c and "سمت چپ" in c and "سمت راست" in c


def test_opencode_planner_uses_low_effort_for_execution(monkeypatch):
    cfg = json.loads(json.dumps(planner.DEFAULT_CONFIG))
    cfg["opencode"]["model"] = "opencode-go/deepseek-v4.1-flash"
    seen = {}

    class R:
        returncode = 0
        stdout = json.dumps({"type": "text", "part": {"type": "text",
                            "text": '{"intent":"app_launch","app":"telegram"}'}})
        stderr = ""

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return R()

    monkeypatch.setattr(planner.shutil, "which", lambda name: "/usr/bin/opencode")
    monkeypatch.setattr(planner.subprocess, "run", fake_run)
    plan = planner._plan_opencode("تلگرام رو باز کن", cfg, timeout=5)
    assert plan and plan["intent"] == "app_launch"
    mi = seen["cmd"].index("--model")
    assert seen["cmd"][mi + 1] == "opencode-go/deepseek-v4.1-flash#low"
    assert "--session" in seen["cmd"] and "--title" in seen["cmd"]
    assert seen["cmd"][seen["cmd"].index("--title") + 1] == "دستیار صوتی"
    # explicit per-task effort override is still honored
    seen.clear()
    planner._plan_opencode("تلگرام رو باز کن", cfg, timeout=5, effort="high")
    mi = seen["cmd"].index("--model")
    assert seen["cmd"][mi + 1] == "opencode-go/deepseek-v4.1-flash#high"


def test_execution_effort_defaults_to_low():
    from voice_computer_use.config import settings as S
    assert S.DEFAULT_SETTINGS["agent"]["effort"] == "low"
    assert S.DEFAULT_SETTINGS["game"]["effort"] == "low"

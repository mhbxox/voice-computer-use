import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from voice_computer_use import normalize as n
from voice_computer_use.voice.orchestrator import handle_text


def dry(t):
    return handle_text(t, execute=False)


def test_normalize_does_not_corrupt_common_persian():
    assert n.normalize("میخوام برید توی تلگرام.") == "میخوام برید توی تلگرام."
    assert "Brave" not in n.normalize("میخوام برید توی تلگرام.")
    # observed transliterations still map
    assert "effort" in n.normalize("افورت رو بذار روی high")
    assert "branch" in n.normalize("یه برنج جدید بساز توی گیت")


def test_app_launch_intents():
    r = dry("میخوام برید توی تلگرام.")
    assert r["intent"] == "app_launch" and r["desktop_id"] == "org.telegram.desktop.desktop"
    r = dry("ابسیدین رو باز کن")
    assert r["intent"] == "app_launch" and r["desktop_id"] == "md.obsidian.Obsidian.desktop"
    r = dry("وی اس کد رو باز کن")
    assert r["intent"] == "app_launch" and "VSCode" in r["desktop_id"]
    r = dry("اوپن کد رو باز کن")
    assert r["intent"] == "app_launch" and "opencode" in r["desktop_id"]


def test_web_search_query_extraction():
    r = dry("توی بریو در مورد پایتون سرچ کن")
    assert r["intent"] == "web_search" and r["query"] == "پایتون"
    assert "search.brave.com" in r["url"]
    r = dry("بریو رو باز کن و جمینی رو سرچ کن")
    assert r["intent"] == "web_search" and r["query"] == "Gemini"
    r = dry("توی گوگل هوش مصنوعی رو سرچ کن")
    assert r["intent"] == "web_search" and r["query"] == "هوش مصنوعی"
    r = dry("برای من آب و هوا رو سرچ کن")
    assert r["intent"] == "web_search" and r["query"] == "آب و هوا"


def test_obsidian_note_vs_launch(monkeypatch, tmp_path):
    monkeypatch.setenv("OBSIDIAN_VAULT", str(tmp_path / "Documents/programming"))
    r = dry("توی ابسیدین یه نوت بساز با تایتل تست")
    assert r["intent"] == "obsidian_create_note" and r["title"] == "تست"
    assert r["vault"].endswith("/Documents/programming")


def test_telegram_search_intent():
    r = dry("برو توی تلگرام توی پی وی علی دنبال کلمه فاکتور بگرد")
    assert r["intent"] == "telegram_search" and r["chat"] == "علی" and r["word"] == "فاکتور"


def test_file_and_opencode_intents():
    r = dry("یه فایل به اسم گزارش بساز")
    assert r["intent"] == "fs_write_file" and r["path"].endswith("گزارش.md")
    r = dry("توی اوپن کد این متن رو تایپ کن و ارسال کن")
    assert r["intent"] == "opencode_send_prompt"


def test_unknown_includes_heard_text():
    r = handle_text("سلام خوبی", execute=False)
    assert r["intent"] == "unknown" and "سلام خوبی" in r["reply"]


def test_plan_to_command_mapping():
    from voice_computer_use.voice.orchestrator import _plan_to_command
    assert _plan_to_command({"intent": "app_launch", "app": "telegram"}) == "تلگرام رو باز کن"
    assert "پایتون" in _plan_to_command({"intent": "web_search", "query": "پایتون"})
    assert "علی" in _plan_to_command({"intent": "telegram_search", "chat": "علی", "word": "فاکتور"})
    c = _plan_to_command({"intent": "obsidian_create_note", "title": "ایده‌ها", "folder": "کار"})
    assert "ایده‌ها" in c and "کار" in c
    c = _plan_to_command({"intent": "opencode_send_prompt", "prompt": "باگ رو درست کن",
                          "effort": "high", "model": "claude"})
    assert "باگ رو درست کن" in c and "high" in c and "کلود" in c


def test_app_close_intents():
    for text, fragment in [
        ("وی اس کد رو ببند", "vscode"),
        ("تلگرام رو ببند", "telegram"),
        ("ابسیدین رو ببند", "obsidian"),
        ("بریو رو ببند", "brave"),
        ("پنجره وی اس کد رو بسته کن", "vscode"),
    ]:
        r = dry(text)
        assert r["intent"] == "app_close" and r["dry_run"], (text, r)
        assert fragment in r["desktop_id"].lower(), (text, r)


def test_app_close_execute(monkeypatch):
    from voice_computer_use.execution import bridges
    calls = []

    def fake_close(did):
        calls.append(did)
        return {"ok": True, "closed": 2, "windows": []}

    monkeypatch.setattr(bridges, "close_app", fake_close)
    r = handle_text("وی اس کد رو ببند", execute=True)
    assert calls == ["com.microsoft.VSCode.desktop"]
    assert r["intent"] == "app_close" and r["ok"] and "Closed" in r["reply"]


def test_app_open_existing_window_focus(monkeypatch):
    from voice_computer_use.execution import bridges

    monkeypatch.setattr(bridges, "launch_app",
                        lambda did: {"ok": True, "activated": True, "launched": did})
    r = handle_text("تلگرام رو باز کن", execute=True)
    assert r["intent"] == "app_launch" and r["ok"] and "Brought" in r["reply"]


def test_app_open_no_window_falls_back_to_launch(monkeypatch):
    import subprocess
    from voice_computer_use.execution import bridges

    calls = []
    monkeypatch.setattr(bridges, "activate_app_window",
                        lambda did: {"ok": False, "error_code": "WINDOW_NOT_FOUND"})
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: calls.append(a))
    r = bridges.launch_app("org.telegram.desktop.desktop")
    assert r["ok"] and r.get("activated") is False and calls
    assert calls[0][0][:2] == ["gtk-launch", "org.telegram.desktop.desktop"]


def test_window_control_intents():
    r = dry("پنجره رو بزرگ کن")
    assert r["intent"] == "window_control" and r["action"] == "maximize"
    assert r["desktop_id"] is None and r["key"] is None
    r = dry("وی اس کد رو بزرگ کن")
    assert r["action"] == "maximize" and "VSCode" in r["desktop_id"]
    r = dry("کوچیکش کن")
    assert r["intent"] == "window_control" and r["action"] == "minimize"
    r = dry("تلگرام رو مینیمایز کن")
    assert r["action"] == "minimize" and "telegram" in r["desktop_id"]
    r = dry("تمام صفحه کن")
    assert r["action"] == "fullscreen"
    r = dry("وی اس کد رو ریستور کن")
    assert r["action"] == "restore" and "VSCode" in r["desktop_id"]


def test_window_control_execute(monkeypatch):
    from voice_computer_use.execution import bridges
    calls = []

    def fake_manage(did, action):
        calls.append((did, action))
        return {"ok": True, "action": action}

    monkeypatch.setattr(bridges, "manage_app", fake_manage)
    r = handle_text("وی اس کد رو بزرگ کن", execute=True, allow_planner=False)
    assert calls == [("com.microsoft.VSCode.desktop", "maximize")]
    assert r["intent"] == "window_control" and r["ok"] and "Maximized" in r["reply"]


def test_window_snap_intents():
    r = dry("وی اس کد رو بذار سمت چپ")
    assert r["intent"] == "window_snap" and r["side"] == "left"
    assert "VSCode" in r["desktop_id"]
    r = dry("بریو رو ببر سمت راست")
    assert r["intent"] == "window_snap" and r["side"] == "right"
    assert "brave" in r["desktop_id"].lower()


def test_window_split_intents_and_nearest_side():
    r = dry("وی اس کد رو بذار سمت چپ و تلگرام رو بذار سمت راست")
    assert r["intent"] == "window_split"
    assert "VSCode" in r["left"] and "telegram" in r["right"]
    # reversed wording maps each app to its own side
    r = dry("بریو رو بذار راست و وی اس کد رو بذار چپ")
    assert r["intent"] == "window_split"
    assert "VSCode" in r["left"] and "brave" in r["right"].lower()
    # default order when only "دو نیم" given
    r = dry("وی اس کد و بریو رو دو نیم کن")
    assert r["intent"] == "window_split"
    assert "VSCode" in r["left"] and "brave" in r["right"].lower()
    # generic split without app names
    r = dry("صفحه رو دو نیم کن")
    assert r["intent"] == "window_split" and r["left"] is None and r["right"] is None


def test_window_split_execute_named(monkeypatch):
    from voice_computer_use.execution import bridges
    calls = []

    def fake_snap(did, side):
        calls.append((did, side))
        return {"ok": True, "side": side, "app_id": did,
                "geometry": [8, 8, 756, 848] if side == "left" else [772, 8, 756, 848]}

    monkeypatch.setattr(bridges, "snap_app", fake_snap)
    r = handle_text("وی اس کد رو بذار سمت چپ و تلگرام رو بذار سمت راست",
                    execute=True, allow_planner=False)
    assert calls == [("com.microsoft.VSCode.desktop", "left"),
                     ("org.telegram.desktop.desktop", "right")]
    assert r["intent"] == "window_split" and r["ok"]
    assert "left" in r["reply"] and "right" in r["reply"]


def test_window_split_fallback_active_and_other(monkeypatch):
    from voice_computer_use.execution import bridges

    monkeypatch.setattr(bridges, "active_window", lambda: {
        "app_id": "ai.opencode.desktop", "identifier": "id-active",
        "title": "OpenCode", "states": ["activated"]})
    monkeypatch.setattr(bridges, "list_windows", lambda: [
        {"app_id": "brave-browser", "identifier": "id-brave",
         "title": "Brave - search", "states": []},
        {"app_id": "ai.opencode.desktop", "identifier": "id-active",
         "title": "OpenCode", "states": ["activated"]},
        {"app_id": "md.obsidian.Obsidian", "identifier": "id-min",
         "title": "Obsidian", "states": ["minimized"]},
    ])
    calls = []

    def fake_snap_window(queries, side):
        calls.append((queries, side))
        return {"ok": True, "side": side,
                "app_id": "ai.opencode.desktop" if side == "left" else "brave-browser",
                "title": "OpenCode" if side == "left" else "Brave - search"}

    monkeypatch.setattr(bridges, "snap_window", fake_snap_window)
    r = handle_text("صفحه رو دو نیم کن", execute=True, allow_planner=False)
    assert calls == [(["id-active"], "left"), (["id-brave"], "right")]
    assert r["intent"] == "window_split" and r["ok"]
    assert "left" in r["reply"] and "right" in r["reply"]


def test_legacy_preview_config_is_ignored_and_commands_run_directly(monkeypatch):
    from voice_computer_use.config import settings as S
    from voice_computer_use.execution import bridges
    S.update_settings({"preview": {"enabled": True, "timeout_s": 120}})
    calls = []
    monkeypatch.setattr(bridges, "launch_app",
                        lambda did: (calls.append(did) or {"ok": True, "activated": True}))
    r = handle_text("تلگرام رو باز کن", execute=True, allow_planner=False)
    assert calls == ["org.telegram.desktop.desktop"]
    assert r["intent"] == "app_launch" and r["ok"] and not r.get("pending")
    assert "preview" not in S.DEFAULT_SETTINGS
    assert "preview.enabled" not in S.DEFAULT_SETTINGS

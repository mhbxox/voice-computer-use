from voice_computer_use.config import settings as S
from voice_computer_use.execution import screen_capture
from voice_computer_use.voice import orchestrator as o
from voice_computer_use.voice import vision


def test_vision_prompt_has_persian_and_game_terms():
    p = vision._guide_prompt("این تولتیپ چیه؟", None, (1920, 1080))
    assert "Persian" in p and "tooltip" in p.lower() and "1920x1080" in p
    cp = vision._control_prompt("برو توی منو", None, (1920, 1080))
    assert '"action":"click"' in cp and "ONLY ONE JSON" in cp


def test_parse_action_json_and_prose():
    act = vision.parse_action('```json\n{"action":"click","x":100,"y":200,"button":"left"}\n```')
    assert act and act["action"] == "click" and act["x"] == 100
    act2 = vision.parse_action('Sure: {"action":"done","reply":"تمام شد"}')
    assert act2 and act2["action"] == "done" and act2["reply"] == "تمام شد"
    assert vision.parse_action("I think you should open the inventory.") is None


def test_screenshot_to_logical_mapping(monkeypatch):
    monkeypatch.setattr("voice_computer_use.execution.voice_input._logical_screen_size",
                        lambda: (1536, 864))
    assert screen_capture.screenshot_to_logical(960, 540, 1920, 1080) == (768.0, 432.0)
    assert screen_capture.screenshot_to_logical(1919, 1079, 1920, 1080)[0] <= 1535


def test_screen_help_dry_run_and_guide_execute(monkeypatch):
    r = o.handle_text("این تولتیپ رو توضیح بده", execute=False, allow_planner=False)
    assert r["intent"] == "screen_help" and r.get("dry_run") and r.get("read_only")
    monkeypatch.setattr(screen_capture, "capture_screenshot", lambda dest=None, timeout=30.0: {
        "ok": True, "path": "/tmp/opencode/fake-screen.png", "width": 1920, "height": 1080})
    seen = {}

    def fake_analyze(question, image_path, *, mode="guide", history=None, model=None,
                     effort=None, image_size=(0, 0), context="", timeout=120.0, **kw):
        seen.update(question=question, mode=mode, image=image_path, size=image_size)
        return {"ok": True, "text": "این یک تولتیپ حمله است.", "model": "DeepSeek V4.1 Flash (low)"}

    monkeypatch.setattr(vision, "analyze_screen", fake_analyze)
    r = o.handle_text("این تولتیپ رو توضیح بده", execute=True, allow_planner=False)
    assert r["intent"] == "screen_help" and r["ok"]
    assert "تولتیپ" in r["reply"] and seen["mode"] == "guide" and seen["image"].endswith("fake-screen.png")


def test_game_control_loop_executes_actions(monkeypatch):
    S.set_path("game.control_confirm", False)
    monkeypatch.setattr("voice_computer_use.execution.voice_input._logical_screen_size",
                        lambda: (1536, 864))
    monkeypatch.setattr(screen_capture, "capture_screenshot", lambda dest=None, timeout=30.0: {
        "ok": True, "path": str(dest or "/tmp/opencode/fake-screen.png"),
        "width": 1920, "height": 1080})
    responses = iter([
        '{"action":"click","x":960,"y":540,"button":"left","clicks":1,"why":"open skills"}',
        '{"action":"key","key":"escape","why":"close"}',
        '{"action":"done","reply":"منوی مهارت‌ها باز شد."}',
    ])
    calls = {"shots": 0, "modes": []}

    def fake_analyze(question, image_path, *, mode="guide", **kw):
        calls["shots"] += 1
        calls["modes"].append(mode)
        return {"ok": True, "text": next(responses), "model": "DeepSeek V4.1 Flash (low)"}

    monkeypatch.setattr(vision, "analyze_screen", fake_analyze)
    monkeypatch.setattr("voice_computer_use.execution.voice_input.click",
                        lambda *a, **k: (calls.setdefault("click", a), {"ok": True})[1])
    monkeypatch.setattr("voice_computer_use.execution.voice_input.press_keys",
                        lambda key: (calls.setdefault("key", key), {"ok": True})[1])
    r = o.handle_text("خودت برو توی منوی Skills و بازش کن", execute=True, allow_planner=False)
    assert r["intent"] == "game_control" and r["ok"]
    assert r["reply"] == "منوی مهارت‌ها باز شد."
    assert calls["shots"] == 3 and all(m == "control" for m in calls["modes"])
    # 1920x1080 screenshot pixel (960,540) -> logical (768,432)
    assert calls["click"][0] == "left" and calls["click"][2] == 768.0 and calls["click"][3] == 432.0
    assert calls["key"] == "escape"
    assert len(r["actions"]) == 2


def test_game_control_respects_toggle(monkeypatch):
    S.set_path("game.assist_control_enabled", False)
    called = []
    monkeypatch.setattr(screen_capture, "capture_screenshot", lambda *a, **k: called.append("shot"))
    r = o.handle_text("خودت برو توی منوی Skills و بازش کن", execute=True, allow_planner=False)
    assert r["error_code"] == "GAME_CONTROL_DISABLED" and called == []


def test_panel_move_command_via_socket(monkeypatch):
    sent = []

    def fake_panel(payload, timeout=1.2):
        sent.append(payload)
        return {"ok": True}

    monkeypatch.setattr(o, "_panel_control", fake_panel)
    r = o.handle_text("پنل رو ببر بالا راست", execute=True, allow_planner=False)
    assert r["intent"] == "move_panel" and r["ok"] and sent[-1]["where"] == "top-right"


def test_screen_help_toggle_off(monkeypatch):
    S.set_path("game.screen_help_enabled", False)
    called = []
    monkeypatch.setattr(screen_capture, "capture_screenshot", lambda *a, **k: called.append("shot"))
    r = o.handle_text("این تولتیپ رو توضیح بده", execute=True, allow_planner=False)
    assert r["error_code"] == "SCREEN_HELP_DISABLED" and called == []


def test_game_control_cancel_after_first_action(monkeypatch):
    S.set_path("game.control_confirm", False)
    monkeypatch.setattr(screen_capture, "capture_screenshot", lambda dest=None, timeout=30.0: {
        "ok": True, "path": str(dest or "/tmp/opencode/fake-screen.png"),
        "width": 1920, "height": 1080})
    calls = []
    monkeypatch.setattr("voice_computer_use.execution.voice_input.click",
                        lambda *a, **k: (calls.append(("click", a)),
                                         o.cancel_current(), {"ok": True})[2])
    monkeypatch.setattr("voice_computer_use.execution.voice_input.press_keys",
                        lambda key: (calls.append(("key", key)), {"ok": True})[1])

    def fake_analyze(question, image_path, *, mode="guide", **kw):
        if mode == "control":
            return {"ok": True, "text": '{"action":"click","x":10,"y":10,"button":"left"}',
                    "model": "DeepSeek V4.1 Flash (low)"}
        return {"ok": True, "text": "should not be called"}

    monkeypatch.setattr(vision, "analyze_screen", fake_analyze)
    # action delay 0.6s should be interrupted by cancel event immediately
    r = o.handle_text("خودت برو توی منوی Skills و بازش کن", execute=True, allow_planner=False)
    assert r["ok"] is False and r.get("cancelled") is True
    assert r["error_code"] == "GAME_ASSIST_CANCELLED" and r["reply"] == "Stopped."
    assert len(r["actions"]) == 1 and len(calls) == 1


def test_tts_voice_and_game_toggle_commands():
    from voice_computer_use.config import settings as SS
    r = o.handle_text("صدای فارسی رو انتخاب کن", execute=False, allow_planner=False)
    assert r["intent"] == "setting_update" and r["dry_run"] and r["value"] == "fa"
    r = o.handle_text("صدای فارسی رو انتخاب کن", execute=True, allow_planner=False)
    assert SS.get_path("tts.voice") == "fa"
    r = o.handle_text("کنترل بازی رو خاموش کن", execute=True, allow_planner=False)
    assert r["intent"] == "setting_update" and SS.get_path("game.assist_control_enabled") is False
    r = o.handle_text("screen help on", execute=False, allow_planner=False)
    assert r["intent"] == "setting_update" and r["value"] is True


def test_stt_game_vocabulary_and_auto_language(monkeypatch):
    from voice_computer_use.voice import stt
    for term in ("tooltip", "inventory", "quest log", "crafting", "skill", "Divinity Original Sin 2"):
        assert term.lower() in stt.INITIAL_PROMPT.lower()
    captured = {}

    def fake_do(m, path, language):
        captured["language"] = language
        return "open the inventory", "en"

    monkeypatch.setattr(stt, "_load", lambda device="cuda": object())
    monkeypatch.setattr(stt, "_do_transcribe", fake_do)
    r = stt.transcribe_wav("/tmp/opencode/fake.wav", language="auto")
    assert r["ok"] and captured["language"] is None
    r2 = stt.transcribe_wav("/tmp/opencode/fake.wav", language="fa")
    assert captured["language"] == "fa" and r2["ok"]


def test_game_control_requires_confirmation_by_default(monkeypatch):
    called = []
    monkeypatch.setattr(screen_capture, "capture_screenshot",
                        lambda *a, **k: (called.append("shot") or {
                            "ok": True, "path": "/tmp/opencode/fake-screen.png",
                            "width": 1920, "height": 1080}))
    monkeypatch.setattr(vision, "analyze_screen",
                        lambda *a, **k: {"ok": True, "text": '{"action":"done","reply":"باز شد"}'})
    r = o.handle_text("خودت برو توی منوی Skills و بازش کن", execute=True, allow_planner=False)
    assert r.get("pending") is True and r["intent"] == "preview" and called == []
    assert "screenshot" in r["reply"].lower()
    r2 = o.handle_text("بله", execute=True, allow_planner=False)
    assert called == ["shot"] and r2.get("preview_approved") is True and r2["reply"] == "باز شد"
    # after disabling confirmation, control runs directly
    S.set_path("game.control_confirm", False)
    r3 = o.handle_text("خودت برو توی منوی Skills و بازش کن", execute=True, allow_planner=False)
    assert r3["intent"] == "game_control" and r3["ok"] and len(called) == 2


def test_game_control_rejects_unsafe_key(monkeypatch):
    S.set_path("game.control_confirm", False)
    monkeypatch.setattr(screen_capture, "capture_screenshot", lambda dest=None, timeout=30.0: {
        "ok": True, "path": "/tmp/opencode/fake-screen.png", "width": 1920, "height": 1080})
    monkeypatch.setattr(vision, "analyze_screen",
                        lambda *a, **k: {"ok": True, "text": '{"action":"key","key":"alt+f4"}'})
    called = []
    monkeypatch.setattr("voice_computer_use.execution.voice_input.press_keys",
                        lambda k: (called.append(k), {"ok": True})[1])
    r = o.handle_text("خودت برو توی منوی Skills و بازش کن", execute=True, allow_planner=False)
    assert called == [] and "unsafe" in r["reply"].lower()


def test_preview_mode_gates_game_control(monkeypatch):
    S.update_settings({"preview": {"enabled": True, "timeout_s": 120}})
    called = []
    monkeypatch.setattr(screen_capture, "capture_screenshot",
                        lambda *a, **k: (called.append("shot") or {
                            "ok": True, "path": "/tmp/opencode/fake-screen.png",
                            "width": 1920, "height": 1080}))
    monkeypatch.setattr(vision, "analyze_screen",
                        lambda *a, **k: {"ok": True, "text": '{"action":"done","reply":"تمام شد"}'})
    r = o.handle_text("خودت برو توی منوی Skills و بازش کن", execute=True, allow_planner=False)
    assert r.get("pending") is True and r["intent"] == "preview"
    assert "screenshot" in r["reply"].lower() and called == []
    r2 = o.handle_text("yes", execute=True, allow_planner=False)
    assert called == ["shot"]
    assert r2.get("preview_approved") is True and r2["reply"] == "تمام شد"

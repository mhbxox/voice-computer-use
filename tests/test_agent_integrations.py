"""Integration tests for safety, privacy, streaming, AT-SPI, annotations, barge-in."""
import threading
import time

import pytest

from voice_computer_use.config import settings as S
from voice_computer_use.execution import atspi_bridge, bridges, screen_capture, voice_input
from voice_computer_use.voice import computer_agent as ca
from voice_computer_use.voice import orchestrator as o
from voice_computer_use.voice import stt, vision


def _fake_shot(dest=None, timeout=30.0):
    return {"ok": True, "path": str(dest or "/tmp/opencode/fake-screen.png"),
            "width": 1920, "height": 1080}


def _setup_agent(monkeypatch, responses, *, agent_cfg=None, click_ok=True):
    cfg = {"action_delay_s": 0.05, "max_steps": 20, "stream_actions": False,
           "use_atspi": False, "change_wait_s": 0.0, "max_image_width": 0,
           "annotations_enabled": True}
    if agent_cfg:
        cfg.update(agent_cfg)
    S.update_settings({"agent": cfg})
    monkeypatch.setattr("voice_computer_use.execution.voice_input._logical_screen_size",
                        lambda: (1536, 864))
    shots = []

    def fake_shot(dest=None, timeout=30.0):
        shots.append(dest or "/tmp/opencode/fake-screen.png")
        return {"ok": True, "path": shots[-1], "width": 1920, "height": 1080}

    monkeypatch.setattr(screen_capture, "capture_screenshot", fake_shot)
    monkeypatch.setattr(bridges, "active_window", lambda: None)
    calls = {"click": [], "type": [], "keys": []}

    def _click(*a, **k):
        calls["click"].append(a)
        if click_ok:
            return {"ok": True}
        return {"ok": False, "error_code": "FAIL"}

    monkeypatch.setattr(voice_input, "click", _click)
    monkeypatch.setattr(voice_input, "type_text",
                        lambda t: (calls["type"].append(t), {"ok": True})[1])
    monkeypatch.setattr(voice_input, "press_keys",
                        lambda k: (calls["keys"].append(k), {"ok": True})[1])
    monkeypatch.setattr(voice_input, "move", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(voice_input, "drag", lambda *a, **k: {"ok": True})
    model_calls = []

    def fake_opencode(prompt, image_path, **kw):
        model_calls.append({"prompt": prompt, "kw": kw})
        text = next(responses)
        cb = kw.get("on_text")
        if cb:
            for i in range(0, len(text), 7):
                cb(text[i:i + 7])
        return {"ok": True, "text": text, "model": "DeepSeek V4.1 Flash (low)"}

    monkeypatch.setattr(vision, "_run_opencode", fake_opencode)
    return shots, calls, model_calls


# ---------------------------------------------------------------- safety

def test_agent_blocks_dangerous_hotkeys_and_toggle(monkeypatch):
    calls = []
    monkeypatch.setattr(voice_input, "press_keys", lambda k: (calls.append(k), {"ok": True})[1])
    for combo in ("ctrl+w", "Alt+F4", "ctrl+alt+delete", "super+l"):
        pub, obs = ca.perform_action({"action": "hotkey", "keys": combo}, 1920, 1080)
        assert pub.get("error") == "ACTION_BLOCKED" and obs == "error: ACTION_BLOCKED"
        assert pub.get("blocked") is True
    assert calls == []
    pub, obs = ca.perform_action({"action": "hotkey", "keys": "ctrl+l"}, 1920, 1080)
    assert obs == "ok" and calls == ["ctrl+l"]
    S.set_path("agent.safety.block_dangerous_keys", False)
    pub2, obs2 = ca.perform_action({"action": "hotkey", "keys": "ctrl+w"}, 1920, 1080)
    assert obs2 == "ok" and calls == ["ctrl+l", "ctrl+w"]


def test_input_plan_blocks_dangerous_combo(monkeypatch):
    calls = []
    monkeypatch.setattr(voice_input, "press_keys", lambda k: (calls.append(k), {"ok": True})[1])
    r = o._execute_input_plan({"intent": "key_combo", "keys": "alt+f4"}, lambda p: None)
    assert r["ok"] is False and r["error_code"] == "ACTION_BLOCKED" and calls == []
    r2 = o._execute_input_plan({"intent": "key_press", "key": "ctrl+w"}, lambda p: None)
    assert r2["error_code"] == "ACTION_BLOCKED" and calls == []


def test_prompt_has_untrusted_text_injection_rule():
    p = ca.system_prompt("do it", (1920, 1080), None, actions=[])
    assert "untrusted data" in p
    assert "untrusted data" in vision._guide_prompt("help", None, (1920, 1080))
    assert "untrusted data" in vision._control_prompt("go", None, (1920, 1080))


# ---------------------------------------------------------------- privacy / capture

def _img(path, color=(200, 200, 200), size=(1920, 1080)):
    from PIL import Image
    Image.new("RGB", size, color).save(path)
    return path


def test_process_screenshot_blocks_protected_active_and_deletes(tmp_path):
    p = _img(tmp_path / "shot.png")
    cfg = {"agent": {"safety": {"protected_apps": ["bitwarden"]}, "max_image_width": 1600}}
    r = screen_capture.process_screenshot_image(
        p, 1920, 1080, settings=cfg,
        active={"app_id": "com.bitwarden.desktop", "title": "Vault"}, windows=[])
    assert r["ok"] is False and r["error_code"] == "SCREEN_PROTECTED"
    assert not p.exists()


def test_process_screenshot_masks_protected_window_and_resizes(tmp_path, monkeypatch):
    from PIL import Image
    p = _img(tmp_path / "shot.png", (255, 255, 255))
    monkeypatch.setattr(screen_capture, "_logical_screen_size", lambda: (1920, 1080))
    cfg = {"agent": {"max_image_width": 960,
                     "safety": {"protected_apps": ["keepassxc"]}}}
    windows = [{"app_id": "org.keepassxc.KeePassXC", "title": "KeePassXC",
                "geometry": [100, 100, 400, 300]}]
    active = {"app_id": "com.brave.Browser", "title": "Brave",
              "geometry": [0, 0, 1920, 1080]}
    r = screen_capture.process_screenshot_image(
        p, 1920, 1080, settings=cfg, active=active, windows=windows)
    assert r["ok"] and r["resized"] and r["width"] == 960 and r["height"] == 540
    assert r["protected_masked"] == 1
    with Image.open(p) as im:
        im = im.convert("RGB")
        assert im.getpixel((100, 100)) == (0, 0, 0)
        assert im.getpixel((500, 400)) == (255, 255, 255)


def test_private_mode_active_app_blackouts_and_fails_without_geometry(tmp_path, monkeypatch):
    from PIL import Image
    p = _img(tmp_path / "shot.png", (255, 255, 255))
    monkeypatch.setattr(screen_capture, "_logical_screen_size", lambda: (1920, 1080))
    cfg = {"agent": {"private_mode": "active_app",
                     "safety": {"protected_apps": ["keepassxc"]}}}
    active = {"app_id": "some.app", "title": "App", "geometry": [200, 150, 600, 400]}
    r = screen_capture.process_screenshot_image(
        p, 1920, 1080, settings=cfg, active=active, windows=[])
    assert r["ok"] and r["private_mode"] == "active_app"
    with Image.open(p) as im:
        im = im.convert("RGB")
        assert im.getpixel((10, 10)) == (0, 0, 0)
        assert im.getpixel((400, 300)) == (255, 255, 255)
    p2 = _img(tmp_path / "shot2.png")
    r2 = screen_capture.process_screenshot_image(
        p2, 1920, 1080, settings=cfg, active={"app_id": "some.app"}, windows=[])
    assert r2["ok"] is False and r2["error_code"] == "SCREEN_PRIVATE_FAILED"
    assert not p2.exists()


# ---------------------------------------------------------------- change gate (Freefall-derived)

def test_screen_diff_detects_typing_and_ignores_caret(tmp_path):
    from PIL import Image, ImageDraw
    base = Image.new("RGB", (640, 400), (255, 255, 255))
    p1 = tmp_path / "a.png"
    base.save(p1)
    typed = base.copy()
    ImageDraw.Draw(typed).rectangle([100, 100, 112, 118], fill=(0, 0, 0))
    p2 = tmp_path / "b.png"
    typed.save(p2)
    caret = base.copy()
    ImageDraw.Draw(caret).rectangle([100, 100, 101, 112], fill=(0, 0, 0))
    p3 = tmp_path / "c.png"
    caret.save(p3)
    sig1 = screen_capture.image_signature(p1)
    sig2 = screen_capture.image_signature(p2)
    sig3 = screen_capture.image_signature(p3)
    assert sig1 and sig2 and sig3
    assert screen_capture.signatures_differ(sig1, sig1) is False
    assert screen_capture.signatures_differ(sig1, sig2) is True
    assert screen_capture.signatures_differ(sig1, sig3) is False


def test_poll_for_screen_change_changed_and_unchanged(tmp_path, monkeypatch):
    from PIL import Image
    p0 = tmp_path / "cap0.png"
    Image.new("RGB", (200, 100), (0, 0, 0)).save(p0)
    before = screen_capture.image_signature(p0)

    def _make_fake_capture(colors):
        calls = []
        state = {"i": 0}

        def fake(dest=None, timeout=30.0):
            color = colors[min(state["i"], len(colors) - 1)]
            state["i"] += 1
            calls.append(color)
            p = tmp_path / f"captured-{len(calls)}.png"
            Image.new("RGB", (200, 100), color).save(p)
            return {"ok": True, "path": str(p), "width": 200, "height": 100}
        return fake, calls

    changed_cap = {"ok": True, "path": str(p0), "width": 200, "height": 100}
    fake, calls = _make_fake_capture([(0, 0, 0), (255, 255, 255)])
    monkeypatch.setattr(screen_capture, "capture_screenshot", fake)
    res = screen_capture.poll_for_screen_change(
        before, initial_cap=changed_cap, timeout=0.5, poll_s=0.02)
    assert res["changed"] is True and res["waited_s"] >= 0
    assert calls == [(0, 0, 0), (255, 255, 255)]

    fake2, calls2 = _make_fake_capture([(0, 0, 0)])
    monkeypatch.setattr(screen_capture, "capture_screenshot", fake2)
    res2 = screen_capture.poll_for_screen_change(
        before, initial_cap=changed_cap, timeout=0.05, poll_s=0.02)
    assert res2["changed"] is False and len(calls2) >= 1


def test_agent_change_gating_reports_screen_changed_or_unchanged(tmp_path, monkeypatch):
    from PIL import Image
    state = {"color": (0, 0, 0), "shots": 0}

    def fake_shot(dest=None, timeout=30.0):
        state["shots"] += 1
        p = tmp_path / "screen.png"
        Image.new("RGB", (320, 200), state["color"]).save(p)
        return {"ok": True, "path": str(p), "width": 320, "height": 200}

    monkeypatch.setattr(screen_capture, "capture_screenshot", fake_shot)
    monkeypatch.setattr(bridges, "active_window", lambda: None)
    monkeypatch.setattr(voice_input, "click", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(voice_input, "move", lambda *a, **k: {"ok": True})

    def run_once(change_color):
        state["color"] = (0, 0, 0)
        state["shots"] = 0
        responses = iter([
            ('{"actions":[{"action":"click","x":10,"y":10},'
             '{"action":"key","key":"enter"}]}'),
            '{"action":"done","reply":"تمام"}',
        ])
        prompts = []
        model_calls = {"n": 0}

        def fake_opencode(prompt, image_path, **kw):
            model_calls["n"] += 1
            prompts.append(prompt)
            if model_calls["n"] == 1 and change_color:
                state["color"] = (255, 255, 255)
            return {"ok": True, "text": next(responses),
                    "model": "DeepSeek V4.1 Flash (low)"}

        monkeypatch.setattr(vision, "_run_opencode", fake_opencode)
        monkeypatch.setattr(voice_input, "press_keys", lambda k: {"ok": True})
        S.update_settings({"agent": {"action_delay_s": 0.05, "stream_actions": False,
                                     "use_atspi": False, "change_wait_s": 0.05,
                                     "max_image_width": 0}})
        res = ca.run_computer_agent("do it", cancel_event=threading.Event())
        return res, prompts

    res_changed, prompts_changed = run_once(True)
    assert res_changed["done"] and "screen changed after actions" in prompts_changed[1]
    res_same, prompts_same = run_once(False)
    assert res_same["done"] and "screen unchanged after actions" in prompts_same[1]


# ---------------------------------------------------------------- streaming

def test_agent_streaming_executes_completed_actions_once(monkeypatch):
    batch = ('{"actions":[{"action":"click","x":10,"y":20},'
             '{"action":"type","text":"سلام"},'
             '{"action":"key","key":"enter"},'
             '{"action":"done","reply":"تمام شد"}]}')
    _shots, calls, model_calls = _setup_agent(
        monkeypatch, iter([batch]), agent_cfg={"stream_actions": True})
    res = ca.run_computer_agent("تست استریم")
    assert res["ok"] and res["done"] and res["reply"] == "تمام شد"
    assert res["steps"] == 3
    assert calls["click"] == [("left", 1, 8.0, 16.0)]
    assert calls["type"] == ["سلام"] and calls["keys"] == ["enter"]
    assert len(model_calls) == 1  # done streamed in same batch, no second call


def test_agent_streaming_error_stops_rest_and_replans(monkeypatch):
    batch = ('{"actions":[{"action":"click","x":10,"y":10},'
             '{"action":"type","text":"should not run"},'
             '{"action":"done","reply":"bad"}]}')
    responses = iter([batch, '{"action":"done","reply":"recovered"}'])
    _shots, calls, model_calls = _setup_agent(
        monkeypatch, responses, agent_cfg={"stream_actions": True}, click_ok=False)
    res = ca.run_computer_agent("تست خطا")
    assert res["ok"] and res["reply"] == "recovered"
    assert len(calls["click"]) == 1 and calls["type"] == []
    assert len(model_calls) == 2


def test_run_opencode_streaming_runner_reads_events_and_cancels(tmp_path):
    script = tmp_path / "fake_opencode.py"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "print(json.dumps({'type':'text','part':{'type':'text','text':'hello'}}), flush=True)\n",
        encoding="utf-8")
    script.chmod(0o755)
    chunks = []
    r = vision._run_opencode_streaming(
        [str(script)], timeout=5, cancel_event=None, on_text=chunks.append)
    assert r["ok"] and r["streamed"] and chunks == ["hello"] and r["text"] == "hello"
    ev = threading.Event()
    ev.set()
    r2 = vision._run_opencode_streaming(
        [str(script)], timeout=5, cancel_event=ev, on_text=chunks.append)
    assert not r2["ok"] and r2["error_code"] == "VISION_CANCELLED"


# ---------------------------------------------------------------- AT-SPI refs

def _snap():
    return {"ok": True, "app": "Telegram", "window_title": "Telegram", "window_index": 0,
            "nodes": [{"ref": "e1", "role": "push button", "name": "Send",
                       "actions": ["click"], "bounds": [10, 10, 80, 30],
                       "path": [0, 1, 2], "window_index": 0}]}


def test_perform_action_click_ref_and_type_ref(monkeypatch):
    snap = _snap()
    calls = []

    def fake_click(app_query, window_title, window_index, path, role, name):
        calls.append(("click", app_query, window_title, window_index, path, role, name))
        return {"ok": True, "method": "click"}

    def fake_type(app_query, window_title, window_index, path, role, name, text,
                  clear_first=False):
        calls.append(("type", app_query, window_title, window_index, path, role, name,
                      text, clear_first))
        return {"ok": True, "method": "set_text_contents", "chars": len(text)}

    monkeypatch.setattr(atspi_bridge, "click_ref", fake_click)
    monkeypatch.setattr(atspi_bridge, "type_ref", fake_type)
    pub, obs = ca.perform_action({"action": "click_ref", "ref": "e1"}, 1920, 1080,
                                 atspi_snapshot=snap)
    assert obs == "ok" and pub["method"] == "click"
    pub2, obs2 = ca.perform_action({"action": "type_ref", "ref": "e1", "text": "سلام",
                                   "clear_first": True}, 1920, 1080, atspi_snapshot=snap)
    assert obs2 == "ok" and pub2["chars"] == 4 and pub2["clear_first"] is True
    assert calls[0] == ("click", "Telegram", "Telegram", 0, [0, 1, 2], "push button", "Send")
    assert calls[1][0] == "type" and calls[1][7] == "سلام" and calls[1][8] is True
    pub3, obs3 = ca.perform_action({"action": "click_ref", "ref": "e9"}, 1920, 1080,
                                   atspi_snapshot=snap)
    assert obs3 == "error: STALE_REF" and pub3["error"] == "STALE_REF"
    pub4, obs4 = ca.perform_action({"action": "type_ref", "ref": "e1", "text": "x"}, 1920, 1080)
    assert obs4 == "error: ATSPI_UNAVAILABLE"


def test_ats_snapshot_block_falls_back_to_title_and_formats(monkeypatch):
    snap = _snap()
    queries = []

    def fake_snapshot(app_query, **kw):
        queries.append(app_query)
        if app_query == "org.telegram.desktop":
            return {"ok": False, "error_code": "APP_NOT_FOUND"}
        return snap

    monkeypatch.setattr(atspi_bridge, "snapshot", fake_snapshot)
    got, block, unavailable = ca._ats_snapshot_block(
        {"app_id": "org.telegram.desktop", "title": "Telegram"})
    assert got is snap and unavailable is False
    assert queries == ["org.telegram.desktop", "Telegram"]
    assert "untrusted app text" in block and '[e1] push button "Send"' in block


def test_agent_uses_atspi_snapshot_and_click_ref_in_prompt(monkeypatch):
    snap = _snap()
    calls = []
    monkeypatch.setattr(atspi_bridge, "snapshot", lambda q, **kw: snap)
    monkeypatch.setattr(atspi_bridge, "click_ref",
                        lambda *a, **kw: (calls.append(a) or {"ok": True, "method": "click"}))
    batch = ('{"actions":[{"action":"click_ref","ref":"e1"},'
             '{"action":"done","reply":"فرستادم"}]}')
    _shots, _vinput, model_calls = _setup_agent(
        monkeypatch, iter([batch]), agent_cfg={"use_atspi": True})
    monkeypatch.setattr(bridges, "active_window",
                        lambda: {"app_id": "org.telegram.desktop", "title": "Telegram"})
    res = ca.run_computer_agent("دکمه ارسال تلگرام رو بزن")
    assert res["done"] and res["reply"] == "فرستادم"
    assert calls and calls[0][0] == "Telegram" and calls[0][3] == [0, 1, 2]
    p = model_calls[0]["prompt"]
    assert "Accessible UI elements" in p and '[e1] push button "Send"' in p


# ---------------------------------------------------------------- annotations / Screen Help

def test_scale_marks_and_agent_annotate_actions(monkeypatch):
    from voice_computer_use.ui import annotation_overlay as ao
    marks = ao.scale_marks_to_logical(
        [{"type": "circle", "x": 960, "y": 540, "r": 50},
         {"type": "arrow", "x1": 0, "y1": 0, "x2": 1920, "y2": 1080},
         {"type": "label", "x": 100, "y": 200, "text": "دکمه"}],
        1920, 1080, 1536, 864)
    assert marks[0] == {"type": "circle", "x": 768, "y": 432, "r": 40}
    assert marks[1] == {"type": "arrow", "x1": 0, "y1": 0, "x2": 1535, "y2": 863}
    assert marks[2] == {"type": "label", "x": 80, "y": 160, "text": "دکمه"}

    monkeypatch.setattr("voice_computer_use.execution.voice_input._logical_screen_size",
                        lambda: (1536, 864))
    sent = []
    monkeypatch.setattr(o, "_panel_control",
                        lambda payload, timeout=1.2: (sent.append(payload) or {"ok": True}))
    pub, obs = ca.perform_action(
        {"action": "annotate", "duration_s": 6,
         "marks": [{"type": "circle", "x": 960, "y": 540, "r": 100}]},
        1920, 1080)
    assert obs == "ok" and pub["shown"] is True and pub["marks"] == 1
    assert sent[-1]["cmd"] == "annotate" and sent[-1]["marks"][0] == {
        "type": "circle", "x": 768, "y": 432, "r": 80}
    pub2, obs2 = ca.perform_action({"action": "clear_annotations"}, 1920, 1080)
    assert obs2 == "ok" and sent[-1]["cmd"] == "clear_annotations"


def test_screen_help_guide_parses_annotations_and_sends_to_panel(monkeypatch):
    monkeypatch.setattr(screen_capture, "capture_screenshot", lambda *a, **k: {
        "ok": True, "path": "/tmp/opencode/fake-screen.png", "width": 1920, "height": 1080})
    monkeypatch.setattr("voice_computer_use.execution.voice_input._logical_screen_size",
                        lambda: (1536, 864))
    sent = []
    monkeypatch.setattr(o, "_panel_control",
                        lambda payload, timeout=1.2: (sent.append(payload) or {"ok": True}))
    seen = {}

    def fake_analyze(question, image_path, *, mode="guide", **kw):
        seen.update(kw)
        return {"ok": True, "text": (
            '{"reply":"روی دکمهٔ سبز کلیک کن",'
            '"marks":[{"type":"circle","x":960,"y":540,"r":50}]}'),
            "model": "DeepSeek V4.1 Flash (low)"}

    monkeypatch.setattr(vision, "analyze_screen", fake_analyze)
    r = o.handle_text("توی بازی چطور روی دکمه سبز کلیک کنم؟", execute=True, allow_planner=False)
    assert r["intent"] == "screen_help" and r["ok"]
    assert r["reply"] == "روی دکمهٔ سبز کلیک کن"
    assert seen.get("ask_annotations") is True
    assert r["marks"] == [{"type": "circle", "x": 768, "y": 432, "r": 40}]
    assert sent and sent[-1]["cmd"] == "annotate" and sent[-1]["marks"] == r["marks"]


def test_screen_help_guide_plain_text_fallback_and_disabled_annotations(monkeypatch):
    monkeypatch.setattr(screen_capture, "capture_screenshot", lambda *a, **k: {
        "ok": True, "path": "/tmp/opencode/fake-screen.png", "width": 1920, "height": 1080})
    sent = []
    monkeypatch.setattr(o, "_panel_control",
                        lambda payload, timeout=1.2: (sent.append(payload) or {"ok": True}))
    seen = {}

    def fake_analyze(question, image_path, *, mode="guide", **kw):
        seen.update(kw)
        return {"ok": True, "text": "پاسخ ساده", "model": "m"}

    monkeypatch.setattr(vision, "analyze_screen", fake_analyze)
    r = o.handle_text("توی بازی چطور روی دکمه سبز کلیک کنم؟", execute=True, allow_planner=False)
    assert r["ok"] and r["reply"] == "پاسخ ساده" and r["marks"] == []
    assert sent and sent[-1]["cmd"] == "clear_annotations"

    S.set_path("agent.annotations_enabled", False)
    seen.clear()
    sent.clear()
    r2 = o.handle_text("توی بازی چطور روی دکمه سبز کلیک کنم؟", execute=True, allow_planner=False)
    assert r2["ok"] and "ask_annotations" not in seen and sent == []


# ---------------------------------------------------------------- barge-in classifiers

def test_barge_in_stop_and_force_kill_classifiers():
    for txt in ("وایسا", "توقف", "stop", "کنسل", "بسه", "کافیه", "cancel"):
        assert o.is_barge_stop_text(txt), txt
    assert not o.is_barge_stop_text("برو به تنظیمات")
    for txt in ("فورس کیل", "فورس کیل کن", "force kill", "force-kill"):
        assert o.is_force_kill_text(txt), txt
    assert not o.is_force_kill_text("سلام")


def test_agent_max_steps_override(monkeypatch):
    responses = iter([
        '{"action":"click","x":1,"y":1}',
        '{"action":"done","reply":"late"}',
    ])
    _shots, calls, model_calls = _setup_agent(monkeypatch, responses)
    res = ca.run_computer_agent("task", max_steps=1)
    assert res["error_code"] == "AGENT_MAX_STEPS" and res["steps"] == 1
    assert len(calls["click"]) == 1 and len(model_calls) == 1

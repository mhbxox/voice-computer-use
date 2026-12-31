import json

from voice_computer_use.config import settings as S
from voice_computer_use.execution import bridges, screen_capture, voice_input
from voice_computer_use.voice import computer_agent as ca
from voice_computer_use.voice import orchestrator as o
from voice_computer_use.voice import vision


def _fake_shot(dest=None, timeout=30.0):
    return {"ok": True, "path": str(dest or "/tmp/opencode/fake-screen.png"),
            "width": 1920, "height": 1080}


def test_agent_system_prompt_has_request_language_and_actions():
    p = ca.system_prompt("توی گروه یه نقطه بذار", (1920, 1080),
                         {"app_id": "org.telegram.desktop", "title": "Telegram"},
                         history="User: سلام", actions=[])
    assert "Persian" in p and "توی گروه یه نقطه بذار" in p
    assert "1920x1080" in p and '"action":"click"' in p
    assert '"action":"type"' in p and '"action":"ask"' in p and '"action":"done"' in p
    assert "Telegram" in p and "User: سلام" in p


def test_parse_agent_action_variants():
    a = ca.parse_action('```json\n{"action":"click","x":10,"y":20}\n```')
    assert a and a["action"] == "click"
    a2 = ca.parse_action('Sure: {"action":"type","text":"سلام"}')
    assert a2 and a2["text"] == "سلام"
    assert ca.parse_action('{"action":"done","reply":"تمام"}')["reply"] == "تمام"
    assert ca.parse_action("I will click the button") is None
    assert ca.parse_action('{"action":"explode"}') is None


def test_agent_multistep_actions_and_coordinates(monkeypatch):
    S.update_settings({"agent": {"action_delay_s": 0.1, "max_steps": 20}})
    monkeypatch.setattr("voice_computer_use.execution.voice_input._logical_screen_size",
                        lambda: (1536, 864))
    monkeypatch.setattr(screen_capture, "capture_screenshot", _fake_shot)
    monkeypatch.setattr(bridges, "active_window",
                        lambda: {"app_id": "org.telegram.desktop", "title": "Telegram"})
    calls = {}
    monkeypatch.setattr(voice_input, "click",
                        lambda button, clicks, x, y: (calls.setdefault("click", (button, clicks, x, y)),
                                                      {"ok": True})[1])
    monkeypatch.setattr(voice_input, "drag",
                        lambda x1, y1, x2, y2, button="left", duration=0.4: (
                            calls.setdefault("drag", (x1, y1, x2, y2)), {"ok": True})[1])
    monkeypatch.setattr(voice_input, "type_text",
                        lambda text: (calls.setdefault("types", []).append(text),
                                      {"ok": True})[1])
    monkeypatch.setattr(voice_input, "press_keys",
                        lambda combo: (calls.setdefault("keys", []).append(combo),
                                       {"ok": True})[1])
    monkeypatch.setattr(voice_input, "move", lambda *a: {"ok": True})
    monkeypatch.setattr(voice_input, "scroll",
                        lambda dx, dy: (calls.setdefault("scroll", (dx, dy)), {"ok": True})[1])
    monkeypatch.setattr(bridges, "open_url",
                        lambda url: (calls.setdefault("url", url), {"ok": True})[1])
    monkeypatch.setattr(bridges, "launch_app",
                        lambda did: (calls.setdefault("app", did), {"ok": True, "activated": True})[1])
    responses = iter([
        '{"action":"click","x":960,"y":540,"button":"left","clicks":2,"why":"open chat"}',
        '{"action":"drag","x1":100,"y1":100,"x2":300,"y2":300}',
        '{"action":"type","text":"سلام\\n."}',
        '{"action":"hotkey","keys":"ctrl+a"}',
        '{"action":"key","key":"enter"}',
        '{"action":"scroll","direction":"down","amount":2,"x":960,"y":540}',
        '{"action":"open_url","url":"https://example.com"}',
        '{"action":"launch_app","app":"telegram"}',
        '{"action":"done","reply":"انجام شد"}',
    ])
    prompts = []
    sessions = []

    def fake_opencode(prompt, image_path, **kw):
        prompts.append(prompt)
        sessions.append(kw.get("session_id"))
        return {"ok": True, "text": next(responses), "model": "DeepSeek V4.1 Flash (low)"}

    monkeypatch.setattr(vision, "_run_opencode", fake_opencode)
    res = ca.run_computer_agent("توی گروه یه نقطه بذار")
    assert res["ok"] and res["done"] and res["reply"] == "انجام شد"
    assert res["steps"] == 8 and len(res["actions"]) == 8
    assert calls["click"] == ("left", 2, 768.0, 432.0)
    assert calls["drag"] == (80.0, 80.0, 240.0, 240.0)
    assert calls["types"] == ["سلام", "."] and "enter" in calls["keys"]
    assert "ctrl+a" in calls["keys"]
    assert calls["scroll"] == (0.0, 8.0)
    assert calls["url"] == "https://example.com"
    assert calls["app"] == "org.telegram.desktop.desktop"
    assert all("tوی گروه" not in p for p in [])  # prompt carries task
    assert "توی گروه یه نقطه بذار" in prompts[0] and "Persian" in prompts[0]
    assert "Actions already executed" in prompts[-1]
    assert sessions[0] and sessions[0].startswith("ses_vcu_")
    assert len(set(sessions)) == 1  # persistent OpenCode session inside one task


def test_freeform_phrase_goes_to_agent_not_unknown(monkeypatch):
    seen = {}
    monkeypatch.setattr(ca, "run_computer_agent",
                        lambda task, **kw: (seen.update(task=task, kw=kw) or {
                            "ok": True, "intent": "computer_agent", "done": True,
                            "reply": "انجام شد", "actions": [], "steps": 0}))
    r = o.handle_text("گروه هور اند هور یه نقطه بذار", execute=True)
    assert r["intent"] == "computer_agent" and r["reply"] == "انجام شد"
    assert seen["task"] == "گروه هور اند هور یه نقطه بذار"
    assert "I didn't catch" not in r["reply"]


def test_app_launch_rule_does_not_steal_compound_task(monkeypatch):
    seen = {}
    monkeypatch.setattr(ca, "run_computer_agent",
                        lambda task, **kw: (seen.update(task=task) or {
                            "ok": True, "intent": "computer_agent", "done": True,
                            "reply": "فرستادم", "actions": [], "steps": 0}))
    r = o.handle_text("تلگرام رو باز کن و به علی پیام بده", execute=True)
    assert r["intent"] == "computer_agent" and seen["task"].startswith("تلگرام")
    # simple open still uses the fast path
    r2 = o.handle_text("تلگرام رو باز کن", execute=False)
    assert r2["intent"] == "app_launch"


def test_compound_click_and_typing_go_to_agent(monkeypatch):
    seen = []
    monkeypatch.setattr(ca, "run_computer_agent",
                        lambda task, **kw: (seen.append(task) or {
                            "ok": True, "intent": "computer_agent", "done": True,
                            "reply": "ok", "actions": [], "steps": 0}))
    o.handle_text("توی تلگرام روی علی کلیک کن", execute=True)
    o.handle_text("توی تلگرام تایپ کن سلام", execute=True)
    assert seen == ["توی تلگرام روی علی کلیک کن", "توی تلگرام تایپ کن سلام"]
    # simple atomic input still fast
    r = o.handle_text("راست کلیک کن", execute=False)
    assert r["intent"] == "mouse_click"
    r = o.handle_text("تایپ کن سلام", execute=False)
    assert r["intent"] == "key_type"


def test_agent_ask_pending_continuation_and_deny(monkeypatch):
    calls = []
    answers = [
        {"ok": True, "intent": "computer_agent", "asked": True, "reply": "مطمئنی بفرستم؟",
         "actions": [{"step": 1, "action": {"action": "click"}, "observation": "ok"}],
         "steps": 1},
        {"ok": True, "intent": "computer_agent", "done": True, "reply": "فرستادم",
         "actions": [], "steps": 2},
    ]

    def fake_agent(task, **kw):
        calls.append((task, kw))
        return answers.pop(0)

    monkeypatch.setattr(ca, "run_computer_agent", fake_agent)
    r = o.handle_text("یه پیام به علی بفرست", execute=True)
    assert r["intent"] == "computer_agent" and r.get("asked") is True
    assert o.has_pending_agent() is True
    r2 = o.handle_text("بله", execute=True)
    assert r2["reply"] == "فرستادم" and r2.get("continued_from_ask") is True
    assert len(calls) == 2 and "User reply/clarification: بله" in calls[1][1]["extra_context"]
    assert len(calls[1][1]["prior_actions"]) == 1
    assert o.has_pending_agent() is False

    # deny path clears pending and does not call the model again
    monkeypatch.setattr(ca, "run_computer_agent",
                        lambda task, **kw: {"ok": True, "intent": "computer_agent",
                                            "asked": True, "reply": "مطمئنی؟",
                                            "actions": [], "steps": 0})
    o.handle_text("یه پیام به علی بفرست", execute=True)
    assert o.has_pending_agent() is True
    r3 = o.handle_text("نه", execute=True)
    assert r3["intent"] == "agent_cancelled" and r3["reply"] == "لغو شد."
    assert o.has_pending_agent() is False


def test_agent_cancel_stops_loop(monkeypatch):
    S.update_settings({"agent": {"action_delay_s": 0.1}})
    monkeypatch.setattr("voice_computer_use.execution.voice_input._logical_screen_size",
                        lambda: (1536, 864))
    monkeypatch.setattr(screen_capture, "capture_screenshot", _fake_shot)
    monkeypatch.setattr(bridges, "active_window", lambda: None)
    monkeypatch.setattr(voice_input, "click",
                        lambda *a, **k: (o.cancel_current(), {"ok": True})[1])
    monkeypatch.setattr(vision, "_run_opencode",
                        lambda *a, **k: {"ok": True, "text":
                                         '{"action":"click","x":10,"y":10}',
                                         "model": "DeepSeek V4.1 Flash (low)"})
    res = ca.run_computer_agent("توی گروه یه نقطه بذار",
                                cancel_event=o._ACTIVE_CANCEL)
    assert res["ok"] is False and res["cancelled"] is True
    assert res["reply"] == "متوقف شد." and len(res["actions"]) == 1


def test_agent_runs_directly_without_approval_even_with_legacy_preview_config(monkeypatch):
    S.update_settings({"preview": {"enabled": True, "timeout_s": 120},
                       "game": {"control_confirm": True}})
    called = []
    monkeypatch.setattr(ca, "run_computer_agent",
                        lambda task, **kw: (called.append(task) or {
                            "ok": True, "intent": "computer_agent", "done": True,
                            "reply": "انجام شد", "actions": [], "steps": 0}))
    r = o.handle_text("توی گروه یه نقطه بذار", execute=True)
    assert called == ["توی گروه یه نقطه بذار"]
    assert r["intent"] == "computer_agent" and r["reply"] == "انجام شد"
    assert not r.get("pending") and "preview" not in S.DEFAULT_SETTINGS
    assert "control_confirm" not in S.DEFAULT_SETTINGS.get("game", {})
    assert not hasattr(o, "has_pending_preview")


def test_compound_screenshot_task_goes_to_general_agent_not_game_control(monkeypatch):
    seen = []
    monkeypatch.setattr(ca, "run_computer_agent",
                        lambda task, **kw: (seen.append(task) or {
                            "ok": True, "intent": "computer_agent", "done": True,
                            "reply": "انجام شد", "actions": [], "steps": 0}))
    task = ("برو توی مرورگر Brave بعد برو توی تب Gemini یه screenshot از تبش بگیر "
            "بعد برو تو فولدری که screenshot رو گذاشتیم و بازش کن رو صفحه")
    r = o.handle_text(task, execute=True)
    assert r["intent"] == "computer_agent" and seen == [task]


def test_agent_toggle_voice_command_and_unsafe_action_validation(monkeypatch):
    r = o.handle_text("عامل کامپیوتر رو خاموش کن", execute=True, allow_planner=False)
    assert r["intent"] == "setting_update" and S.get_path("agent.enabled") is False
    S.set_path("agent.enabled", True)
    # unsafe/invalid model actions never reach input devices
    calls = []
    monkeypatch.setattr(voice_input, "press_keys", lambda k: (calls.append(k), {"ok": True})[1])
    monkeypatch.setattr(bridges, "launch_app", lambda d: {"ok": True})
    monkeypatch.setattr(bridges, "open_url", lambda u: {"ok": True})
    pub, obs = ca.perform_action({"action": "hotkey", "keys": "ctrl+shift+alt+super+x"}, 1920, 1080)
    assert pub.get("error") == "invalid hotkey" and calls == []
    pub, obs = ca.perform_action({"action": "key", "key": "alt+f4"}, 1920, 1080)
    assert pub.get("error") == "invalid key" and calls == []
    pub, obs = ca.perform_action({"action": "launch_app", "app": "bad id;rm -rf"}, 1920, 1080)
    assert pub.get("error") == "invalid app id"
    pub, obs = ca.perform_action({"action": "open_url", "url": "file:///etc/passwd"}, 1920, 1080)
    assert pub.get("error") == "invalid url"
    pub, obs = ca.perform_action({"action": "hotkey", "keys": "ctrl+l"}, 1920, 1080)
    assert obs == "ok" and calls == ["ctrl+l"]


def test_natural_sentences_not_hijacked_by_fast_rules(monkeypatch):
    seen = []
    monkeypatch.setattr(ca, "run_computer_agent",
                        lambda task, **kw: (seen.append(task) or {
                            "ok": True, "intent": "computer_agent", "done": True,
                            "reply": "انجام شد", "actions": [], "steps": 0}))
    phrases = [
        "نشانگر موس رو کمی به سمت راست‌تر حرکت بده و بعد کار رو تمام کن",
        "توی تلگرام سرچ کن علی",
        "توی تلگرام پیام‌های علی رو ببند",
    ]
    for p in phrases:
        r = o.handle_text(p, execute=True)
        assert r["intent"] == "computer_agent", (p, r)
    assert seen == phrases


def test_agent_can_be_disabled_by_env(monkeypatch):
    monkeypatch.setenv("VOICE_AGENT", "0")
    monkeypatch.setenv("VOICE_PLANNER", "0")
    r = o.handle_text("یه نقطه بذار توی گروه", execute=True)
    assert r["intent"] == "unknown" and "I didn't catch" in r["reply"]


def _setup_agent_mocks(monkeypatch, responses, click_ok=True):
    S.update_settings({"agent": {"action_delay_s": 0.05, "max_steps": 20}})
    monkeypatch.setattr("voice_computer_use.execution.voice_input._logical_screen_size",
                        lambda: (1536, 864))
    shots = []

    def fake_shot(dest=None, timeout=30.0):
        shots.append(dest or "/tmp/opencode/fake-screen.png")
        return {"ok": True, "path": shots[-1], "width": 1920, "height": 1080}

    monkeypatch.setattr(screen_capture, "capture_screenshot", fake_shot)
    monkeypatch.setattr(bridges, "active_window", lambda: None)
    calls = {"click": [], "type": [], "keys": []}
    monkeypatch.setattr(voice_input, "click",
                        lambda *a, **k: (calls["click"].append(a),
                                         {"ok": click_ok, **({} if click_ok else {"error_code": "FAIL"})})[1])
    monkeypatch.setattr(voice_input, "type_text",
                        lambda t: (calls["type"].append(t), {"ok": True})[1])
    monkeypatch.setattr(voice_input, "press_keys",
                        lambda k: (calls["keys"].append(k), {"ok": True})[1])
    model_calls = []

    def fake_opencode(prompt, image_path, **kw):
        model_calls.append({"prompt": prompt, "kw": kw})
        return {"ok": True, "text": next(responses), "model": "DeepSeek V4.1 Flash (low)"}

    monkeypatch.setattr(vision, "_run_opencode", fake_opencode)
    return shots, calls, model_calls


def test_agent_batch_one_model_call_with_terminal_done(monkeypatch):
    batch = ('{"actions":['
             '{"action":"click","x":960,"y":540,"why":"open chat"},'
             '{"action":"type","text":".","why":"dot"},'
             '{"action":"key","key":"enter","why":"send"},'
             '{"action":"done","reply":"نقطه فرستاده شد."}],"why":"send dot"}')
    shots, calls, model_calls = _setup_agent_mocks(monkeypatch, iter([batch]))
    res = ca.run_computer_agent("توی گروه یه نقطه بذار")
    assert res["ok"] and res["done"] and res["reply"] == "نقطه فرستاده شد."
    assert res["steps"] == 3 and len(res["actions"]) == 3
    assert len(model_calls) == 1 and len(shots) == 1  # one vision round-trip total
    assert "BATCH format" in model_calls[0]["prompt"]
    assert model_calls[0]["kw"]["session_id"].startswith("ses_vcu_")
    assert calls["click"] == [("left", 1, 768.0, 432.0)]
    assert calls["type"] == ["."] and calls["keys"] == ["enter"]


def test_agent_batch_followup_reuses_session_and_verifies(monkeypatch):
    batch = ('{"actions":['
             '{"action":"click","x":10,"y":10},'
             '{"action":"type","text":"hello"},'
             '{"action":"key","key":"enter"}]}')
    responses = iter([batch, '{"action":"done","reply":"تمام"}'])
    shots, calls, model_calls = _setup_agent_mocks(monkeypatch, responses)
    res = ca.run_computer_agent("یه پیام بفرست")
    assert res["ok"] and res["reply"] == "تمام" and res["steps"] == 3
    assert len(model_calls) == 2 and len(shots) == 2
    assert "BATCH format" in model_calls[0]["prompt"]
    assert "Actions already executed" in model_calls[1]["prompt"]
    assert "Fresh screenshot attached" in model_calls[1]["prompt"]
    sid0 = model_calls[0]["kw"]["session_id"]
    sid1 = model_calls[1]["kw"]["session_id"]
    assert sid0 and sid0 == sid1


def test_agent_batch_stops_on_error_and_replans_without_rest(monkeypatch):
    batch = ('{"actions":['
             '{"action":"click","x":10,"y":10},'
             '{"action":"type","text":"should not run"},'
             '{"action":"done","reply":"bad"}], "why":"test"}')
    responses = iter([batch, '{"action":"done","reply":"recovered"}'])
    shots, calls, model_calls = _setup_agent_mocks(monkeypatch, responses, click_ok=False)
    res = ca.run_computer_agent("کاری انجام بده")
    assert res["ok"] and res["reply"] == "recovered"
    assert calls["type"] == []  # stopped the batch on the failed click
    assert len(res["actions"]) == 1 and res["actions"][0]["observation"].startswith("error")
    assert len(model_calls) == 2
    assert model_calls[0]["kw"]["session_id"] == model_calls[1]["kw"]["session_id"]


def test_persistent_session_lifecycle_and_stale_cleanup(monkeypatch, tmp_path):
    deleted = []
    monkeypatch.setattr(ca, "_delete_opencode_session",
                        lambda sid: (deleted.append(sid), True)[1])
    state = tmp_path / "agent_session.json"
    monkeypatch.setenv("VOICE_AGENT_SESSION_PATH", str(state))
    # a stale session from a dead previous panel process is cleaned on open
    state.write_text(json.dumps({"session_id": "ses_stale_old", "pid": 9999999}))
    sid = ca.open_persistent_session()
    assert sid.startswith("ses_vcu_") and sid != "ses_stale_old"
    assert deleted == ["ses_stale_old"]
    assert json.loads(state.read_text())["session_id"] == sid
    assert ca.open_persistent_session() == sid  # idempotent while panel open
    assert ca.current_session_id() == sid
    assert ca.get_or_create_session_id() == sid
    closed = ca.close_persistent_session(delete=True)
    assert closed == sid and ca.current_session_id() is None
    # lifetime session deleted (brain session, if one was opened, is deleted too)
    assert deleted[0] == "ses_stale_old" and sid in deleted and not state.exists()
    assert ca.current_brain_session_id() is None
    sid2 = ca.open_persistent_session()
    assert sid2 != sid


def test_agent_tasks_share_one_panel_session_until_closed(monkeypatch, tmp_path):
    state = tmp_path / "agent_session.json"
    monkeypatch.setenv("VOICE_AGENT_SESSION_PATH", str(state))
    deleted = []
    monkeypatch.setattr(ca, "_delete_opencode_session",
                        lambda sid: (deleted.append(sid), True)[1])
    sid = ca.open_persistent_session()
    responses = iter([
        '{"action":"done","reply":"اول"}',
        '{"action":"done","reply":"دوم"}',
    ])
    shots, calls, model_calls = _setup_agent_mocks(monkeypatch, responses)
    r1 = ca.run_computer_agent("تسک اول")
    r2 = ca.run_computer_agent("تسک دوم")
    assert r1["reply"] == "اول" and r2["reply"] == "دوم"
    assert len(model_calls) == 2
    assert model_calls[0]["kw"]["session_id"] == sid
    assert model_calls[1]["kw"]["session_id"] == sid  # same session across tasks
    assert "new task" in model_calls[1]["prompt"].lower()
    ca.close_persistent_session(delete=True)
    assert deleted == [sid] and not state.exists()


def test_old_background_session_close_preserves_new_panel_state(monkeypatch, tmp_path):
    state = tmp_path / "agent_session.json"
    monkeypatch.setenv("VOICE_AGENT_SESSION_PATH", str(state))
    deleted = []
    monkeypatch.setattr(ca, "_delete_opencode_session",
                        lambda sid: (deleted.append(sid), True)[1])
    # A new panel opened while the old panel's task is still finishing:
    # state file now belongs to the new panel, old process still has old id.
    state.write_text(json.dumps({"session_id": "ses_new_panel", "pid": 12345}))
    ca._LIFETIME_SESSION_ID = "ses_old_background"
    closed = ca.close_persistent_session(delete=True)
    assert closed == "ses_old_background"
    assert deleted == ["ses_old_background"]
    assert json.loads(state.read_text())["session_id"] == "ses_new_panel"
    ca._LIFETIME_SESSION_ID = None


def test_new_panel_session_keeps_live_old_panel_session(monkeypatch, tmp_path):
    import os
    state = tmp_path / "agent_session.json"
    monkeypatch.setenv("VOICE_AGENT_SESSION_PATH", str(state))
    deleted = []
    monkeypatch.setattr(ca, "_delete_opencode_session",
                        lambda sid: (deleted.append(sid), True)[1])
    state.write_text(json.dumps({"session_id": "ses_old_running", "pid": os.getpid()}))
    sid = ca.open_persistent_session()
    assert sid != "ses_old_running" and sid.startswith("ses_vcu_")
    assert deleted == []  # live old background task keeps its session
    assert json.loads(state.read_text())["session_id"] == sid
    ca._LIFETIME_SESSION_ID = None


def test_self_close_and_force_kill_voice_commands_avoid_agent(monkeypatch):
    sent = []
    monkeypatch.setattr(o, "_panel_control",
                        lambda payload, timeout=1.2: (sent.append(payload) or {"ok": True}))
    called = []
    monkeypatch.setattr(ca, "run_computer_agent",
                        lambda task, **kw: (called.append(task) or {
                            "ok": True, "intent": "computer_agent", "done": True,
                            "reply": "should not run"}))
    r = o.handle_text("و پروسست رو ببند", execute=True)
    assert r["intent"] == "force_kill" and r["ok"]
    assert sent[-1]["cmd"] == "force_kill" and called == []
    r2 = o.handle_text("پنل رو ببند", execute=True)
    assert r2["intent"] == "close_panel" and r2["ok"]
    assert sent[-1]["cmd"] == "close_panel" and called == []
    # dry-run doesn't call socket
    r3 = o.handle_text("کل پروسه رو فورس کیل کن", execute=False)
    assert r3["intent"] == "force_kill" and r3.get("dry_run") and len(sent) == 2
    # panel move still works as before
    r4 = o.handle_text("پنل رو ببر بالا راست", execute=True, allow_planner=False)
    assert r4["intent"] == "move_panel" and sent[-1]["cmd"] == "move_panel"


def test_force_kill_all_kills_children_and_active_vision_procs(monkeypatch):
    from voice_computer_use.voice import vision
    killed = []

    class _Child:
        def __init__(self, pid): self.pid = pid
        def kill(self): killed.append(("child", self.pid))

    class _Me:
        def children(self, recursive=True):
            assert recursive is True
            return [_Child(11), _Child(12)]

    import psutil
    monkeypatch.setattr(psutil, "Process", lambda pid: _Me())
    monkeypatch.setattr(vision, "kill_all_active", lambda: 1)
    n = o.force_kill_all()
    assert killed == [("child", 11), ("child", 12)]
    assert n == 3


def test_vision_kill_all_active_sigkills_process_groups(monkeypatch):
    from voice_computer_use.voice import vision
    calls = []

    class _Proc:
        def __init__(self, pid): self.pid = pid
        def kill(self): calls.append(("proc.kill", self.pid))

    p1, p2 = _Proc(1234), _Proc(5678)
    monkeypatch.setattr(vision, "_ACTIVE_PROCS", {p1, p2})
    monkeypatch.setattr(vision.os, "killpg",
                        lambda pid, sig: calls.append(("killpg", pid, int(sig))))
    n = vision.kill_all_active()
    assert n == 2
    assert ("killpg", 1234, int(vision.signal.SIGKILL)) in calls
    assert ("killpg", 5678, int(vision.signal.SIGKILL)) in calls

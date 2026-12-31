import json

from voice_computer_use.config import settings as S
from voice_computer_use.voice import memory, planner
from voice_computer_use.voice import orchestrator as o


def test_memory_keeps_last_two_assistant_messages_and_clears():
    memory.clear()
    for i in range(1, 4):
        memory.record_exchange(f"u{i}", f"a{i}", backend="local" if i % 2 else "opencode")
    hist = memory.recent(turns=2)
    assistants = [m["content"] for m in hist if m["role"] == "assistant"]
    assert assistants == ["a2", "a3"]
    users = [m["content"] for m in hist if m["role"] == "user"]
    assert "u2" in users and "u3" in users and "u1" not in users
    memory.clear()
    assert memory.recent() == []


def test_orchestrator_chat_fallback_uses_and_updates_memory(monkeypatch):
    memory.clear()
    seen = []

    def fake_chat(text, history=None, model=None, effort=None, backend=None):
        seen.append((text, list(history or []), model, effort))
        return {"ok": True, "text": f"answer to {text}", "backend": "local"}

    monkeypatch.setattr(planner, "chat_reply", fake_chat)
    r1 = o.handle_text("سلام خوبی", execute=True, allow_planner=False)
    assert r1["intent"] == "chat" and "answer to" in r1["reply"]
    assert seen[0][1] == []
    r2 = o.handle_text("اسم من چیه؟", execute=True, allow_planner=False)
    assert r2["intent"] == "chat"
    hist = seen[1][1]
    assert any(m["content"] == "سلام خوبی" for m in hist)
    assert any("answer to سلام خوبی" in m["content"] for m in hist)


def test_chat_reply_local_and_opencode_share_history(tmp_path, monkeypatch):
    planner_cfg = tmp_path / "planner.json"
    monkeypatch.setattr(planner, "CONFIG_PATH", planner_cfg)
    cfg = json.loads(json.dumps(planner.DEFAULT_CONFIG))
    cfg["backend"] = "local"
    planner.save_config(cfg)
    hist = [{"role": "user", "content": "u0"}, {"role": "assistant", "content": "a0"}]
    bodies = []

    class Resp:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"message": {"content": "local reply"}}

    def fake_post(url, json=None, timeout=None):
        bodies.append(json)
        return Resp()

    monkeypatch.setattr(planner.httpx, "post", fake_post)
    res = planner.chat_reply("سلام", history=hist)
    assert res["ok"] and res["text"] == "local reply" and res["backend"] == "local"
    msgs = bodies[0]["messages"]
    assert any(m["content"] == "u0" for m in msgs) and any(m["content"] == "a0" for m in msgs)

    # switch to OpenCode model; history is injected into prompt again
    cfg["backend"] = "opencode"
    cfg["opencode"]["model"] = "opencode-go/deepseek-v4.1-flash"
    planner.save_config(cfg)
    cmds = []

    class R:
        returncode = 0
        stdout = json.dumps({"type": "text", "part": {"type": "text", "text": "opencode reply"}})
        stderr = ""

    def fake_run(cmd, **kw):
        cmds.append(cmd)
        return R()

    monkeypatch.setattr(planner, "find_opencode_exe", lambda: "/usr/bin/opencode")
    monkeypatch.setattr(planner.subprocess, "run", fake_run)
    res2 = planner.chat_reply("سوال بعدی", history=hist)
    assert res2["ok"] and res2["text"] == "opencode reply" and res2["backend"] == "opencode"
    prompt = cmds[0][-1]
    assert "User: u0" in prompt and "Assistant: a0" in prompt and "سوال بعدی" in prompt
    model_arg = cmds[0][cmds[0].index("--model") + 1]
    assert model_arg.startswith("opencode-go/")
    assert "deepseek-v4.1-flash" in model_arg or "muse-ember-1.1" in model_arg


def test_clear_memory_voice_command_and_model_override_chat(monkeypatch):
    memory.record_exchange("old", "old reply")
    r = o.handle_text("clear memory", execute=True, allow_planner=False)
    assert r["intent"] == "clear_memory" and memory.recent() == []

    seen = {}

    def fake_chat(text, history=None, model=None, effort=None, backend=None):
        seen.update(text=text, history=list(history or []), model=model, effort=effort)
        return {"ok": True, "text": "sure, using that model", "backend": "opencode"}

    monkeypatch.setattr(planner, "chat_reply", fake_chat)
    r = o.handle_text("با میوز امبر روی افورت max سلام خوبی", execute=True, allow_planner=False)
    assert r["intent"] == "chat"
    assert seen["text"] == "سلام خوبی"
    assert seen["model"] == "muse" and seen["effort"] == "max"
    assert "Muse Ember 1.1 (max)" in r["reply"]


def test_pending_task_model_override_used_for_next_command(monkeypatch):
    r = o.handle_text("این تسک رو با دیپ‌سیک روی افورت high انجام بده",
                      execute=True, allow_planner=False)
    assert r["intent"] == "set_task_model" and "DeepSeek" in r["reply"]
    seen = {}

    def fake_plan(text, timeout=None, model=None, effort=None):
        seen.update(model=model, effort=effort)
        return None

    def fake_chat(text, history=None, model=None, effort=None, backend=None):
        seen.update(chat_model=model, chat_effort=effort)
        return {"ok": True, "text": "ok", "backend": "opencode"}

    monkeypatch.setattr(planner, "plan_command", fake_plan)
    monkeypatch.setattr(planner, "chat_reply", fake_chat)
    r = o.handle_text("سلام خوبی", execute=True, allow_planner=False)
    assert r["intent"] == "chat"
    assert seen.get("chat_model") or seen.get("model") == "deepseek"
    assert seen.get("chat_effort") or seen.get("effort") == "high"

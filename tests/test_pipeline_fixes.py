import threading
import time

from voice_computer_use.execution import bridges
from voice_computer_use.voice import computer_agent as ca
from voice_computer_use.voice import memory, orchestrator as o
from voice_computer_use.voice.command_queue import CommandQueue


def test_wake_only_is_silent_and_not_recorded(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("wake-only utterance must not run the agent")

    monkeypatch.setattr(ca, "run_computer_agent", boom)
    r = o.handle_text("هیجان نیست.", execute=True)
    assert r["ok"] is True and r["intent"] == "wake_ignored"
    assert r["silent"] is True and r["reply"] == ""
    assert memory.recent() == []


def test_wake_prefixed_command_is_stripped_and_routed():
    r = o.handle_text("Hey Jarvis, تلگرام رو باز کن", execute=False)
    assert r["intent"] == "app_launch"
    assert r["desktop_id"] == "org.telegram.desktop.desktop"
    r = o.handle_text("هیجان نیست و تلگرام رو باز کن", execute=False)
    assert r["intent"] == "app_launch"
    assert r["desktop_id"] == "org.telegram.desktop.desktop"


def test_fuzzy_app_aliases_for_stt_variants():
    cases = {
        "تبگرام رو ببند": "app_close",
        "تلویام رو ببند": "app_close",
        "تلگرامو ببند": "app_close",
        "تلگرم رو باز کن": "app_launch",
        "براوزر رو باز کن": "app_launch",
    }
    for text, intent in cases.items():
        r = o.handle_text(text, execute=False)
        assert r["intent"] == intent, (text, r)
        assert r["desktop_id"] in (
            "org.telegram.desktop.desktop", "com.brave.Browser.desktop")


def test_new_command_supersedes_pending_agent_clarification(monkeypatch):
    calls = []

    def fake_agent(task, **kw):
        calls.append(task)
        return {"ok": True, "intent": "computer_agent", "asked": True,
                "reply": "منظورت چیه؟", "actions": [], "steps": 0}

    monkeypatch.setattr(ca, "run_computer_agent", fake_agent)
    r1 = o.handle_text("یه پیام به علی بفرست", execute=True)
    assert r1.get("asked") is True and o.has_pending_agent() is True

    closed = []
    monkeypatch.setattr(bridges, "close_app",
                        lambda did: (closed.append(did), {"ok": True, "closed": 1})[1])
    r2 = o.handle_text("تلگرام رو ببند", execute=True)
    assert r2["intent"] == "app_close"
    assert closed == ["org.telegram.desktop.desktop"]
    assert len(calls) == 1
    assert o.has_pending_agent() is False


def test_short_noise_is_not_sent_to_visual_agent(monkeypatch):
    assert o._should_use_computer_agent("هیچی") is False
    assert o._should_use_computer_agent("هیجان نیست") is False
    assert o._should_use_computer_agent("توی تلگرام سرچ کن علی") is True

    def boom(*a, **k):
        raise AssertionError("short noise must not run the agent")

    monkeypatch.setattr(ca, "run_computer_agent", boom)
    monkeypatch.setattr(o, "_chat_fallback",
                        lambda text, override, progress: {"ok": True, "intent": "chat",
                                                          "reply": "چی؟"})
    r = o.handle_text("بلابلا", execute=True)
    assert r["intent"] == "chat"


def test_command_queue_coalesces_duplicate_pending_items():
    entered = threading.Event()
    release = threading.Event()
    seen = []

    def worker(item):
        seen.append(item)
        entered.set()
        release.wait(2.0)

    q = CommandQueue(maxsize=5, worker=worker)
    assert q.submit({"text": "تلگرام رو ببند."})
    assert entered.wait(1.0)
    assert q.submit({"text": "تلگرام رو ببند"})
    assert q.submit({"text": "  تلگرام   رو ببند! "})
    assert q.depth() == 1
    assert q.submit({"text": "برو توی تلگرام"})
    assert q.depth() == 2
    assert q.clear_pending() == 2
    release.set()
    time.sleep(0.05)
    assert len(seen) == 1


def test_command_queue_allows_repeat_after_previous_finished():
    done = threading.Event()
    seen = []

    def worker(item):
        seen.append(item)
        done.set()

    q = CommandQueue(maxsize=5, worker=worker)
    assert q.submit("open telegram")
    assert done.wait(1.0)
    done.clear()
    assert q.submit("open telegram")
    assert done.wait(1.0)
    assert seen == ["open telegram", "open telegram"]

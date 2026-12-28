#!/usr/bin/env python3
"""Offline fake end-to-end test of the computer-use agent.

Drives the real ``run_computer_agent`` (and, for one check, the orchestrator)
with a scripted fake OpenCode model stream and fake portal/input actions.
No display, portal daemon, OpenCode CLI, network or real user config/state
is touched: all paths point at a temp dir and every external seam is patched.

Checks: batch execution ordering, terminal ``done``, cancellation both
before the first action and mid-batch (stop), unsafe-key rejection, and the
dangerous-key guard (``security.agent_guard``) — including whether that
guard is actually enforced by ``perform_action``.

Exit code 0 iff all hard checks pass. Run:
    PYTHONPATH=src .venv/bin/python scripts/e2e_fake.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
_SRC = _REPO / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))


class Checks:
    def __init__(self):
        self.results: list[tuple[str, bool, str]] = []

    def check(self, name: str, ok: bool, detail: str = ""):
        self.results.append((name, bool(ok), detail))
        print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""))

    def note(self, text: str):
        print(f"NOTE  {text}")

    @property
    def failed(self):
        return [r for r in self.results if not r[1]]


class Harness:
    """Self-contained monkeypatching harness (mirrors tests/test_computer_agent.py)."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.responses: list[str] = []
        self.model_calls = 0
        self.input_calls: list[tuple[str, tuple]] = []
        self.on_input = None  # optional hook(name, args) run inside fake input
        self._saved: list[tuple[object, str, object]] = []
        self._env: dict[str, str | None] = {}

    def _patch(self, mod, name, value):
        self._saved.append((mod, name, getattr(mod, name)))
        setattr(mod, name, value)

    def __enter__(self):
        from voice_computer_use.config import settings as S
        from voice_computer_use.execution import bridges, screen_capture, voice_input
        from voice_computer_use.security import policy as pol
        from voice_computer_use.voice import computer_agent as ca
        from voice_computer_use.voice import orchestrator as orch
        from voice_computer_use.voice import vision

        self.S, self.ca, self.orch = S, ca, orch
        for k, v in {
            "VOICE_ASSISTANT_CONFIG": str(self.tmp / "assistant.json"),
            "VOICE_AGENT_SESSION_PATH": str(self.tmp / "agent_session.json"),
            "VOICE_MEMORY_PATH": str(self.tmp / "conversation.json"),
            "COMPUTER_USE_LOG_DIR": str(self.tmp / "logs"),
        }.items():
            self._env[k] = os.environ.get(k)
            os.environ[k] = v
        self._patch(S, "CONFIG_PATH", self.tmp / "assistant.json")
        S._CACHE = None
        self._ca_session = ca._LIFETIME_SESSION_ID
        ca._LIFETIME_SESSION_ID = None
        S.update_settings({"agent": {"enabled": True, "action_delay_s": 0.05,
                                     "max_steps": 25, "max_batch_actions": 6}})
        orch._ACTIVE_CANCEL.clear()
        orch._PENDING_AGENT = None

        h = self

        def fake_opencode(prompt, image_path, **kw):
            h.model_calls += 1
            if not h.responses:
                return {"ok": False, "error_code": "VISION_EMPTY"}
            return {"ok": True, "text": h.responses.pop(0),
                    "model": "fake-model (low)"}

        def record(name):
            def fn(*a, **k):
                h.input_calls.append((name, a))
                if h.on_input:
                    h.on_input(name, a)
                return {"ok": True}
            return fn

        self._patch(vision, "_run_opencode", fake_opencode)
        self._patch(screen_capture, "capture_screenshot",
                    lambda dest=None, timeout=30.0: {
                        "ok": True, "path": str(dest or h.tmp / "fake.png"),
                        "width": 1920, "height": 1080})
        self._patch(bridges, "active_window", lambda: None)
        self._patch(bridges, "open_url", record("open_url"))
        self._patch(bridges, "launch_app", record("launch_app"))
        self._patch(voice_input, "_logical_screen_size", lambda: (1920, 1080))
        for name in ("click", "move", "drag", "type_text", "press_keys", "scroll"):
            self._patch(voice_input, name, record(name))
        self._patch(pol, "kill_active", lambda: False)
        self._patch(pol, "audit", lambda *a, **k: None)
        return self

    def __exit__(self, *exc):
        self.ca._LIFETIME_SESSION_ID = self._ca_session
        for mod, name, old in reversed(self._saved):
            setattr(mod, name, old)
        self.S._CACHE = None
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        return False

    def reset(self, responses):
        self.responses = list(responses)
        self.model_calls = 0
        self.input_calls = []
        self.on_input = None
        self.ca._LIFETIME_SESSION_ID = None
        self.orch._ACTIVE_CANCEL.clear()
        self.orch._PENDING_AGENT = None


def main() -> int:
    c = Checks()
    with tempfile.TemporaryDirectory(prefix="vcu-e2e-") as td, \
            Harness(Path(td)) as h:
        ca, orch = h.ca, h.orch

        # 1) Batch ordering + terminal done inside the batch.
        batch = json.dumps({"actions": [
            {"action": "click", "x": 100, "y": 200, "why": "open"},
            {"action": "type", "text": "hello", "why": "type"},
            {"action": "key", "key": "enter", "why": "send"},
            {"action": "done", "reply": "batch done"},
        ]})
        h.reset([batch])
        res = ca.run_computer_agent("fake batch task")
        order = [name for name, _ in h.input_calls]
        c.check("batch executes in order",
                order == ["click", "type_text", "press_keys"],
                f"order={order}")
        c.check("batch terminal done",
                res.get("ok") and res.get("done") and res.get("reply") == "batch done"
                and res.get("steps") == 3 and h.model_calls == 1,
                f"steps={res.get('steps')} model_calls={h.model_calls}")

        # 2) Sequential steps then done (fresh screenshot/model per step).
        h.reset(['{"action":"click","x":10,"y":10}',
                 '{"action":"click","x":20,"y":20}',
                 '{"action":"done","reply":"seq done"}'])
        res = ca.run_computer_agent("fake sequential task")
        c.check("sequential steps then done",
                res.get("ok") and res.get("done") and res.get("steps") == 2
                and h.model_calls == 3,
                f"steps={res.get('steps')} model_calls={h.model_calls}")

        # 3) Cancellation before starting: no model call, no actions.
        h.reset(['{"action":"click","x":10,"y":10}'])
        cancel = threading.Event()
        cancel.set()
        res = ca.run_computer_agent("fake cancel-first task", cancel_event=cancel)
        c.check("cancel before first action",
                res.get("cancelled") and not res.get("ok")
                and h.model_calls == 0 and h.input_calls == [],
                f"error_code={res.get('error_code')}")

        # 4) Mid-batch stop: first action sets cancel; rest must not run.
        h.reset([json.dumps({"actions": [
            {"action": "click", "x": 10, "y": 10},
            {"action": "type", "text": "must not run"},
            {"action": "key", "key": "enter"},
        ]})])
        cancel2 = threading.Event()

        def stop_after_click(name, args):
            if name == "click":
                cancel2.set()
        h.on_input = stop_after_click
        res = ca.run_computer_agent("fake cancel-mid-batch task",
                                    cancel_event=cancel2)
        order = [name for name, _ in h.input_calls]
        c.check("stop mid-batch cancels remaining actions",
                res.get("cancelled") and order == ["click"],
                f"order={order} error_code={res.get('error_code')}")

        # 5) Orchestrator stop token: cancel_current() wires into the agent.
        h.reset([json.dumps({"actions": [
            {"action": "click", "x": 10, "y": 10},
            {"action": "type", "text": "must not run"},
        ]})])

        def orch_stop(name, args):
            if name == "click":
                orch.cancel_current()
        h.on_input = orch_stop
        res = ca.run_computer_agent("fake orchestrator-cancel task",
                                    cancel_event=orch._ACTIVE_CANCEL)
        order = [name for name, _ in h.input_calls]
        c.check("orchestrator cancel_current stops agent",
                res.get("cancelled") and order == ["click"],
                f"order={order}")

        # 6) Unsafe keys/hotkeys are rejected before reaching input devices.
        h.reset([])
        cases = [
            ({"action": "key", "key": "alt+f4"}, "invalid key"),      # '+' in single key
            ({"action": "key", "key": "a;rm -rf"}, "invalid key"),    # shell metachars
            ({"action": "key", "key": "x" * 40}, "invalid key"),      # too long
            ({"action": "hotkey", "keys": "ctrl+shift+alt+super+x"}, "invalid hotkey"),
            ({"action": "hotkey", "keys": "ctrl+alt+delete;rm"}, "invalid hotkey"),
        ]
        unsafe_ok = True
        details = []
        for act, expected in cases:
            pub, obs = ca.perform_action(act, 1920, 1080)
            good = pub.get("error") == expected and not obs == "ok"
            unsafe_ok = unsafe_ok and good
            details.append(f"{act} -> {pub.get('error')!r}")
        c.check("unsafe key/hotkey rejected, nothing executed",
                unsafe_ok and h.input_calls == [],
                "; ".join(details))

        # 7) Dangerous-key guard (security.agent_guard): alt+f4 etc. must be
        #    classified dangerous AND perform_action must enforce it.
        try:
            from voice_computer_use.security import agent_guard
            flagged = all(agent_guard.is_dangerous_key(k) for k in
                          ("alt+f4", "ctrl+alt+delete", "ctrl+q"))
            c.check("dangerous keys classified by agent_guard", flagged,
                    "alt+f4, ctrl+alt+delete, ctrl+q")
            h.input_calls = []
            pub, obs = ca.perform_action({"action": "hotkey", "keys": "alt+f4"},
                                         1920, 1080)
            c.check("perform_action blocks dangerous hotkey",
                    pub.get("error") == "ACTION_BLOCKED" and not h.input_calls,
                    f"error={pub.get('error')!r} obs={obs!r} calls={h.input_calls}")
        except ImportError:
            c.check("dangerous keys classified by agent_guard", False,
                    "agent_guard module missing")

        # 8) Orchestrator routing into the real agent loop (planner off).
        h.reset(['{"action":"click","x":960,"y":540}',
                 '{"action":"done","reply":"orch done"}'])
        try:
            # allow_planner=True is the orchestrator's gate for the agent
            # branch (checked before the planner fallback), so keep it on.
            r = orch.handle_text("click the blue button then finish",
                                 execute=True, allow_planner=True)
            c.check("orchestrator routes free-form task to agent",
                    r.get("intent") == "computer_agent" and r.get("ok")
                    and r.get("reply") == "orch done",
                    f"intent={r.get('intent')}")
        except Exception as e:
            c.check("orchestrator routes free-form task to agent", False,
                    f"{type(e).__name__}: {e}")

    failed = c.failed
    print()
    if failed:
        print(f"FAIL: {len(failed)}/{len(c.results)} checks failed: "
              + ", ".join(n for n, _, _ in failed))
        return 1
    print(f"PASS: all {len(c.results)} checks passed (offline fake e2e)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

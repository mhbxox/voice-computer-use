#!/usr/bin/env python3
"""Benchmark the Skydive-style computer-use agent.

Default ``--fake`` mode runs the *real* ``run_computer_agent`` loop in-process
with ``vision._run_opencode``, screenshot capture, portal bridges and voice
input monkeypatched to deterministic fakes. It never touches the real
OpenCode CLI, portal daemon, display, or user config/session state.

``--live`` is opt-in only: it drives the real agent (real OpenCode + portal)
for a single user-supplied task. Do not run it in CI.

Usage:
    .venv/bin/python scripts/bench_agent.py            # fake, human table
    .venv/bin/python scripts/bench_agent.py --json
    .venv/bin/python scripts/bench_agent.py --fake --output bench.json
    .venv/bin/python scripts/bench_agent.py --live --task "open Brave and search for cats"
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

# Make the repo's src/ importable when run as a plain script.
_REPO = Path(__file__).resolve().parents[1]
_SRC = _REPO / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))


class FakeHarness:
    """Patch all external seams of the agent loop; restore on exit.

    Records every fake model call, screenshot and input action with
    timestamps so benchmarks can derive round-trips and first-action latency.
    """

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.responses: list[str] = []
        self.model_calls: list[dict] = []
        self.screenshots = 0
        self.input_calls: list[tuple[str, tuple, dict]] = []
        self.first_action_at: float | None = None
        self._saved: list[tuple[object, str, object]] = []
        self._env_saved: dict[str, str | None] = {}

    # -- patch helpers -----------------------------------------------------
    def _patch(self, mod, name, value):
        self._saved.append((mod, name, getattr(mod, name)))
        setattr(mod, name, value)

    def __enter__(self):
        from voice_computer_use.config import settings as S
        from voice_computer_use.execution import bridges, screen_capture, voice_input
        from voice_computer_use.security import policy as pol
        from voice_computer_use.voice import computer_agent as ca
        from voice_computer_use.voice import vision

        self._mods = dict(S=S, bridges=bridges, sc=screen_capture,
                          vi=voice_input, pol=pol, ca=ca, vision=vision)

        # Isolate every piece of on-disk state into the temp dir.
        env = {
            "VOICE_ASSISTANT_CONFIG": str(self.tmp / "assistant.json"),
            "VOICE_AGENT_SESSION_PATH": str(self.tmp / "agent_session.json"),
            "VOICE_MEMORY_PATH": str(self.tmp / "conversation.json"),
            "COMPUTER_USE_LOG_DIR": str(self.tmp / "logs"),
        }
        for k, v in env.items():
            self._env_saved[k] = os.environ.get(k)
            os.environ[k] = v
        self._patch(S, "CONFIG_PATH", self.tmp / "assistant.json")
        S._CACHE = None
        self._ca_session_saved = ca._LIFETIME_SESSION_ID
        ca._LIFETIME_SESSION_ID = None
        S.update_settings({"agent": {"enabled": True, "action_delay_s": 0.05,
                                     "max_steps": 25, "max_batch_actions": 6,
                                     "model_timeout_s": 120}})

        harness = self

        def fake_opencode(prompt, image_path, **kw):
            harness.model_calls.append({"prompt": prompt, "kw": kw,
                                        "at": time.monotonic()})
            if not harness.responses:
                return {"ok": False, "error_code": "VISION_EMPTY"}
            return {"ok": True, "text": harness.responses.pop(0),
                    "model": "fake-model (low)"}

        def fake_shot(dest=None, timeout=30.0):
            harness.screenshots += 1
            return {"ok": True, "path": str(dest or harness.tmp / "fake.png"),
                    "width": 1920, "height": 1080}

        def record(name):
            def fn(*a, **k):
                if harness.first_action_at is None:
                    harness.first_action_at = time.monotonic()
                harness.input_calls.append((name, a, k))
                return {"ok": True}
            return fn

        self._patch(vision, "_run_opencode", fake_opencode)
        self._patch(screen_capture, "capture_screenshot", fake_shot)
        self._patch(bridges, "active_window",
                    lambda: {"app_id": "fake.app", "title": "Fake"})
        self._patch(bridges, "open_url", record("open_url"))
        self._patch(bridges, "launch_app", record("launch_app"))
        self._patch(voice_input, "_logical_screen_size", lambda: (1920, 1080))
        self._patch(voice_input, "click", record("click"))
        self._patch(voice_input, "move", record("move"))
        self._patch(voice_input, "drag", record("drag"))
        self._patch(voice_input, "type_text", record("type_text"))
        self._patch(voice_input, "press_keys", record("press_keys"))
        self._patch(voice_input, "scroll", record("scroll"))
        self._patch(pol, "kill_active", lambda: False)
        self._patch(pol, "audit", lambda *a, **k: None)
        return self

    def __exit__(self, *exc):
        ca = self._mods["ca"]
        ca._LIFETIME_SESSION_ID = self._ca_session_saved
        for mod, name, old in reversed(self._saved):
            setattr(mod, name, old)
        self._mods["S"]._CACHE = None
        for k, v in self._env_saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        return False

    def set_responses(self, responses: list[str]) -> None:
        self.responses = list(responses)
        self.model_calls = []
        self.input_calls = []
        self.screenshots = 0
        self.first_action_at = None

    def set_max_steps(self, n: int) -> None:
        self._mods["S"].update_settings(
            {"agent": {"max_steps": n, "action_delay_s": 0.05}})


_CLICK = '{"action":"click","x":960,"y":540,"why":"fake click"}'
_DONE = '{"action":"done","reply":"fake done"}'


def _scenarios(h: FakeHarness) -> list[dict]:
    """(name, task, responses, max_steps) — scripted fake model streams."""
    batch4 = json.dumps({"actions": [
        {"action": "click", "x": 960, "y": 540, "why": "open chat"},
        {"action": "click", "x": 960, "y": 900, "why": "focus input"},
        {"action": "type", "text": "hello", "why": "type text"},
        {"action": "key", "key": "enter", "why": "send"},
        {"action": "done", "reply": "fake done"},
    ]})
    return [
        {"name": "single_action_then_done",
         "task": "fake: click once then finish",
         "responses": [_CLICK, _DONE], "max_steps": 25},
        {"name": "batch_of_4_then_done",
         "task": "fake: batch of four actions then finish",
         "responses": [batch4], "max_steps": 25},
        {"name": "five_sequential_steps",
         "task": "fake: five single steps then finish",
         "responses": [_CLICK] * 5 + [_DONE], "max_steps": 25},
        {"name": "max_steps_limit",
         "task": "fake: never finishes (hits max_steps=3)",
         "responses": [_CLICK] * 10, "max_steps": 3},
    ]


def _run_one(h: FakeHarness, spec: dict) -> dict:
    from voice_computer_use.voice import computer_agent as ca

    h.set_max_steps(spec["max_steps"])
    h.set_responses(spec["responses"])
    start = time.monotonic()
    res = ca.run_computer_agent(spec["task"])
    wall = time.monotonic() - start
    actions = len(res.get("actions") or [])
    calls = len(h.model_calls)
    first_at = h.first_action_at
    return {
        "name": spec["name"],
        "task": spec["task"],
        "ok": bool(res.get("ok")),
        "done": bool(res.get("done")),
        "error_code": res.get("error_code"),
        "model": res.get("model"),
        "model_roundtrips": calls,
        "model_calls": calls,
        "actions_executed": actions,
        "actions": actions,
        "steps": res.get("steps", actions),
        "screenshots": h.screenshots,
        "input_calls": len(h.input_calls),
        "total_wall_time_s": round(wall, 6),
        "wall_time_s": round(wall, 6),
        "total_wall_ms": round(wall * 1000, 3),
        "ms_per_step": round(wall * 1000 / actions, 3) if actions else None,
        "ms_per_model_call": round(wall * 1000 / calls, 3) if calls else None,
        "first_action_latency_ms":
            round((first_at - start) * 1000, 3) if first_at else None,
        "reply": res.get("reply"),
    }


def benchmark_fake(repeats: int = 1) -> dict:
    """Run all fake scenarios `repeats` times; return a JSON-able dict.

    Purely in-process and deterministic apart from wall-clock timings:
    no real OpenCode, portal, display, network or user config is touched.
    Timings measure local loop overhead only — they are NOT model latency.
    """
    repeats = max(1, int(repeats))
    with tempfile.TemporaryDirectory(prefix="vcu-bench-") as td, \
            FakeHarness(Path(td)) as h:
        try:
            from voice_computer_use.voice import orchestrator as orch
            orch._ACTIVE_CANCEL.clear()
            orch._PENDING_AGENT = None
        except Exception:
            pass
        scenarios = []
        for spec in _scenarios(h):
            runs = [_run_one(h, spec) for _ in range(repeats)]
            if repeats == 1:
                scenarios.append(runs[0])
            else:
                base = dict(runs[0])
                for key in ("total_wall_ms", "ms_per_step",
                            "ms_per_model_call", "first_action_latency_ms"):
                    vals = [r[key] for r in runs if r.get(key) is not None]
                    base[key] = round(sum(vals) / len(vals), 3) if vals else None
                base["repeats"] = repeats
                base["runs"] = [
                    {k: r[k] for k in ("total_wall_ms", "ms_per_step",
                                       "first_action_latency_ms",
                                       "model_roundtrips", "actions_executed")}
                    for r in runs]
                scenarios.append(base)
    total_actions = sum(s["actions_executed"] for s in scenarios)
    total_calls = sum(s["model_roundtrips"] for s in scenarios)
    total_ms = sum(s["total_wall_ms"] for s in scenarios)
    return {
        "mode": "fake",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "notice": ("Fake in-process benchmark: timings are local loop "
                   "overhead with a scripted model. They are NOT a measure "
                   "of real model/OpenCode/portal latency."),
        "scenarios": scenarios,
        "summary": {
            "scenarios": len(scenarios),
            "model_roundtrips": total_calls,
            "actions_executed": total_actions,
            "total_wall_ms": round(total_ms, 3),
            "ms_per_step_overall":
                round(total_ms / total_actions, 3) if total_actions else None,
            "all_ok": all(s["ok"] or s["error_code"] == "AGENT_MAX_STEPS"
                          for s in scenarios),
        },
    }


def run_live(task: str, timeout_s: float = 300.0) -> dict:
    """Opt-in live run: real OpenCode + portal via the orchestrator."""
    from voice_computer_use.voice import orchestrator as orch

    result: dict = {}

    def target():
        try:
            # allow_planner=True gates the agent branch in the orchestrator
            # (it is checked before the structured-planner fallback).
            result["res"] = orch.handle_text(task, execute=True,
                                             allow_planner=True)
        except Exception as e:  # surfaced, not swallowed
            result["error"] = f"{type(e).__name__}: {e}"

    start = time.monotonic()
    t = threading.Thread(target=target, daemon=True)
    t.start()
    t.join(timeout_s)
    wall = time.monotonic() - start
    if t.is_alive():
        return {"mode": "live", "task": task, "ok": False,
                "error_code": "LIVE_TIMEOUT",
                "total_wall_time_s": round(wall, 3),
                "note": "Thread still running (daemon); process may exit it."}
    res = result.get("res") or {}
    actions = res.get("actions") or []
    return {
        "mode": "live", "task": task,
        "ok": bool(res.get("ok")), "done": bool(res.get("done")),
        "error_code": res.get("error_code") or result.get("error"),
        "intent": res.get("intent"), "model": res.get("model"),
        "actions_executed": len(actions), "steps": res.get("steps"),
        "total_wall_time_s": round(wall, 3),
        "total_wall_ms": round(wall * 1000, 1),
        "reply": res.get("reply"),
        "actions": actions,
    }


def format_table(report: dict) -> str:
    lines = [
        f"Computer-agent benchmark ({report.get('mode')})",
        report.get("notice", ""),
        "",
        f"{'scenario':<28} {'ok':<5} {'calls':>5} {'acts':>5} {'shots':>5} "
        f"{'wall_ms':>9} {'ms/step':>9} {'1st_ms':>9}  detail",
        "-" * 100,
    ]
    for s in report.get("scenarios", []):
        def fmt(v):
            return "-" if v is None else f"{v:.1f}" if isinstance(v, float) else str(v)
        detail = s.get("error_code") or ("done" if s.get("done") else "")
        lines.append(
            f"{s['name']:<28} {str(s['ok']):<5} {s['model_roundtrips']:>5} "
            f"{s['actions_executed']:>5} {s['screenshots']:>5} "
            f"{fmt(s['total_wall_ms']):>9} {fmt(s['ms_per_step']):>9} "
            f"{fmt(s['first_action_latency_ms']):>9}  {detail}")
    summ = report.get("summary") or {}
    lines += ["", f"summary: {summ.get('scenarios')} scenarios, "
              f"{summ.get('model_roundtrips')} model round-trips, "
              f"{summ.get('actions_executed')} actions, "
              f"{summ.get('total_wall_ms')} ms total"]
    return "\n".join(lines)


def format_markdown(report: dict) -> str:
    if report.get("mode") == "live":
        return "\n".join([
            "# Live computer-agent run", "",
            f"- task: {report.get('task')}",
            f"- ok: {report.get('ok')}  done: {report.get('done')}",
            f"- model: {report.get('model')}",
            f"- actions executed: {report.get('actions_executed')}",
            f"- wall time: {report.get('total_wall_time_s')} s",
            f"- error_code: {report.get('error_code')}",
            f"- reply: {report.get('reply')}", "",
        ])
    lines = ["# Fake computer-agent benchmark", "",
             f"> {report.get('notice')}", "",
             "| scenario | ok | model calls | actions | screenshots | "
             "wall ms | ms/step | first-action ms |",
             "|---|---|---|---|---|---|---|---|"]
    for s in report.get("scenarios", []):
        lines.append(
            f"| {s['name']} | {s['ok']} | {s['model_roundtrips']} | "
            f"{s['actions_executed']} | {s['screenshots']} | "
            f"{s['total_wall_ms']} | {s['ms_per_step']} | "
            f"{s['first_action_latency_ms']} |")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--fake", action="store_true",
                   help="deterministic in-process benchmark (default)")
    p.add_argument("--live", action="store_true",
                   help="opt-in: run one real task via OpenCode+portal")
    p.add_argument("--task", default=None,
                   help="task text for --live (required with --live)")
    p.add_argument("--timeout", type=float, default=300.0,
                   help="live-mode timeout in seconds (default 300)")
    p.add_argument("--repeats", type=int, default=1,
                   help="repeat each fake scenario (default 1)")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.add_argument("--output", default=None,
                   help="also write report to path (.json or .md by suffix)")
    args = p.parse_args(argv)

    if args.live:
        if not args.task:
            p.error("--live requires --task \"...\"")
        report = run_live(args.task, timeout_s=args.timeout)
    else:
        report = benchmark_fake(repeats=args.repeats)

    if args.output:
        out = Path(args.output)
        if out.suffix.lower() == ".md":
            out.write_text(format_markdown(report), encoding="utf-8")
        else:
            out.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                           encoding="utf-8")

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif report.get("mode") == "live":
        print(json.dumps({k: v for k, v in report.items() if k != "actions"},
                         ensure_ascii=False, indent=2))
        print(f"actions: {report.get('actions')}")
    else:
        print(format_table(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

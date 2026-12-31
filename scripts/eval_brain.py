#!/usr/bin/env python3
"""Brain evaluation on noisy Persian/English STT transcripts.

Default mode is offline/fake: a scripted fake model caller returns the
expected brain JSON per case and tool execution is stubbed, so the run
verifies the brain loop plumbing (parse -> validate -> execute -> observe
-> done/ask) without network, portal or display.

Use --live to run the same cases against the real OpenCode brain
(requires the real models + portal tools; slow, opt-in only).

Examples:
    PYTHONPATH=src .venv/bin/python scripts/eval_brain.py
    PYTHONPATH=src .venv/bin/python scripts/eval_brain.py --live
    PYTHONPATH=src .venv/bin/python scripts/eval_brain.py --json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

# (raw STT text, expected first tool or None for pure chat, expected end state)
CASES: list[dict] = [
    {"text": "تبگرام رو ببند", "tool": "close_app", "args": {"app": "telegram"}, "state": "done"},
    {"text": "تلویام رو ببند.", "tool": "close_app", "args": {"app": "telegram"}, "state": "done"},
    {"text": "تلگرم رو باز کن", "tool": "launch_app", "args": {"app": "telegram"}, "state": "done"},
    {"text": "برو توی براوزر", "tool": "launch_app", "args": {"app": "brave"}, "state": "done"},
    {"text": "open obsidian and write today's notes", "tool": "launch_app", "args": {"app": "obsidian"}, "state": "done"},
    {"text": "تلگرام رو باز کن و به علی پیام بده سلام", "tool": "screen_agent", "args": {"task": "تلگرام رو باز کن و به علی پیام بده سلام"}, "state": "done"},
    {"text": "سلام خوبی؟", "tool": None, "args": {}, "state": "done"},
    {"text": "یه پیام به علی بفرست", "tool": None, "args": {}, "state": "waiting_user"},
    {"text": "اسکرین شات بگیر", "tool": "capture_screen", "args": {}, "state": "done"},
]


def _brain_json(case: dict, stage: int) -> dict:
    if stage == 0:
        if case["tool"] is None:
            if case["state"] == "waiting_user":
                return {"reply": "به چه کسی و چه پیامی بفرستم؟", "tool_calls": []}
            return {"reply": "سلام! خوبم، چطور می‌تونم کمک کنم؟", "tool_calls": []}
        return {"reply": "", "tool_calls": [{"name": case["tool"], "arguments": case["args"]}]}
    return {"reply": "انجام شد.", "tool_calls": []}


def run_fake_case(case: dict) -> dict:
    from voice_computer_use.voice import brain, tools

    executed: list[dict] = []

    def fake_execute(name, args=None, **kw):
        executed.append({"name": name, "arguments": args or {}})
        return {"ok": True, "tool": name}

    calls = {"n": 0}

    def caller(prompt, effort=None, task_text=""):
        stage = calls["n"]
        calls["n"] += 1
        return {"ok": True, "text": json.dumps(_brain_json(case, stage), ensure_ascii=False),
                "model": "fake"}

    old_caller, old_exec = brain.MODEL_CALLER, tools.execute_tool
    brain.MODEL_CALLER = caller
    tools.execute_tool = fake_execute
    try:
        t0 = time.time()
        res = brain.run_brain_loop(case["text"], execute=True)
        elapsed = time.time() - t0
    finally:
        brain.MODEL_CALLER, tools.execute_tool = old_caller, old_exec

    exp_tool = case["tool"]
    got_tool = executed[0]["name"] if executed else None
    ok = (res.get("state") == case["state"] and got_tool == exp_tool
          and (exp_tool is None or executed[0]["arguments"] == case["args"]))
    return {"text": case["text"], "ok": bool(ok), "state": res.get("state"),
            "tool": got_tool, "expected_tool": exp_tool,
            "reply": (res.get("reply") or "")[:120], "elapsed_s": round(elapsed, 3),
            "model_calls": calls["n"]}


def run_live_case(case: dict) -> dict:
    from voice_computer_use.voice import brain

    brain.MODEL_CALLER = None
    t0 = time.time()
    res = brain.run_brain_loop(case["text"], execute=True)
    elapsed = time.time() - t0
    tools_used = [c.get("name") for c in (res.get("tool_calls") or [])]
    return {"text": case["text"], "ok": res.get("state") == case["state"],
            "state": res.get("state"), "tool": tools_used[0] if tools_used else None,
            "expected_tool": case["tool"], "reply": (res.get("reply") or "")[:120],
            "elapsed_s": round(elapsed, 2), "model_calls": None}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--live", action="store_true", help="use the real OpenCode brain (slow)")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args(argv)

    runner = run_live_case if args.live else run_fake_case
    results = [runner(c) for c in CASES]
    passed = sum(1 for r in results if r["ok"])
    summary = {"mode": "live" if args.live else "fake",
               "passed": passed, "total": len(results), "results": results}
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        for r in results:
            mark = "PASS" if r["ok"] else "FAIL"
            print(f"[{mark}] {r['text']!r} -> tool={r['tool']} state={r['state']} "
                  f"({r['elapsed_s']}s) reply={r['reply']!r}")
        print(f"{passed}/{len(results)} passed (mode={summary['mode']})")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())

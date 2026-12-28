# Benchmarks: computer-use agent

Tooling for measuring the Skydive-style computer-use agent
(`src/voice_computer_use/voice/computer_agent.py`: screenshot → vision model
via OpenCode → one action or a short batch → portal/uinput execution →
fresh screenshot → repeat) without conflating local loop overhead with real
model/portal latency.

## Fake vs live — read this first

| Mode | What runs | Touches real OpenCode / portal / display? | What the numbers mean |
|---|---|---|---|
| `--fake` (default) | The real `run_computer_agent` loop in-process, with `vision._run_opencode`, `screen_capture.capture_screenshot`, `bridges.*` and `voice_input.*` monkeypatched to a scripted, deterministic fake model and fake input devices | **No.** Runs headless, offline, in CI. Config, session and memory paths are redirected to a temp dir (`VOICE_ASSISTANT_CONFIG`, `VOICE_AGENT_SESSION_PATH`, `VOICE_MEMORY_PATH`, `COMPUTER_USE_LOG_DIR`) | Local Python loop overhead only: parsing, validation, bookkeeping, delays. **Fake numbers must not be claimed as model performance** — the fake "model" answers instantly from a script, so there is no OpenCode CLI, network, vision inference, screenshot capture or uinput latency in them |
| `--live` (opt-in) | One real task through the orchestrator → `run_computer_agent` with the configured OpenCode vision model and the real portal/uinput stack | **Yes.** Requires a running desktop session, portal daemon and OpenCode login | End-to-end wall time for that one task on that machine/model. Useful for before/after comparisons of the same task; still a single sample, not a benchmark |
| `scripts/e2e_fake.py` | The same fake seams as `--fake`, asserting behaviour (ordering, done, cancellation, unsafe-key rejection) | No | Correctness, not speed. Exit code 0/1 for CI |

**Baseline note (real live run):** on 2026-12-27 a real user task via
Telegram/Brave took **~92 s for 16 actions** with the current
screenshot-per-batch OpenCode vision loop. That is the number to beat.
Fake-benchmark timings (typically single-digit ms per step) say nothing
about that loop's latency; they exist to catch regressions in round-trip
*counts* and local overhead, and to keep the loop testable offline.

## Metrics

Per scenario, `--fake` reports:

- **model_roundtrips / model_calls** — number of `vision._run_opencode`
  calls. This is the dominant cost driver live: batching exists specifically
  to cut this number (one round-trip per batch, not per action).
- **actions_executed / steps** — actions actually executed before
  `done`/`ask`/error/max-steps.
- **screenshots** — screenshot captures (one per model round-trip in the
  current loop).
- **total_wall_time_s / total_wall_ms** — wall time of the whole
  `run_computer_agent` call in fake mode.
- **ms_per_step** — wall time ÷ actions executed.
- **ms_per_model_call** — wall time ÷ model round-trips.
- **first_action_latency_ms** — time from loop start to the first executed
  input action (in fake mode: local overhead only).

Fake scenarios: *single action then done* (2 calls / 1 action),
*batch of 4 actions + done in one batch* (1 call / 4 actions),
*5 sequential single steps then done* (6 calls / 5 actions), and
*max-steps limit* (model never finishes; `max_steps=3` ⇒
`AGENT_MAX_STEPS` after 3 actions).

## Commands

```sh
# Fake benchmark (default) — human table
.venv/bin/python scripts/bench_agent.py

# Fake benchmark — machine-readable JSON to stdout, and/or to a file
.venv/bin/python scripts/bench_agent.py --json
.venv/bin/python scripts/bench_agent.py --fake --output bench.json
.venv/bin/python scripts/bench_agent.py --fake --output bench.md  # Markdown

# Repeat each scenario and average timings
.venv/bin/python scripts/bench_agent.py --repeats 5 --json

# Offline end-to-end behaviour checks (PASS/FAIL lines, exit code)
PYTHONPATH=src .venv/bin/python scripts/e2e_fake.py

# Live: one real task end-to-end (opt-in; needs OpenCode + portal + display)
.venv/bin/python scripts/bench_agent.py --live --task "open Brave and search for cats"
.venv/bin/python scripts/bench_agent.py --live --task "..." --timeout 300 --json
```

`benchmark_fake()` is importable (`scripts/bench_agent.py` is loaded via
`importlib` in `tests/test_bench_agent.py`), so tests can assert on the
structured result without subprocess overhead.

Safety properties of fake mode:

- All on-disk state (assistant config, agent session file, conversation
  memory, audit log) is redirected into a fresh temp directory;
  `~/.local/state/voice-computer-use/` and the real config are never read
  for writing or mutated.
- The kill-switch check and audit writes are patched out, so a stray
  `/run/user/$UID/computer-use.kill` or log dir cannot affect results.
- No subprocess is spawned: `_run_opencode`, capture and input are fakes.

## Methodology notes / caveats

- Fake timings include the configured `action_delay_s` (clamped to the
  0.05 s minimum in the harness), so `ms_per_step` has a ~50 ms floor per
  executed action that is *policy delay*, not work.
- Wall-clock numbers vary with machine load; treat round-trip and action
  counts as the stable regression signal, timings as indicative.
- Live runs are single samples on a shared desktop; compare medians over
  several runs of the same task before drawing conclusions.

## Implemented optimizations and what to measure next

The following are now implemented; re-baseline live numbers above when
measuring their effect:

- **Streaming action parsing** (`voice/streaming_json.py`, `agent.stream_actions`):
  completed actions in a batch execute as JSON arrives instead of after the
  whole response. Measure first-action latency vs total model time.
- **Change-gated screenshots** (`agent.change_wait_s`, Freefall-derived
  `screen_diff.py` thumbnail + local-cell + caret rules): after actions the
  screen is polled up to the timeout and the follow-up says changed/unchanged
  so the model does not blindly repeat clicks. Measure model calls and wall
  time on slow/loading apps.
- **Downscaled screenshots** (`agent.max_image_width`, default 1600): fewer
  image tokens/bytes; measure upload/inference time vs coordinate accuracy
  (especially Persian text).
- **AT-SPI element refs** (`agent.use_atspi`): `click_ref`/`type_ref` can
  avoid coordinate misses in accessible apps; measure accuracy on Telegram.

Still worth adding: action-accuracy checks (did the intended click/type land?)
beyond the fake loop's ordering checks, and multi-run live medians with a
canonical task suite.

`e2e_fake.py` now reports that the safety guard blocks dangerous keys at
execution time (`perform_action` returns `ACTION_BLOCKED` for `alt+f4`),
alongside the earlier unsafe-token validation checks.

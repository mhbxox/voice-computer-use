"""Tests for scripts/bench_agent.py and scripts/e2e_fake.py.

scripts/ is not a package, so modules are loaded by file path. The
conftest autouse fixture already isolates CONFIG_PATH / session / memory
into tmp_path; the fake harness additionally redirects env-based paths,
so nothing here touches real user state.
"""
import importlib.util
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_benchmark_fake_returns_expected_scenarios_and_metrics():
    bench = _load("bench_agent_script", ROOT / "scripts" / "bench_agent.py")
    t0 = time.monotonic()
    report = bench.benchmark_fake()
    assert time.monotonic() - t0 < 10  # fast / CI-friendly
    assert report["mode"] == "fake"
    by_name = {s["name"]: s for s in report["scenarios"]}

    for name in ("single_action_then_done", "batch_of_4_then_done",
                 "five_sequential_steps", "max_steps_limit"):
        assert name in by_name, by_name.keys()

    for s in report["scenarios"]:
        for key in ("model_roundtrips", "actions_executed", "total_wall_time_s",
                    "total_wall_ms", "ms_per_step", "first_action_latency_ms",
                    "screenshots"):
            assert key in s, (s["name"], key)

    single = by_name["single_action_then_done"]
    assert single["ok"] and single["model_roundtrips"] == 2
    assert single["actions_executed"] == 1

    batch = by_name["batch_of_4_then_done"]
    assert batch["ok"] and batch["done"]
    assert batch["model_roundtrips"] == 1 and batch["actions_executed"] == 4

    seq = by_name["five_sequential_steps"]
    assert seq["ok"] and seq["model_roundtrips"] == 6
    assert seq["actions_executed"] == 5

    capped = by_name["max_steps_limit"]
    assert capped["error_code"] == "AGENT_MAX_STEPS"
    assert capped["actions_executed"] == 3 and capped["model_roundtrips"] == 3

    # Report is JSON-serialisable and the table/markdown formatters work.
    assert json.loads(json.dumps(report))["mode"] == "fake"
    assert "batch_of_4_then_done" in bench.format_table(report)
    assert "batch_of_4_then_done" in bench.format_markdown(report)

    # summary aggregates are consistent
    summ = report["summary"]
    assert summ["scenarios"] == 4
    assert summ["model_roundtrips"] == sum(
        s["model_roundtrips"] for s in report["scenarios"])


def test_bench_agent_cli_fake_json_and_output(tmp_path):
    py = ROOT / ".venv" / "bin" / "python"
    python = str(py) if py.exists() else sys.executable
    out_json = tmp_path / "bench.json"
    t0 = time.monotonic()
    r = subprocess.run(
        [python, str(ROOT / "scripts" / "bench_agent.py"),
         "--fake", "--json", "--output", str(out_json)],
        capture_output=True, text=True, timeout=60, cwd=str(ROOT))
    assert time.monotonic() - t0 < 30
    assert r.returncode == 0, r.stderr[-2000:]
    report = json.loads(r.stdout)
    assert report["mode"] == "fake" and len(report["scenarios"]) == 4
    saved = json.loads(out_json.read_text(encoding="utf-8"))
    assert saved["summary"]["actions_executed"] == \
        report["summary"]["actions_executed"]


def test_e2e_fake_passes():
    py = ROOT / ".venv" / "bin" / "python"
    python = str(py) if py.exists() else sys.executable
    t0 = time.monotonic()
    r = subprocess.run(
        [python, str(ROOT / "scripts" / "e2e_fake.py")],
        capture_output=True, text=True, timeout=60, cwd=str(ROOT),
        env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(ROOT / "src"),
             "HOME": str(ROOT)})  # minimal env: script must self-isolate
    assert time.monotonic() - t0 < 30
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-2000:]
    assert "PASS:" in r.stdout
    for expected in ("batch executes in order", "terminal done",
                     "cancel before first action", "stop mid-batch",
                     "unsafe key/hotkey rejected"):
        assert expected in r.stdout, expected

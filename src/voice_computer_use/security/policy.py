"""Policy gate: allowlist, kill-switch, audit log (Security & Policy Gate layer)."""
from __future__ import annotations

import json
import os
import time
import tomllib
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "policy.toml"
KILL_FILE = Path(f"/run/user/{os.getuid()}/computer-use.kill")


def load_policy(path: Path | None = None) -> dict:
    p = path or Path(os.environ.get("COMPUTER_USE_CONFIG", DEFAULT_CONFIG))
    if not p.exists():
        return {"allow": [], "hard_deny": [], "allowed_write_roots": ["~/Documents/opencode"]}
    with open(p, "rb") as f:
        return tomllib.load(f)


def kill_active() -> bool:
    return KILL_FILE.exists()


def app_allowed(app_name: str, policy: dict) -> bool:
    name = (app_name or "").lower()
    if any(d.lower() in name for d in policy.get("hard_deny", [])):
        return False
    allow = policy.get("allow", [])
    if not allow:
        return True
    return any(a.lower() in name for a in allow)


def write_path_allowed(path: str | Path, policy: dict) -> bool:
    p = Path(path).expanduser().resolve()
    for root in policy.get("allowed_write_roots", ["~/Documents/opencode"]):
        r = Path(root).expanduser().resolve()
        if p == r or r in p.parents:
            return True
    return False


def audit(tool: str, decision: str, detail: dict, policy: dict | None = None) -> None:
    log_dir = Path(os.environ.get("COMPUTER_USE_LOG_DIR", PROJECT_ROOT / "logs"))
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    f = log_dir / f"audit-{time.strftime('%Y-%m-%d')}.jsonl"
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()), "tool": tool, "decision": decision, **detail}
    try:
        with open(f, "a") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        os.chmod(f, 0o600)
    except OSError:
        pass

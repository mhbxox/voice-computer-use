"""Long-term memory store: JSON file, atomic write, written only via tools."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from pathlib import Path

_LOCK = threading.RLock()

_SECRET_KEY_TOKENS = (
    "password",
    "passwd",
    "pwd",
    "token",
    "secret",
    "api_key",
    "apikey",
    "api-key",
    "رمز",
    "پسورد",
    "توکن",
    "کلید",
)

_SECRET_VALUE_PATTERNS = (
    "password=",
    "passwd=",
    "pwd=",
    "secret=",
    "token=",
    "api_key=",
    "apikey=",
    "api-key=",
)


def memory_path() -> Path:
    env = os.environ.get("VOICE_LONGTERM_MEMORY_PATH", "").strip()
    if env:
        return Path(env).expanduser()
    return Path.home() / ".local" / "state" / "voice-computer-use" / "longterm_memory.json"


def _normalize(key: str) -> str:
    return key.strip().lower()


def _looks_secret(key: str, value: str) -> bool:
    lk = key.lower()
    if any(tok in lk for tok in _SECRET_KEY_TOKENS):
        return True
    lv = value.lower()
    if any(pat in lv for pat in _SECRET_VALUE_PATTERNS):
        return True
    return False


def _load_unlocked() -> list[dict]:
    path = memory_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    if isinstance(data, dict):
        # tolerate {"entries": [...]} shape
        data = data.get("entries", [])
    if not isinstance(data, list):
        return []
    entries: list[dict] = []
    for e in data:
        if not isinstance(e, dict) or "key" not in e or "value" not in e:
            continue
        entries.append(
            {
                "key": str(e.get("key", "")),
                "value": str(e.get("value", "")),
                "updated_at": float(e.get("updated_at", 0.0) or 0.0),
                "source": str(e.get("source", "brain")),
            }
        )
    return entries


def _save_unlocked(entries: list[dict]) -> None:
    path = memory_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".longterm_memory.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(entries, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def read_all(max_entries: int = 30) -> list[dict]:
    with _LOCK:
        entries = _load_unlocked()
    if max_entries is not None and max_entries >= 0 and len(entries) > max_entries:
        entries = entries[-max_entries:] if max_entries else []
    return [dict(e) for e in entries]


def get(key: str) -> str | None:
    if not key or not key.strip():
        return None
    norm = _normalize(key)
    with _LOCK:
        entries = _load_unlocked()
    for e in reversed(entries):
        if _normalize(e["key"]) == norm:
            return e["value"]
    return None


def remember(key: str, value: str, source: str = "brain") -> dict:
    key = (key or "").strip()[:80]
    value = (value or "").strip()[:500]
    if not key:
        return {"ok": False, "error_code": "EMPTY_KEY"}
    if not value:
        return {"ok": False, "error_code": "EMPTY_VALUE"}
    if _looks_secret(key, value):
        return {"ok": False, "error_code": "SECRET_NOT_STORED"}
    norm = _normalize(key)
    entry = {
        "key": key,
        "value": value,
        "updated_at": time.time(),
        "source": str(source or "brain")[:80],
    }
    with _LOCK:
        entries = _load_unlocked()
        entries = [e for e in entries if _normalize(e["key"]) != norm]
        entries.append(entry)
        _save_unlocked(entries)
    return {"ok": True, "key": key}


def forget(key: str) -> dict:
    norm = _normalize(key or "")
    if not norm:
        return {"ok": True, "forgotten": False}
    with _LOCK:
        entries = _load_unlocked()
        kept = [e for e in entries if _normalize(e["key"]) != norm]
        forgotten = len(kept) != len(entries)
        if forgotten:
            _save_unlocked(kept)
    return {"ok": True, "forgotten": forgotten}


def clear() -> dict:
    with _LOCK:
        entries = _load_unlocked()
        n = len(entries)
        if n:
            _save_unlocked([])
        else:
            # ensure empty store persisted only if file existed? keep no-op count 0
            # Still write empty list if file exists with corrupt content? Simplest: write [].
            try:
                if memory_path().exists():
                    _save_unlocked([])
            except OSError:
                pass
    return {"ok": True, "cleared": n}


def format_for_prompt(max_chars: int = 1500) -> str:
    entries = read_all(max_entries=0) if False else _read_all_unbounded()
    if not entries:
        return ""
    lines = [f"- {e['key']}: {e['value']}" for e in entries]
    text = "\n".join(lines)
    if len(text) <= max_chars:
        return text
    # truncate safely at line boundary if possible
    if max_chars <= 0:
        return ""
    truncated = text[:max_chars]
    # cut at last newline if one exists beyond half
    idx = truncated.rfind("\n")
    if idx > max_chars // 2:
        truncated = truncated[:idx]
    return truncated


def _read_all_unbounded() -> list[dict]:
    with _LOCK:
        return [dict(e) for e in _load_unlocked()]

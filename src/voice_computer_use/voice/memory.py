"""Shared conversation memory across local qwen and OpenCode backends.

Stores last chronological messages (user + assistant) in a small JSON file so
switching brain/model keeps conversational context. Guarantees at least the
last N assistant replies (default 2 turns) are available.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from voice_computer_use.config.settings import get_path

STATE_DIR = Path.home() / ".local/state/voice-computer-use"
MEMORY_PATH = STATE_DIR / "conversation.json"
LOCK = threading.RLock()
MAX_STORED = 40


def _path() -> Path:
    env = os.environ.get("VOICE_MEMORY_PATH")
    return Path(env) if env else MEMORY_PATH


def _load() -> list[dict]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [m for m in data if isinstance(m, dict) and m.get("role") in ("user", "assistant")]
    except Exception:
        pass
    return []


def _save(messages: list[dict]) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        path = _path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(messages[-MAX_STORED:], ensure_ascii=False, indent=2),
                       encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        pass


def add_message(role: str, content: str, backend: str = "", meta: dict | None = None) -> None:
    content = (content or "").strip()
    if not content or role not in ("user", "assistant"):
        return
    with LOCK:
        msgs = _load()
        msgs.append({"role": role, "content": content, "backend": backend,
                     "ts": time.time(), **({"meta": meta} if meta else {})})
        _save(msgs)


def record_exchange(user_text: str, assistant_text: str, backend: str = "") -> None:
    if get_path("conversation.enabled", True) is False:
        return
    if user_text:
        add_message("user", user_text, backend)
    if assistant_text:
        add_message("assistant", assistant_text, backend)


def turns_count() -> int:
    try:
        return max(1, int(get_path("conversation.memory_turns", 2)))
    except Exception:
        return 2


def recent(turns: int | None = None, max_chars: int = 4000) -> list[dict]:
    n = turns if turns is not None else turns_count()
    with LOCK:
        msgs = _load()
    # Keep at least the last n assistant replies and their preceding user msgs.
    if not msgs:
        return []
    assistant_indices = [i for i, m in enumerate(msgs) if m.get("role") == "assistant"]
    start = 0
    if len(assistant_indices) >= n:
        start = assistant_indices[-n]
        # include the user message that produced that reply
        if start > 0 and msgs[start - 1].get("role") == "user":
            start -= 1
    selected = msgs[start:]
    # Also ensure last n user messages are present
    user_indices = [i for i, m in enumerate(selected) if m.get("role") == "user"]
    if len(user_indices) < n:
        start = max(0, min(start, len(msgs) - n * 2))
        selected = msgs[start:]
    out, total = [], 0
    for m in reversed(selected):
        c = m.get("content", "")
        if total + len(c) > max_chars:
            break
        out.append({"role": m["role"], "content": c})
        total += len(c)
    out.reverse()
    return out


def format_for_prompt(turns: int | None = None, max_chars: int = 3000) -> str:
    hist = recent(turns=turns, max_chars=max_chars)
    if not hist:
        return ""
    lines = []
    for m in hist:
        who = "User" if m["role"] == "user" else "Assistant"
        lines.append(f"{who}: {m['content']}")
    return "\n".join(lines)


def clear() -> None:
    with LOCK:
        _save([])

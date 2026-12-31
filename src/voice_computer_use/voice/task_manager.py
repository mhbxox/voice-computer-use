"""Task state manager: each user request is a Task; LLM decides pending question."""

from __future__ import annotations

import dataclasses
import secrets
import threading
import time
from dataclasses import dataclass, field

STATES = ("understanding", "executing", "waiting_user", "done", "failed", "cancelled")
TERMINAL_STATES = frozenset({"done", "failed", "cancelled"})


@dataclass
class Task:
    id: str
    raw_text: str
    interpretation: str = ""
    state: str = "understanding"
    pending_question: str = ""
    history: list[dict] = field(default_factory=list)
    reply: str = ""
    error_code: str = ""
    model: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def touch(self) -> None:
        self.updated_at = time.time()

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "raw_text": self.raw_text,
            "interpretation": self.interpretation,
            "state": self.state,
            "pending_question": self.pending_question,
            "history": [dict(h) if isinstance(h, dict) else h for h in self.history],
            "reply": self.reply,
            "error_code": self.error_code,
            "model": self.model,
            "created_at": float(self.created_at),
            "updated_at": float(self.updated_at),
        }


_KNOWN_FIELDS = {f.name for f in dataclasses.fields(Task)}


def _truncate(value, limit: int = 200) -> str:
    try:
        text = str(value)
    except Exception:
        text = "<unserializable>"
    text = text.replace("\n", " ")
    if len(text) > limit:
        text = text[:limit] + "…"
    return text


class TaskManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._tasks: dict[str, Task] = {}
        self._active_id: str | None = None
        self._counter = 0

    # for tests / internal
    def clear(self) -> None:
        with self._lock:
            self._tasks.clear()
            self._active_id = None
            self._counter = 0

    def create(self, raw_text: str, model: str = "") -> Task:
        with self._lock:
            self._counter += 1
            task_id = f"task_{secrets.token_hex(4)}_{self._counter}"
            # guarantee uniqueness even in improbable collision
            while task_id in self._tasks:
                task_id = f"task_{secrets.token_hex(6)}_{self._counter}"
            now = time.time()
            task = Task(
                id=task_id,
                raw_text=str(raw_text or ""),
                model=str(model or ""),
                created_at=now,
                updated_at=now,
            )
            self._tasks[task_id] = task
            self._active_id = task_id
            return task

    def get(self, task_id: str) -> Task | None:
        with self._lock:
            return self._tasks.get(task_id)

    def active(self) -> Task | None:
        with self._lock:
            if self._active_id is None:
                return None
            task = self._tasks.get(self._active_id)
            if task is None or task.state in TERMINAL_STATES:
                return None
            return task

    def last(self) -> Task | None:
        with self._lock:
            if self._active_id is None:
                return None
            return self._tasks.get(self._active_id)

    def update(self, task_id: str, **fields) -> Task | None:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return None
            for k, v in fields.items():
                if k not in _KNOWN_FIELDS:
                    continue
                if k == "state" and v not in STATES:
                    raise ValueError(f"invalid state: {v!r}")
                setattr(task, k, v)
            task.touch()
            return task

    def set_state(self, task_id: str, state: str) -> Task | None:
        if state not in STATES:
            raise ValueError(f"invalid state: {state!r}")
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return None
            task.state = state
            task.touch()
            return task

    def append_history(self, task_id: str, entry: dict) -> Task | None:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return None
            item = dict(entry) if isinstance(entry, dict) else {"value": entry}
            item.setdefault("ts", time.time())
            task.history.append(item)
            task.touch()
            return task

    def set_pending(self, task_id: str, question: str) -> Task | None:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return None
            task.pending_question = str(question or "")
            task.state = "waiting_user"
            task.touch()
            return task

    def clear_pending(self, task_id: str) -> Task | None:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return None
            task.pending_question = ""
            if task.state == "waiting_user":
                task.state = "understanding"
            task.touch()
            return task

    def complete(self, task_id: str, reply: str = "") -> Task | None:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return None
            task.state = "done"
            task.reply = str(reply or "")
            task.pending_question = ""
            task.touch()
            return task

    # allow positional reply optional per spec signature complete(task_id, reply)
    def fail(self, task_id: str, error_code: str = "", reply: str = "") -> Task | None:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return None
            task.state = "failed"
            task.error_code = str(error_code or "")
            if reply:
                task.reply = str(reply)
            task.touch()
            return task

    def cancel(self, task_id: str) -> Task | None:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return None
            task.state = "cancelled"
            task.touch()
            return task

    def format_for_prompt(self, task: Task | None = None, max_history: int = 8) -> str:
        with self._lock:
            if task is None:
                task = self.active() or self.last()
            if task is None:
                return ""
            lines: list[str] = []
            lines.append(f"Task {task.id} [{task.state}]")
            if task.raw_text:
                lines.append(f"User request: {_truncate(task.raw_text, 500)}")
            if task.interpretation:
                lines.append(f"Interpretation: {_truncate(task.interpretation, 500)}")
            if task.pending_question:
                lines.append(f"Pending question: {_truncate(task.pending_question, 400)}")
            if task.reply:
                lines.append(f"Reply: {_truncate(task.reply, 400)}")
            if task.error_code:
                lines.append(f"Error: {_truncate(task.error_code, 200)}")
            history = task.history[-max_history:] if max_history and max_history > 0 else []
            if history:
                lines.append("History:")
                for entry in history:
                    if isinstance(entry, dict):
                        tool = entry.get("tool") or entry.get("name") or entry.get("action") or "step"
                        if "ok" in entry:
                            status = "ok" if entry.get("ok") else "error"
                        elif entry.get("error") or entry.get("error_code"):
                            status = "error"
                        else:
                            status = str(entry.get("status") or "done")
                        detail = ""
                        for k in ("error", "error_code", "result", "summary", "output", "value"):
                            if entry.get(k) not in (None, ""):
                                detail = f" {_truncate(entry[k], 200)}"
                                break
                        lines.append(f"- {tool}: {status}{detail}")
                    else:
                        lines.append(f"- {_truncate(entry, 200)}")
            return "\n".join(lines)


manager = TaskManager()


def get_manager() -> TaskManager:
    return manager


def reset_for_tests() -> None:
    manager.clear()

"""Bounded FIFO command queue with one sequential worker thread."""
from __future__ import annotations

import queue
import re
import threading
from typing import Callable


def _dedupe_key(item) -> tuple:
    """Stable key used to coalesce identical pending commands."""
    if isinstance(item, dict):
        if item.get("wav"):
            return ("wav", str(item.get("wav")))
        if item.get("text") is not None:
            text = str(item.get("text") or "").strip().lower()
            text = re.sub(r"[\s.!؟?،؛;,]+", " ", text).strip()
            return ("text", text)
        return ("dict", repr(sorted((str(k), repr(v)) for k, v in item.items())))
    if isinstance(item, str):
        text = re.sub(r"[\s.!؟?،؛;,]+", " ", item.strip().lower()).strip()
        return ("text", text)
    try:
        hash(item)
        return ("obj", item)
    except Exception:
        return ("repr", repr(item))


class CommandQueue:
    def __init__(self, maxsize: int = 10, worker: Callable[[object], None] | None = None,
                 on_change: Callable[[int, int], None] | None = None):
        self.maxsize = max(1, int(maxsize))
        self.worker = worker
        self.on_change = on_change
        self._q: queue.Queue = queue.Queue(maxsize=self.maxsize)
        self._thread: threading.Thread | None = None
        self._started = threading.Event()
        self._current = None
        self._lock = threading.Lock()
        self._stopped = False
        self._pending_keys: dict[tuple, int] = {}

    def _ensure_thread(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stopped = False
        self._thread = threading.Thread(target=self._run, daemon=True, name="command-queue")
        self._thread.start()

    def submit(self, item) -> bool:
        with self._lock:
            if self._stopped:
                return False
            key = _dedupe_key(item)
            if self._pending_keys.get(key, 0) > 0:
                # Identical command already waiting: coalesce silently.
                return True
            self._ensure_thread()
            try:
                self._q.put_nowait(item)
                ok = True
            except queue.Full:
                ok = False
            if ok:
                self._pending_keys[key] = self._pending_keys.get(key, 0) + 1
            depth = self._q.qsize()
        if ok:
            self._notify(depth)
        return ok

    def _notify(self, depth: int | None = None):
        if self.on_change is None:
            return
        try:
            d = self._q.qsize() if depth is None else depth
            self.on_change(d, 1 if self._current is not None else 0)
        except Exception:
            pass

    def _remove_pending_key_locked(self, item) -> None:
        if item is None:
            return
        key = _dedupe_key(item)
        n = self._pending_keys.get(key, 0) - 1
        if n > 0:
            self._pending_keys[key] = n
        else:
            self._pending_keys.pop(key, None)

    def _run(self):
        while True:
            item = self._q.get()
            if item is None:
                self._q.task_done()
                break
            with self._lock:
                self._remove_pending_key_locked(item)
            self._current = item
            self._notify()
            try:
                if self.worker is not None:
                    self.worker(item)
            except Exception:
                pass
            finally:
                self._current = None
                try:
                    self._q.task_done()
                except Exception:
                    pass
                self._notify()

    def clear_pending(self) -> int:
        removed = 0
        with self._lock:
            while True:
                try:
                    item = self._q.get_nowait()
                    removed += 1
                except queue.Empty:
                    break
                else:
                    if item is not None:
                        self._remove_pending_key_locked(item)
                    try:
                        self._q.task_done()
                    except Exception:
                        pass
            # Anything left (e.g. a stop sentinel) has no pending key.
            self._pending_keys.clear()
        if removed:
            self._notify()
        return removed

    def depth(self) -> int:
        return self._q.qsize()

    def active(self) -> bool:
        return self._current is not None

    def stop(self):
        with self._lock:
            self._stopped = True
            self._pending_keys.clear()
            try:
                self._q.put_nowait(None)
            except queue.Full:
                pass
        self._thread = None

"""Bounded FIFO command queue with one sequential worker thread."""
from __future__ import annotations

import queue
import threading
from typing import Callable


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
            self._ensure_thread()
            try:
                self._q.put_nowait(item)
                ok = True
            except queue.Full:
                ok = False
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

    def _run(self):
        while True:
            item = self._q.get()
            if item is None:
                self._q.task_done()
                break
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
                    self._q.get_nowait()
                    removed += 1
                except queue.Empty:
                    break
                else:
                    try:
                        self._q.task_done()
                    except Exception:
                        pass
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
            try:
                self._q.put_nowait(None)
            except queue.Full:
                pass
        self._thread = None

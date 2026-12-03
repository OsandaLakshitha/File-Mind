"""Generic cancellable background task (duplicate search, indexing, Recycle Bin moves)."""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable

from PySide6.QtCore import QThread, Signal

from app.database.database import Database

log = logging.getLogger(__name__)
TaskFn = Callable[[threading.Event, Callable[[int, int, str], None]], object]


class TaskThread(QThread):
    progress = Signal(int, int, str)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn: TaskFn, db: Database) -> None:
        super().__init__()
        self._fn, self._db = fn, db
        self._cancel = threading.Event()
        self._last = 0.0

    def cancel(self) -> None:
        self._cancel.set()

    def _on_progress(self, done: int, total: int, text: str) -> None:
        now = time.monotonic()
        if now - self._last >= 0.1:
            self._last = now
            self.progress.emit(done, total, text)

    def run(self) -> None:
        try:
            self.done.emit(self._fn(self._cancel, self._on_progress))
        except Exception as exc:
            log.exception("Background task failed")
            self.failed.emit(str(exc))
        finally:
            self._db.close_thread_connection()

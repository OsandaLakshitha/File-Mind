"""Small fire-and-forget jobs on the global thread pool (file inspection)."""
from __future__ import annotations

import logging
import threading
from typing import Callable

from PySide6.QtCore import QObject, QRunnable, Signal

from app.database.database import Database

log = logging.getLogger(__name__)


class JobSignals(QObject):
    result = Signal(int, object)     # token, value
    error = Signal(int, str)
    progress = Signal(int, int, int)  # token, done, total


class Job(QRunnable):
    """``signals`` must be owned by a long-lived QObject (not by the job) so delivery is safe."""

    def __init__(self, token: int, fn: Callable, signals: JobSignals, cancel: threading.Event,
                 db: Database | None = None) -> None:
        super().__init__()
        self.token, self.fn, self.signals, self.cancel, self.db = token, fn, signals, cancel, db

    def run(self) -> None:
        try:
            value = self.fn(self.cancel, lambda d, t: self.signals.progress.emit(self.token, d, t))
            if not self.cancel.is_set():
                self.signals.result.emit(self.token, value)
        except Exception as exc:
            log.debug("Job failed: %s", exc)
            if not self.cancel.is_set():
                self.signals.error.emit(self.token, str(exc))
        finally:
            if self.db is not None:
                self.db.close_thread_connection()

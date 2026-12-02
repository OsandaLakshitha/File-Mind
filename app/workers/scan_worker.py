"""Runs a scan off the UI thread and reports through Qt signals."""
from __future__ import annotations

import logging
import threading
import time

from PySide6.QtCore import QThread, Signal

from app.core.scanner import ProtectedPathError, ScanOptions, ScanProgress, Scanner
from app.database.database import Database

log = logging.getLogger(__name__)


class ScanThread(QThread):
    progress = Signal(int, str)      # files seen, current folder
    done = Signal(object)            # ScanSummary
    failed = Signal(str)

    def __init__(self, db: Database, root: str, options: ScanOptions) -> None:
        super().__init__()
        self._db, self._root, self._options = db, root, options
        self._cancel = threading.Event()
        self._last = 0.0

    def cancel(self) -> None:
        self._cancel.set()

    def _on_progress(self, p: ScanProgress) -> None:
        now = time.monotonic()
        if now - self._last >= 0.1:            # throttle to ~10 updates/second
            self._last = now
            self.progress.emit(p.files, p.current)

    def run(self) -> None:
        try:
            summary = Scanner(self._db).scan(self._root, self._options, self._cancel, self._on_progress)
            self.done.emit(summary)
        except (ProtectedPathError, OSError) as exc:
            log.warning("Scan refused: %s", exc)
            self.failed.emit(str(exc))
        except Exception as exc:  # pragma: no cover - defensive
            log.exception("Unexpected scan error")
            self.failed.emit(f"Unexpected error: {exc}")
        finally:
            self._db.close_thread_connection()

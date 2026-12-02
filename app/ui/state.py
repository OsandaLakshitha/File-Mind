"""Application-wide state: the database, the running scan, and change notifications."""
from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QFileDialog, QWidget

from app.core.scanner import ScanOptions
from app.database.database import Database
from app.utils.config import database_path, get_settings
from app.workers.scan_worker import ScanThread

log = logging.getLogger(__name__)


class AppState(QObject):
    data_changed = Signal()
    scan_started = Signal(str)
    scan_progress = Signal(int, str)
    scan_finished = Signal(object)
    scan_failed = Signal(str)

    def __init__(self, db: Database | None = None) -> None:
        super().__init__()
        self.db = db or Database(database_path())
        self._thread: ScanThread | None = None
        self._alive: set[ScanThread] = set()   # keep finished-but-still-exiting threads referenced

    @property
    def scanning(self) -> bool:
        return self._thread is not None

    def choose_and_scan(self, parent: QWidget | None = None) -> None:
        path = QFileDialog.getExistingDirectory(parent, "Choose a folder to scan", get_settings().default_scan_dir)
        if path:
            self.start_scan(path)

    def start_scan(self, root: str) -> None:
        if self._thread is not None:
            return
        options = ScanOptions([ln for ln in get_settings().exclusions.splitlines()])
        t = ScanThread(self.db, root, options)
        t.progress.connect(self.scan_progress)
        t.done.connect(self._done)
        t.failed.connect(self._failed)
        t.finished.connect(lambda t=t: self._cleanup(t))
        self._thread = t
        self._alive.add(t)
        log.info("Scan started: %s", root)
        self.scan_started.emit(root)
        t.start()

    def cancel_scan(self) -> None:
        if self._thread:
            self._thread.cancel()

    def _done(self, summary) -> None:
        log.info("Scan %s: %d files (+%d ~%d -%d)", summary.status, summary.seen, summary.added,
                 summary.updated, summary.removed)
        self._thread = None
        self.scan_finished.emit(summary)
        self.data_changed.emit()

    def _failed(self, message: str) -> None:
        self._thread = None
        self.scan_failed.emit(message)
        self.data_changed.emit()

    def _cleanup(self, t: ScanThread) -> None:
        self._alive.discard(t)
        t.deleteLater()

    def clear_data(self) -> None:
        if self.scanning:
            return
        self.db.clear()
        log.info("Indexed data cleared")
        self.data_changed.emit()

    def shutdown(self) -> None:
        if self._thread:
            self._thread.cancel()
        for t in list(self._alive):
            t.wait(5000)

"""Application-wide state: the database, the running scan, and change notifications."""
from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QFileDialog, QWidget

from app.core.content_indexer import ContentIndexer
from app.core.duplicate_detector import DuplicateDetector, RemovalPlan
from app.core.extractors import INDEXABLE_EXTS
from app.core.file_operations import move_to_recycle_bin
from app.core import operations
from app.core.scanner import ScanOptions
from app.core.video_matcher import VideoMatcher
from app.database.database import Database
from app.utils.config import database_path, get_settings
from app.workers.scan_worker import ScanThread
from app.workers.task_worker import TaskThread

log = logging.getLogger(__name__)


class AppState(QObject):
    data_changed = Signal()
    scan_started = Signal(str)
    scan_progress = Signal(int, str)
    scan_finished = Signal(object)
    scan_failed = Signal(str)
    busy_changed = Signal(bool)
    task_started = Signal(str, str)           # kind, title
    task_progress = Signal(str, int, int, str)  # kind, done, total, text
    task_finished = Signal(str, object)
    task_failed = Signal(str, str)

    def __init__(self, db: Database | None = None) -> None:
        super().__init__()
        self.db = db or Database(database_path())
        self._thread: ScanThread | None = None
        self._task: TaskThread | None = None
        self._alive: set = set()   # keep finished-but-still-exiting threads referenced

    @property
    def scanning(self) -> bool:
        return self._thread is not None

    @property
    def busy(self) -> bool:
        """Only one heavy job at a time keeps disk use predictable and the UI simple."""
        return self._thread is not None or self._task is not None

    def choose_and_scan(self, parent: QWidget | None = None) -> None:
        path = QFileDialog.getExistingDirectory(parent, "Choose a folder to scan", get_settings().default_scan_dir)
        if path:
            self.start_scan(path)

    def start_scan(self, root: str) -> None:
        if self.busy:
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
        self.busy_changed.emit(True)
        t.start()

    def cancel_scan(self) -> None:
        self.cancel_current()

    def cancel_current(self) -> None:
        for t in (self._thread, self._task):
            if t:
                t.cancel()

    def _done(self, summary) -> None:
        log.info("Scan %s: %d files (+%d ~%d -%d)", summary.status, summary.seen, summary.added,
                 summary.updated, summary.removed)
        self._thread = None
        self.scan_finished.emit(summary)
        self.data_changed.emit()
        self.busy_changed.emit(False)
        if summary.status == "completed" and get_settings().index_contents:
            self.start_indexing(only_if_pending=True)

    def _failed(self, message: str) -> None:
        self._thread = None
        self.scan_failed.emit(message)
        self.data_changed.emit()
        self.busy_changed.emit(False)

    # -- generic background tasks ---------------------------------------------
    def start_task(self, kind: str, title: str, fn) -> bool:
        if self.busy:
            return False
        t = TaskThread(fn, self.db)
        t.progress.connect(lambda d, tot, txt: self.task_progress.emit(kind, d, tot, txt))
        t.done.connect(lambda r: self._task_done(kind, r))
        t.failed.connect(lambda m: self._task_failed(kind, m))
        t.finished.connect(lambda t=t: self._cleanup(t))
        self._task = t
        self._alive.add(t)
        log.info("Task started: %s", kind)
        self.task_started.emit(kind, title)
        self.busy_changed.emit(True)
        t.start()
        return True

    def _task_done(self, kind: str, result) -> None:
        self._task = None
        self.task_finished.emit(kind, result)
        self.data_changed.emit()
        self.busy_changed.emit(False)

    def _task_failed(self, kind: str, message: str) -> None:
        self._task = None
        self.task_failed.emit(kind, message)
        self.data_changed.emit()
        self.busy_changed.emit(False)

    def start_duplicate_search(self) -> bool:
        return self.start_task("duplicates", "Searching for duplicate files",
                               lambda cancel, prog: DuplicateDetector(self.db).run(cancel, prog))

    def start_video_search(self) -> bool:
        return self.start_task("videos", "Looking for the same video saved more than once",
                               lambda cancel, prog: VideoMatcher(self.db).run(cancel, prog))

    def start_indexing(self, only_if_pending: bool = False) -> bool:
        if not self.db.fts_available:
            return False
        max_bytes = get_settings().max_index_size_mb << 20
        if only_if_pending and self.db.content_candidate_count(INDEXABLE_EXTS, max_bytes) == 0:
            return False
        return self.start_task("index", "Indexing document contents",
                               lambda cancel, prog: ContentIndexer(self.db).run(max_bytes, cancel, prog))

    def start_trash(self, plan: RemovalPlan) -> bool:
        return self.start_trash_files(plan.files)

    def start_trash_files(self, files) -> bool:
        files = list(files)
        return self.start_task("trash", "Moving files to the Recycle Bin",
                               lambda cancel, prog: operations.trash_files(self.db, files, cancel, prog))

    def start_operation(self, kind: str, title: str, items, on_conflict: str | None = None) -> bool:
        """Run approved move/copy/rename items. ``kind``: organize | move | copy | rename."""
        conflict = on_conflict or get_settings().conflict_behavior
        conflict = "skip" if conflict == "skip" else "keep_both"
        return self.start_task(kind, title, lambda cancel, prog: operations.run_items(
            self.db, kind, title, list(items), cancel, prog, conflict))

    def start_undo(self, batch_id: int) -> bool:
        return self.start_task("undo", "Undoing the last operation",
                               lambda cancel, prog: operations.undo_batch(self.db, batch_id, cancel, prog))

    def start_categorize(self, ids: list[int], category: str | None) -> bool:
        return self.start_task("categorize", "Updating categories",
                               lambda cancel, prog: operations.categorize_files(self.db, list(ids), category))

    def _cleanup(self, t) -> None:
        self._alive.discard(t)
        t.deleteLater()

    def clear_data(self) -> None:
        if self.busy:
            return
        self.db.clear()
        log.info("Indexed data cleared")
        self.data_changed.emit()

    def shutdown(self) -> None:
        self.cancel_current()
        for t in list(self._alive):
            t.wait(5000)

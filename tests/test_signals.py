import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def test_progress_signals_survive_files_over_2gb():
    """Regression: Signal(int, int, int) raised OverflowError for byte counts above 2**31."""
    from PySide6.QtCore import QCoreApplication
    from app.workers.job import JobSignals
    from app.workers.task_worker import TaskThread
    app = QCoreApplication.instance() or QCoreApplication([])
    got = []
    sig = JobSignals()
    sig.progress.connect(lambda t, d, total: got.append((t, d, total)))
    sig.progress.emit(1, 3_500_000_000, 40_000_000_000)
    assert got == [(1, 3_500_000_000, 40_000_000_000)]
    t = TaskThread(lambda c, p: None, db=None)
    t.progress.emit(5, 6_000_000, "x")               # file counts stay far below the limit

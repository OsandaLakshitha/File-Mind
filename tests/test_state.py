import os
import threading
import time

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def wait(qapp, cond, timeout=20):
    end = time.time() + timeout
    while not cond() and time.time() < end:
        qapp.processEvents()
        time.sleep(0.02)
    for _ in range(10):
        qapp.processEvents()
        time.sleep(0.01)
    return cond()


def test_background_jobs_run_clean_up_and_report(qapp, tmp_path):
    """Regression: a patch once deleted AppState._cleanup/clear_data/shutdown; every job type must finish cleanly."""
    from app.database.database import Database
    from app.ui.state import AppState
    root = tmp_path / "lib"
    root.mkdir()
    for i in range(5):
        (root / f"f{i}.txt").write_text("same content")
    state = AppState(Database(tmp_path / "s.db"))
    finished = []
    state.task_finished.connect(lambda k, r: finished.append((k, r)))
    state.scan_finished.connect(lambda s: finished.append(("scan", s)))
    state.start_scan(str(root))
    assert wait(qapp, lambda: not state.busy and finished)
    assert state.db.stats()["count"] == 5 and not state._alive             # thread released after it exited
    assert state.start_duplicate_search() and wait(qapp, lambda: not state.busy and not state._alive)
    assert state.db.duplicate_summary()["groups"] == 1
    from app.core.operations import OpItem
    src = root / "f0.txt"
    st = os.stat(src)
    assert state.start_operation("move", "t", [OpItem("move", str(src), str(root / "sub" / "f0.txt"), st.st_size, st.st_mtime)])
    assert wait(qapp, lambda: not state.busy and not state._alive)
    assert (root / "sub" / "f0.txt").exists() and not src.exists()
    batch = state.db.recent_batches()[0]
    assert state.start_undo(batch.id) and wait(qapp, lambda: not state.busy and not state._alive)
    assert src.exists() and not (root / "sub").exists()
    failures = []
    state.scan_failed.connect(failures.append)
    state.start_scan(str(tmp_path / "does-not-exist"))                  # refused: must report, then free the app
    assert wait(qapp, lambda: not state.busy and not state._alive) and failures
    state.clear_data()
    assert state.db.stats()["count"] == 0
    state.shutdown()

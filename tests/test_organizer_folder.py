"""Regression for: 'it organizes my Documents folder even though I scanned a different test folder'."""
import os
import threading
import time

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def env(tmp_path):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from app.core.scanner import ScanOptions, Scanner
    from app.database.database import Database
    from app.ui.state import AppState
    from app.utils.config import get_settings
    docs = tmp_path / "Documents"                 # the decoy: a real-looking parent with its own loose files
    test = docs / "Test Folder"
    test.mkdir(parents=True)
    old = time.time() - 7200
    for folder, names in ((docs, ["decoy.pdf", "decoy.png"]), (test, ["a.pdf", "b.png", "c.mp3"])):
        for n in names:
            p = folder / n
            p.write_bytes(b"x" * 100)
            os.utime(p, (old, old))
    db = Database(tmp_path / "o.db")
    get_settings().default_scan_dir = str(docs)   # the fallback points at the WRONG folder
    state = AppState(db)
    yield app, state, db, docs, test, lambda root: Scanner(db).scan(str(root), ScanOptions([]), threading.Event())
    state.shutdown()


def wait(app, state):
    end = time.time() + 20
    while state.busy and time.time() < end:
        app.processEvents()
        time.sleep(0.02)
    for _ in range(10):
        app.processEvents()
        time.sleep(0.01)


def test_defaults_to_last_scanned_folder_and_creates_subfolders_inside_it(env):
    from app.ui.pages.organizer import OrganizerPage, same_path
    app, state, db, docs, test, scan = env
    scan(test)
    page = OrganizerPage(state)
    assert same_path(page.folder, str(test))                           # not the Settings default (Documents)
    assert {r.name for r in page.plan.rows} == {"a.pdf", "b.png", "c.mp3"}
    assert page.combo.currentText().startswith("Last scanned") and str(test) in page.combo.currentText()
    page._set_all(True)
    assert all(os.path.dirname(r.dst).startswith(str(test)) for r in page.plan.rows)
    from app.core.operations import OpItem  # noqa: F401
    state.start_operation("organize", "t", [r.to_item() for r in page._approved()])
    wait(app, state)
    assert sorted(p.name for p in test.iterdir()) == ["Audio", "Documents", "Images"]       # created INSIDE the test folder
    assert sorted(p.name for p in docs.iterdir()) == ["Test Folder", "decoy.pdf", "decoy.png"]   # parent untouched


def test_follows_new_scans_until_the_user_picks_a_folder(env):
    from app.ui.pages.organizer import OrganizerPage, same_path
    app, state, db, docs, test, scan = env
    other = docs / "Second"
    other.mkdir()
    (other / "z.txt").write_bytes(b"z")
    os.utime(other / "z.txt", (time.time() - 7200,) * 2)
    scan(test)
    page = OrganizerPage(state)
    scan(other)                                                        # scan something else while the page exists
    page.on_show()
    assert same_path(page.folder, str(other))                          # follows the most recent scan
    page.combo.setCurrentIndex(next(i for i in range(page.combo.count()) if same_path(page.combo.itemData(i), str(test))))
    assert same_path(page.folder, str(test)) and page._explicit
    scan(other)
    page.on_show()
    assert same_path(page.folder, str(test))                           # an explicit choice is respected


def test_falls_back_to_settings_default_and_picks_up_changes(env):
    from app.ui.pages.organizer import OrganizerPage, same_path
    app, state, db, docs, test, scan = env
    from app.utils.config import get_settings
    page = OrganizerPage(state)                                        # nothing scanned yet
    assert same_path(page.folder, str(docs))
    get_settings().default_scan_dir = str(test)                        # changed in Settings while the app is running
    page.on_show()
    assert same_path(page.folder, str(test))

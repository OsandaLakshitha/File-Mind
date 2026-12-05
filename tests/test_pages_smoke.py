"""Drives every page with real data and fails on ANY unhandled exception (PySide only prints those)."""
import os
import sys
import threading
import time

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def app_env(tmp_path):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    errors = []
    old = sys.excepthook
    sys.excepthook = lambda t, e, tb: errors.append(f"{t.__name__}: {e}")
    root = tmp_path / "Library"
    for rel, data in {"Docs/report.pdf": b"%PDF-1.4 x", "Docs/notes.txt": b"notes text", "Pics/a.png": b"png" * 50,
                      "Pics/b.jpg": b"jpg" * 50, "Vids/clip.mp4": b"v" * 5000, "Vids/clip copy.mp4": b"v" * 5000,
                      "Music/s.mp3": b"m" * 300, "Zips/x.zip": b"z" * 400, "Apps/setup.exe": b"e" * 800,
                      "Code/main.py": b"print(1)", "Misc/data.bin": b"b" * 90,
                      "loose.pdf": b"%PDF-1.4 loose", "loose.png": b"png" * 9}.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        t = time.time() - 7200
        os.utime(p, (t, t))
    from app.core.scanner import ScanOptions, Scanner
    from app.database.database import Database
    from app.ui.state import AppState
    db = Database(tmp_path / "smoke.db")
    Scanner(db).scan(str(root), ScanOptions([]), threading.Event())
    state = AppState(db)
    from app.utils.config import get_settings
    get_settings().default_scan_dir = str(root)
    yield app, state, root, errors
    state.shutdown()
    sys.excepthook = old


def pump(app, n=8):
    for _ in range(n):
        app.processEvents()
        time.sleep(0.01)


def test_every_page_and_every_category_tile_works(app_env):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from app.core.categorizer import Category
    from app.ui.main_window import MainWindow
    app, state, root, errors = app_env
    w = MainWindow(state)
    w.show()
    for key in w.pages:                                   # every page opens and refreshes
        w.go(key, animate=False)
        pump(app)
        w.pages[key].refresh() if hasattr(w.pages[key], "refresh") else None
        pump(app)

    cat = w.pages["categories"]                           # the reported bug: clicking category tiles
    w.go("categories", animate=False)
    for _round in range(2):
        for c in Category:
            QTest.mouseClick(cat.tiles[c], Qt.LeftButton)
            pump(app, 3)
            assert cat.current == c and w.topbar.crumb.text().count(c.label) == 1
    assert cat.largest.lay.count() > 1 and cat.recent.lay.count() > 1

    files = w.pages["files"]                              # selection, inspector, bulk bar
    w.go("files", animate=False)
    pump(app)
    files.table.selectAll()
    pump(app)
    assert files.bulk.isVisible()
    files.table.clearSelection()
    files.table.selectRow(0)
    pump(app, 20)

    search = w.pages["search"]
    for text in ("report", ".png", "zzz-no-match", ""):
        search.set_query(text)
        pump(app, 15)
    search.content_sw.setChecked(True)
    search.set_query("notes")
    pump(app, 15)

    dup = w.pages["duplicates"]                           # both modes
    dup.mode_seg._buttons["similar"].click()
    pump(app)
    dup.mode_seg._buttons["identical"].click()
    pump(app)

    org = w.pages["organizer"]
    org.refresh()
    pump(app)
    assert org.plan is not None and org.plan.rows
    settings = w.pages["settings"]
    for i in range(settings.nav.count()):
        settings.nav.setCurrentRow(i)
        pump(app)
    w.topbar.theme_btn.click()                            # theme switch repaints everything
    pump(app, 15)
    w.close()
    assert errors == [], errors

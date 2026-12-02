import os
import threading
import time

import pytest

from app.core.categorizer import Category
from app.core.scanner import ExclusionMatcher, ProtectedPathError, ScanOptions, Scanner, is_protected
from app.database.database import Database
from app.database.models import FileFilter


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "t.db")


def make_tree(root, files):
    for rel, size in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * size)


def scan(db, root, rules=(), cancel=None):
    return Scanner(db, batch_size=3).scan(str(root), ScanOptions(list(rules)), cancel or threading.Event())


TREE = {"a.pdf": 100, "b.JPG": 200, "sub/c.py": 10, "sub/deep/d.mp4": 5000, "sub/deep/e.txt": 7, "f.unknown": 1}


def test_full_scan_counts_and_categories(db, tmp_path):
    root = tmp_path / "data"
    make_tree(root, TREE)
    s = scan(db, root)
    assert (s.status, s.seen, s.added, s.updated, s.removed) == ("completed", 6, 6, 0, 0)
    assert db.stats()["count"] == 6 and db.stats()["size"] == sum(TREE.values())
    t = db.category_totals()
    assert t[Category.IMAGES] == (1, 200) and t[Category.VIDEOS] == (1, 5000) and t[Category.OTHER] == (1, 1)


def test_incremental_rescan(db, tmp_path):
    root = tmp_path / "data"
    make_tree(root, TREE)
    scan(db, root)
    s2 = scan(db, root)
    assert (s2.added, s2.updated, s2.removed) == (0, 0, 0)          # unchanged files are not rewritten
    (root / "a.pdf").write_bytes(b"y" * 555)                         # modified
    os.utime(root / "a.pdf", (time.time() + 5, time.time() + 5))
    (root / "sub/c.py").unlink()                                     # deleted
    (root / "new.zip").write_bytes(b"z")                             # added
    s3 = scan(db, root)
    assert (s3.added, s3.updated, s3.removed) == (1, 1, 1)
    assert db.stats()["count"] == 6
    assert db.query_files(FileFilter(text="a.pdf"))[0].size == 555


def test_cancelled_scan_keeps_index_and_removes_nothing(db, tmp_path):
    root = tmp_path / "data"
    make_tree(root, TREE)
    scan(db, root)
    (root / "a.pdf").unlink()
    ev = threading.Event()
    ev.set()
    s = scan(db, root, cancel=ev)
    assert s.status == "cancelled" and s.removed == 0 and db.stats()["count"] == 6


def test_exclusions(db, tmp_path):
    root = tmp_path / "data"
    make_tree(root, {**TREE, "node_modules/x.js": 3, "sub/skip.tmp": 4, "keep/ok.txt": 1})
    scan(db, root, rules=["node_modules", "*.tmp", str(root / "sub" / "deep")])
    names = {r.name for r in db.query_files(limit=100)}
    assert "x.js" not in names and "skip.tmp" not in names and "d.mp4" not in names and "ok.txt" in names


def test_matcher_rules():
    m = ExclusionMatcher(["# comment", "", ".git", "*.log"])
    assert m.excluded(".GIT", "/r/.GIT") and m.excluded("a.log", "/r/a.log") and not m.excluded("a.txt", "/r/a.txt")


def test_symlinks_are_not_followed(db, tmp_path):
    root, outside = tmp_path / "data", tmp_path / "outside"
    make_tree(root, {"a.txt": 1})
    make_tree(outside, {"secret.txt": 9})
    try:
        os.symlink(outside, root / "link", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    s = scan(db, root)
    assert s.seen == 1 and s.skipped == 1


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="needs non-root POSIX")
def test_unreadable_folder_is_counted_not_fatal(db, tmp_path):
    root = tmp_path / "data"
    make_tree(root, {"ok.txt": 1, "locked/x.txt": 1})
    os.chmod(root / "locked", 0)
    try:
        s = scan(db, root)
    finally:
        os.chmod(root / "locked", 0o755)
    assert s.status == "completed" and s.errors == 1 and s.seen == 1


def test_protected_and_missing_roots(db, tmp_path):
    assert is_protected("/proc") or os.name == "nt"
    with pytest.raises(ProtectedPathError if os.name != "nt" else Exception):
        scan(db, "/proc" if os.name != "nt" else r"C:\Windows")
    with pytest.raises(NotADirectoryError):
        scan(db, tmp_path / "nope")


def test_filters(db, tmp_path):
    root = tmp_path / "data"
    make_tree(root, TREE)
    scan(db, root)
    assert [r.name for r in db.query_files(FileFilter(text=".pdf"))] == ["a.pdf"]
    assert {r.name for r in db.query_files(FileFilter(text="DEEP"))} == set()            # names only, not folders
    assert {r.name for r in db.query_files(FileFilter(text="e"))} >= {"e.txt", "d.mp4".replace("d.mp4", "e.txt")}
    assert db.count(FileFilter(size_min=100, size_max=1000)) == (2, 300)
    assert db.count(FileFilter(category=Category.CODE))[0] == 1
    assert db.count(FileFilter(modified_since=time.time() + 3600))[0] == 0
    assert db.count(FileFilter(text="100%_"))[0] == 0                                    # LIKE wildcards are escaped


def test_sorting_trend_history_and_clear(db, tmp_path):
    root = tmp_path / "data"
    make_tree(root, TREE)
    scan(db, root)
    scan(db, root)
    assert db.query_files(sort="size", desc=True)[0].name == "d.mp4"
    assert db.query_files(sort="name", desc=False)[0].name == "a.pdf"
    assert db.query_files(sort="; DROP TABLE files", desc=True)                          # unknown key falls back safely
    assert len(db.trend()) == 2 and db.recent_scans(1)[0].status == "completed"
    assert db.folder_totals(1)[0][1] == 5007
    db.clear()
    assert db.stats()["count"] == 0 and db.recent_scans() == []


def test_interrupted_scans_are_marked(tmp_path):
    p = tmp_path / "i.db"
    d1 = Database(p)
    d1.begin_scan("/x")
    d1.close_thread_connection()
    d2 = Database(p)
    assert d2.recent_scans()[0].status == "interrupted"

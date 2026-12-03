import hashlib
import os
import sys
import threading
import time
import types

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from helpers import make_docx, make_pdf  # noqa: E402

from app.core import file_operations
from app.core.content_indexer import ContentIndexer
from app.core.duplicate_detector import DuplicateDetector, build_removal_plan
from app.core.extractors import ExtractionError, extract_text
from app.core.inspector import read_metadata, sha256_file
from app.core.scanner import ScanOptions, Scanner
from app.database.database import Database
from app.database.models import FileFilter


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "t.db")


def scan(db, root):
    return Scanner(db, batch_size=5).scan(str(root), ScanOptions([]), threading.Event())


def put(root, rel, data):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data if isinstance(data, bytes) else data.encode())
    return p


def detect(db):
    return DuplicateDetector(db).run(threading.Event())


# ---------------------------------------------------------------- duplicates
def test_duplicate_detection_end_to_end(db, tmp_path):
    root = tmp_path / "d"
    big = os.urandom(300_000)
    put(root, "a/photo.jpg", big)
    put(root, "b/photo copy.jpg", big)                         # identical, different name
    put(root, "c/other.bin", big[:-1] + bytes([big[-1] ^ 1]))  # same size, differs in last byte
    put(root, "x/same_head.bin", big[:200_000] + os.urandom(100_000))  # same size, same start, different tail
    put(root, "e1.txt", "hello world")
    put(root, "sub/e2.txt", "hello world")
    put(root, "z1.dat", b"")                                    # empty files are never "duplicates"
    put(root, "z2.dat", b"")
    put(root, "u.txt", "unique content!")
    scan(db, root)
    r = detect(db)
    assert (r.groups, r.redundant, r.recoverable) == (2, 2, 300_000 + 11)
    names = [sorted(f.name for f in g.files) for g in db.duplicate_groups()]
    assert ["photo copy.jpg", "photo.jpg"] in names and ["e1.txt", "e2.txt"] in names
    assert not any("z1.dat" in n for n in names)
    assert db.duplicate_summary()["groups"] == 2


def test_hash_cache_and_invalidation(db, tmp_path):
    root = tmp_path / "d"
    put(root, "a.txt", "same data here")
    p2 = put(root, "b.txt", "same data here")
    scan(db, root)
    assert detect(db).files_hashed == 2
    assert detect(db).files_hashed == 0                         # cached
    p2.write_bytes(b"changed!!!!!!!")                           # same size, different content
    os.utime(p2, (time.time() + 9, time.time() + 9))
    scan(db, root)                                              # rescan updates mtime -> hash invalid
    assert db.duplicate_summary()["groups"] == 0
    assert detect(db).groups == 0


def test_cancel_detection_keeps_progress(db, tmp_path):
    root = tmp_path / "d"
    for i in range(6):
        put(root, f"f{i}.txt", "dup" * 10)
    scan(db, root)
    ev = threading.Event()
    ev.set()
    r = DuplicateDetector(db).run(ev)
    assert r.cancelled and r.files_hashed == 0


def test_removal_plan_enforces_safety(db, tmp_path):
    root = tmp_path / "d"
    paths = [put(root, f"{n}/f.txt", "payload payload") for n in "abc"]
    scan(db, root)
    detect(db)
    g = db.duplicate_groups()[0]
    ids = [f.id for f in g.files]
    plan = build_removal_plan([(g, set(ids))])                  # try to remove every copy
    assert plan.count == 0 and plan.problems
    plan = build_removal_plan([(g, set(ids[:2]))])
    assert plan.count == 2 and len(plan.groups[0].keep) == 1 and not plan.problems
    os.utime(paths[0], (time.time() + 50, time.time() + 50))    # a copy changes after hashing
    changed = next(f for f in g.files if f.path == str(paths[0]))
    plan = build_removal_plan([(g, {changed.id})])
    assert plan.count == 0 and plan.problems
    keep_id = next(f.id for f in g.files if f.path == str(paths[2]))
    paths[2].unlink()                                           # the copy that should stay vanishes
    plan = build_removal_plan([(g, set(ids) - {keep_id})])
    assert plan.count == 0 and any("should stay" in p for p in plan.problems)


def test_move_to_recycle_bin_never_deletes_permanently(db, tmp_path, monkeypatch):
    root = tmp_path / "d"
    a, b = put(root, "a.txt", "dupdup"), put(root, "b.txt", "dupdup")
    scan(db, root)
    detect(db)
    g = db.duplicate_groups()[0]
    calls = []
    fake = types.SimpleNamespace(send2trash=lambda p: (calls.append(p), os.rename(p, p + ".trashed")))
    monkeypatch.setitem(sys.modules, "send2trash", fake)
    res = file_operations.move_to_recycle_bin([g.files[1]], db)
    assert len(res.moved) == 1 and calls == [g.files[1].path]
    assert db.stats()["count"] == 1 and db.duplicate_summary()["groups"] == 0    # cascade cleaned hashes
    monkeypatch.setitem(sys.modules, "send2trash", None)                         # simulate "not installed"
    with pytest.raises(file_operations.RecycleBinUnavailable):
        file_operations.move_to_recycle_bin([g.files[0]], db)
    assert os.path.exists(g.files[0].path)                                      # still there


def test_failure_isolated_per_file(db, tmp_path, monkeypatch):
    root = tmp_path / "d"
    put(root, "a.txt", "dupdup"), put(root, "b.txt", "dupdup"), put(root, "c.txt", "dupdup")
    scan(db, root)
    detect(db)
    files = db.duplicate_groups()[0].files

    def fake_trash(p):
        if p.endswith("b.txt"):
            raise OSError("locked")
        os.remove(p)
    monkeypatch.setitem(sys.modules, "send2trash", types.SimpleNamespace(send2trash=fake_trash))
    res = file_operations.move_to_recycle_bin(files[:2] if files[0].name != "b.txt" else files[:2], db)
    assert len(res.failed) + len(res.moved) == 2


# ---------------------------------------------------------------- content search
def test_extractors(tmp_path):
    make_docx(tmp_path / "a.docx", ["Quarterly budget &amp; forecast", "Second paragraph"])
    assert "budget & forecast" in extract_text(str(tmp_path / "a.docx"), "docx")
    make_pdf(tmp_path / "a.pdf", "Lease agreement for the apartment")
    assert "Lease agreement" in extract_text(str(tmp_path / "a.pdf"), "pdf")
    (tmp_path / "bin.txt").write_bytes(b"abc\x00\x01\x02" * 100)
    with pytest.raises(ExtractionError):
        extract_text(str(tmp_path / "bin.txt"), "txt")
    (tmp_path / "bad.docx").write_bytes(b"not a zip")
    with pytest.raises(ExtractionError):
        extract_text(str(tmp_path / "bad.docx"), "docx")
    (tmp_path / "bad.pdf").write_bytes(b"%PDF-garbage")
    with pytest.raises(ExtractionError):
        extract_text(str(tmp_path / "bad.pdf"), "pdf")
    (tmp_path / "u16.txt").write_bytes("héllo wörld".encode("utf-16"))
    assert "wörld" in extract_text(str(tmp_path / "u16.txt"), "txt")


def index(db, max_mb=25):
    return ContentIndexer(db).run(max_mb * 1024 * 1024, threading.Event())


def test_fts_search_and_incremental_indexing(db, tmp_path):
    root = tmp_path / "d"
    make_pdf(root / "lease.pdf", "Lease agreement for the apartment on Maple Street")
    make_docx(root / "budget.docx", ["Annual budget forecast", "Maple syrup expenses"])
    put(root, "notes.txt", "meeting notes about the forecast")
    put(root, "photo.jpg", b"\xff\xd8\xff not text")
    put(root, "scan.pdf", b"%PDF-1.4 broken")
    scan(db, root)
    r = index(db)
    assert (r.indexed, r.skipped) == (3, 1)                    # jpg isn't eligible; broken pdf is skipped
    assert db.content_stats(("pdf", "docx", "txt"), 25 << 20) == (4, 3)
    hits, total = db.search_content("forecast")
    assert total == 2 and {h[0].name for h in hits} == {"budget.docx", "notes.txt"}
    assert "\x02forecast\x03" in hits[0][1].lower() or "\x02Forecast\x03" in hits[0][1]
    assert db.search_content("mapl")[1] == 2                   # prefix match on the last word
    assert db.search_content("maple street")[1] == 1           # AND across words
    assert db.search_content("budget", FileFilter(category=None, size_max=1))[1] == 0   # filters apply
    for evil in ('"', "forecast OR *", "NEAR(a b)", "a AND", "'; DROP TABLE files;--", ""):
        db.search_content(evil)                                # must never raise
    assert index(db).indexed == 0                              # nothing new -> nothing reindexed
    (root / "notes.txt").write_text("completely different text about gardening")
    os.utime(root / "notes.txt", (time.time() + 9, time.time() + 9))
    scan(db, root)
    assert index(db).indexed == 1
    assert db.search_content("gardening")[1] == 1 and db.search_content("forecast")[1] == 1
    (root / "lease.pdf").unlink()
    scan(db, root)
    index(db)
    assert db.search_content("lease")[1] == 0                  # deleted file no longer searchable


def test_size_limit_respected(db, tmp_path):
    root = tmp_path / "d"
    put(root, "big.txt", "word " * 400_000)                    # ~2 MB
    put(root, "small.txt", "word")
    scan(db, root)
    assert ContentIndexer(db).run(1024 * 1024, threading.Event()).indexed == 1


# ---------------------------------------------------------------- inspector
def test_sha256_matches_hashlib_and_cancels(tmp_path):
    p = tmp_path / "f.bin"
    data = os.urandom(3_500_000)
    p.write_bytes(data)
    seen = []
    assert sha256_file(str(p), None, lambda d, t: seen.append((d, t))) == hashlib.sha256(data).hexdigest()
    assert seen[-1] == (len(data), len(data))
    ev = threading.Event()
    ev.set()
    assert sha256_file(str(p), ev) is None


def test_metadata_image_and_pdf(tmp_path):
    from PIL import Image
    img = tmp_path / "a.png"
    Image.new("RGB", (64, 48), "red").save(img)
    assert ("Dimensions", "64 × 48 px") in read_metadata(str(img), "png")
    jpg = tmp_path / "b.jpg"
    im = Image.new("RGB", (10, 10))
    ex = Image.Exif()
    ex[0x010F], ex[0x0110] = "Acme", "Cam 1"
    im.save(jpg, exif=ex)
    rows = dict(read_metadata(str(jpg), "jpg"))
    assert rows["Camera"] == "Acme Cam 1"
    make_pdf(tmp_path / "p.pdf", "hi", pages=3)
    assert ("Pages", "3") in read_metadata(str(tmp_path / "p.pdf"), "pdf")
    assert read_metadata(str(tmp_path / "missing.png"), "png") == []                  # never raises


def test_upgrade_from_phase2_database(tmp_path):
    import sqlite3
    from app.database.database import MIGRATIONS
    p = tmp_path / "old.db"
    c = sqlite3.connect(p)
    c.executescript(MIGRATIONS[0])
    c.execute("PRAGMA user_version=1")
    c.execute("INSERT INTO files(path,folder,name,ext,size,created,modified,category,last_seen_scan) "
              "VALUES ('/x/a.txt','/x','a.txt','txt',5,1,1,'documents',1)")
    c.commit()
    c.close()
    d = Database(p)
    assert d.stats()["count"] == 1 and d.duplicate_summary()["groups"] == 0 and d.fts_available


# ---------------------------------------------------------------- regressions from real-world use
def test_classify_windows_attributes():
    from app.core.scanner import classify_attributes as c
    assert c(0) == "normal"
    assert c(0x400, 0xA000000C) == "skip"                  # symlink
    assert c(0x400, 0xA0000003) == "skip"                  # junction
    assert c(0x400, 0x9000001A) == "normal"                # cloud-provider reparse point: a normal file
    assert c(0x400 | 0x400000, 0x9000001A) == "cloud"      # OneDrive online-only (recall on data access)
    assert c(0x1000) == "cloud"                            # offline attribute
    assert c(0x4) == "skip"                                # system


def test_cloud_only_files_are_listed_but_never_read(db):
    row = lambda n, cloud: (f"/x/{n}", "/x", n, "mp4", 5000, 1.0, 2.0, "videos", cloud)
    db.upsert_batch([row("a.mp4", 0), row("b.mp4", 1), row("c.mp4", 1)], 1)
    assert db.stats()["count"] == 3 and db.cloud_only_count() == 2
    assert db.duplicate_size_candidates() == []            # only one readable file of that size
    assert db.files_with_size(5000)[0].name == "a.mp4"
    assert db.query_files(limit=10)[0].kind.endswith("online-only") or db.query_files(sort="name", desc=False)[0].kind
    db.upsert_batch([row("a.mp4", 0), row("b.mp4", 0), row("c.mp4", 1)], 2)    # b was downloaded since
    assert db.cloud_only_count() == 1


def test_missing_pypdf_is_reported_and_retried(db, tmp_path, monkeypatch):
    root = tmp_path / "d"
    make_pdf(root / "a.pdf", "invoice for roof repair")
    put(root, "t.txt", "plain text works without extra packages")
    scan(db, root)
    monkeypatch.setitem(sys.modules, "pypdf", None)         # simulate: package not installed
    r = index(db)
    assert r.indexed == 1 and r.missing == {"pypdf": 1} and "pip install" in r.summary
    assert db.missing_dep_counts() == {"pypdf": 1}
    assert db.search_content("roof")[1] == 0 and db.search_content("plain")[1] == 1
    assert index(db).indexed == 0                           # no endless retry while it's still missing
    monkeypatch.delitem(sys.modules, "pypdf")               # "pip install pypdf"
    r2 = index(db)
    assert r2.indexed == 1 and not r2.missing and db.missing_dep_counts() == {}
    assert db.search_content("roof")[1] == 1


def test_detection_summaries_explain_themselves(db, tmp_path):
    root = tmp_path / "d"
    put(root, "a.bin", b"1" * 100)
    put(root, "b.bin", b"2" * 101)
    scan(db, root)
    assert "same size" in detect(db).summary                # nothing could possibly match
    put(root, "c.bin", b"3" * 100)
    scan(db, root)
    r = detect(db)
    assert r.candidates == 2 and "compared by content" in r.summary


def test_dependency_report():
    from app.core import dependencies
    names = {c.pip_name for c in dependencies.COMPONENTS}
    assert {"send2trash", "pypdf", "Pillow"} <= names
    assert dependencies.install_hint(dependencies.COMPONENTS[:1]) == "python -m pip install send2trash"


def test_recycle_bin_availability_flag(monkeypatch):
    assert file_operations.recycle_bin_available() is True   # installed in the test env
    monkeypatch.setitem(sys.modules, "send2trash", None)
    assert file_operations.recycle_bin_available() is False

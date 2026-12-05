import errno
import os
import sys
import threading
import time
import types

import pytest

from app.core import bulk_rename as br
from app.core import operations as ops
from app.core.categorizer import Category
from app.core.operations import OpItem, plan_transfer, run_items, undo_batch
from app.core.organizer import plan_organize
from app.core.scanner import ScanOptions, Scanner
from app.database.database import Database


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "t.db")


def put(root, rel, data="x", age=3600):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data if isinstance(data, bytes) else data.encode())
    t = time.time() - age
    os.utime(p, (t, t))
    return p


def scan(db, root):
    Scanner(db).scan(str(root), ScanOptions([]), threading.Event())


def run(db, items, kind="organize", cancel=None, on_conflict="keep_both"):
    return run_items(db, kind, "test", items, cancel or threading.Event(), None, on_conflict)


def item(p, dst, kind="move", cat=None):
    st = os.stat(p)
    return OpItem(kind, str(p), str(dst), st.st_size, st.st_mtime, cat)


# ------------------------------------------------------------------ primitives
def test_safe_move_never_overwrites(tmp_path):
    a, b = put(tmp_path, "a.txt", "AAA"), put(tmp_path, "b.txt", "BBB")
    with pytest.raises(FileExistsError):
        ops.safe_move(str(a), str(b))
    assert a.read_text() == "AAA" and b.read_text() == "BBB"
    ops.safe_move(str(a), str(tmp_path / "c.txt"))
    assert not a.exists() and (tmp_path / "c.txt").read_text() == "AAA"


def test_safe_copy_is_exclusive_and_keeps_mtime(tmp_path):
    a, b = put(tmp_path, "a.txt", "AAA", age=5000), put(tmp_path, "b.txt", "BBB")
    with pytest.raises(FileExistsError):
        ops.safe_copy(str(a), str(b))
    assert b.read_text() == "BBB"                                   # existing file untouched
    ops.safe_copy(str(a), str(tmp_path / "c.txt"))
    assert abs(os.stat(tmp_path / "c.txt").st_mtime - os.stat(a).st_mtime) < 0.01


def test_cross_volume_move_falls_back_to_verified_copy(tmp_path, monkeypatch):
    a = put(tmp_path, "a.bin", b"1234567890")
    monkeypatch.setattr(os, "link", lambda *x: (_ for _ in ()).throw(OSError(errno.EPERM, "no links")))
    monkeypatch.setattr(os, "rename", lambda *x: (_ for _ in ()).throw(OSError(errno.EXDEV, "cross-device")))
    ops.safe_move(str(a), str(tmp_path / "moved.bin"))
    assert not a.exists() and (tmp_path / "moved.bin").read_bytes() == b"1234567890"


def test_unique_name(tmp_path):
    put(tmp_path, "a.txt")
    put(tmp_path, "a (2).txt")
    assert os.path.basename(ops.unique_name(str(tmp_path / "a.txt"))) == "a (3).txt"
    assert os.path.basename(ops.unique_name(str(tmp_path / "a.txt"), suffix_label="restored")) == "a (restored).txt"
    taken = {os.path.normcase(str(tmp_path / 'z (2).txt'))}
    assert os.path.basename(ops.unique_name(str(tmp_path / 'z.txt'), taken)) == 'z (3).txt'


# ------------------------------------------------------------------ batches
def test_run_items_moves_syncs_index_and_logs(db, tmp_path):
    root = tmp_path / "dl"
    a = put(root, "report.pdf", "pdf")
    put(root, "pic.png", "png")
    scan(db, root)
    fid = db.file_by_path(str(a)).id
    r = run(db, [item(a, root / "Documents" / "report.pdf", cat="documents")])
    assert (r.done, r.failed) == (1, []) and (root / "Documents/report.pdf").exists() and not a.exists()
    moved = db.file_by_path(str(root / "Documents/report.pdf"))
    assert moved.id == fid and moved.folder == str(root / "Documents")          # same record, new path
    assert db.file_by_path(str(a)) is None
    kinds = [o.kind for o in db.batch_ops(r.batch_id)]
    assert kinds == ["mkdir", "move"]                                           # created folder is logged for undo


def test_never_overwrites_a_file_that_appeared_after_preview(db, tmp_path):
    root = tmp_path / "dl"
    a = put(root, "a.txt", "NEW")
    it = item(a, root / "Docs" / "a.txt")
    put(root, "Docs/a.txt", "PRECIOUS")                        # appears between preview and execution
    r = run(db, [it])
    assert (root / "Docs/a.txt").read_text() == "PRECIOUS"
    assert (root / "Docs/a (2).txt").read_text() == "NEW" and r.done == 1
    b = put(root, "b.txt", "NEW2")
    it2 = item(b, root / "Docs" / "b.txt")
    put(root, "Docs/b.txt", "PRECIOUS2")
    r2 = run(db, [it2], on_conflict="skip")
    assert r2.skipped == 1 and b.exists() and (root / "Docs/b.txt").read_text() == "PRECIOUS2"


def test_file_changed_after_preview_is_left_alone(db, tmp_path):
    root = tmp_path / "dl"
    a = put(root, "a.txt", "one")
    it = item(a, root / "X" / "a.txt")
    a.write_text("changed content")                           # edited after the preview was built
    r = run(db, [it])
    assert r.done == 0 and len(r.failed) == 1 and a.exists() and not (root / "X").exists()
    assert r.batch_id is None and db.recent_batches() == []   # nothing happened, nothing recorded


def test_cancel_keeps_log_so_partial_work_is_undoable(db, tmp_path):
    root = tmp_path / "dl"
    files = [put(root, f"f{i}.txt", str(i)) for i in range(4)]
    its = [item(f, root / "D" / f.name) for f in files]
    ev = threading.Event()
    calls = []

    def progress(i, n, text):
        calls.append(i)
        if i == 2:
            ev.set()                                           # cancel while processing the second file
    r = run_items(db, "organize", "t", its, ev, progress)
    assert r.cancelled and 0 < r.done < 4                      # stops before the next file; finished ones are kept
    assert len(db.batch_ops(r.batch_id)) >= r.done             # ...and every finished step is in the log
    undo_batch(db, r.batch_id, threading.Event())
    assert all(f.exists() for f in files) and not (root / "D").exists()


def test_undo_round_trip_restores_everything_and_removes_created_folders(db, tmp_path):
    root = tmp_path / "dl"
    a, b = put(root, "a.pdf", "A"), put(root, "b.png", "B")
    scan(db, root)
    r = run(db, [item(a, root / "Documents/a.pdf"), item(b, root / "Images/b.png")])
    assert r.done == 2
    u = undo_batch(db, r.batch_id, threading.Event())
    assert u.restored == 2 and not u.failed
    assert a.read_text() == "A" and b.read_text() == "B"
    assert not (root / "Documents").exists() and not (root / "Images").exists()
    assert db.file_by_path(str(a)) is not None                 # index points home again
    assert db.get_batch(r.batch_id).undone is True


def test_undo_refuses_modified_files_and_never_clobbers(db, tmp_path):
    root = tmp_path / "dl"
    a, b = put(root, "a.txt", "A"), put(root, "b.txt", "B")
    r = run(db, [item(a, root / "D/a.txt"), item(b, root / "D/b.txt")])
    (root / "D/a.txt").write_text("edited since")              # user edited the moved file
    put(root, "b.txt", "SOMETHING ELSE")                       # and something new took b's original spot
    u = undo_batch(db, r.batch_id, threading.Event())
    assert len(u.failed) == 1 and "modified" in u.failed[0][1]
    assert (root / "D/a.txt").read_text() == "edited since" and not a.exists()
    assert (root / "b.txt").read_text() == "SOMETHING ELSE"    # untouched
    assert (root / "b (restored).txt").read_text() == "B" and u.notes
    assert db.get_batch(r.batch_id).undone is False            # partial: stays visible


def test_copy_and_undo(db, tmp_path, monkeypatch):
    root = tmp_path / "dl"
    a = put(root, "a.txt", "A")
    scan(db, root)
    r = run(db, [item(a, root / "Backup/a.txt", kind="copy")], kind="copy")
    assert a.exists() and (root / "Backup/a.txt").exists() and db.file_by_path(str(root / "Backup/a.txt"))
    monkeypatch.setitem(sys.modules, "send2trash", types.SimpleNamespace(send2trash=os.remove))
    u = undo_batch(db, r.batch_id, threading.Event())
    assert u.restored == 1 and a.exists() and not (root / "Backup/a.txt").exists()
    assert db.file_by_path(str(root / "Backup/a.txt")) is None


def test_manual_category_survives_rescan_and_can_be_reset(db, tmp_path):
    root = tmp_path / "dl"
    a = put(root, "notes.txt", "hello")
    scan(db, root)
    rec = db.file_by_path(str(a))
    assert rec.category == Category.DOCUMENTS
    r = ops.categorize_files(db, [rec.id], "code")
    assert r.done == 1 and db.file_by_path(str(a)).category == Category.CODE
    a.write_text("hello world, changed")                       # changed file -> rescan rewrites the row
    os.utime(a, (time.time() + 9, time.time() + 9))
    scan(db, root)
    assert db.file_by_path(str(a)).category == Category.CODE   # the user's choice survived
    assert db.manual_categories([str(a)]) == {str(a).lower(): "code"}
    undo_batch(db, r.batch_id, threading.Event())
    assert db.file_by_path(str(a)).category == Category.DOCUMENTS
    ops.categorize_files(db, [rec.id], "code")
    ops.categorize_files(db, [rec.id], None)                   # reset to automatic
    assert db.file_by_path(str(a)).category == Category.DOCUMENTS and db.manual_categories([str(a)]) == {}


def test_trash_files_is_logged_but_not_undoable(db, tmp_path, monkeypatch):
    root = tmp_path / "dl"
    a = put(root, "a.txt", "A")
    scan(db, root)
    monkeypatch.setitem(sys.modules, "send2trash", types.SimpleNamespace(send2trash=os.remove))
    r = ops.trash_files(db, [db.file_by_path(str(a))], threading.Event())
    assert r.done == 1 and not r.undoable and not a.exists() and db.stats()["count"] == 0
    assert db.get_batch(r.batch_id).undoable is False


# ------------------------------------------------------------------ organizer planning
def test_plan_organize_proposes_without_touching_disk(tmp_path):
    root = tmp_path / "Downloads"
    for n in ("report.pdf", "photo.JPG", "movie.mkv", "song.mp3", "bundle.zip", "setup.exe", "main.py", "mystery.xyz"):
        put(root, n)
    put(root, "partial.crdownload"), put(root, "~$lock.docx"), put(root, "fresh.pdf", age=5)
    (root / "SomeFolder").mkdir()
    before = sorted(os.listdir(root))
    plan = plan_organize(str(root))
    assert sorted(os.listdir(root)) == before                   # a plan never changes anything
    dest = {r.name: r.folder_name for r in plan.rows}
    assert dest == {"report.pdf": "Documents", "photo.JPG": "Images", "movie.mkv": "Videos", "song.mp3": "Audio",
                    "bundle.zip": "Archives", "setup.exe": "Installers", "main.py": "Other", "mystery.xyz": "Other"}
    assert plan.subfolders == 1                                # "SomeFolder" was seen but not searched
    reasons = dict(plan.ignored)
    assert {"partial.crdownload", "~$lock.docx", "fresh.pdf"} <= set(reasons) and "SomeFolder" not in reasons


def test_plan_organize_conflicts_and_settings(tmp_path):
    root = tmp_path / "Downloads"
    put(root, "a.pdf"), put(root, "Documents/a.pdf", "old"), put(root, "b.png")
    (root / "Images").write_text("a FILE blocking the folder name")
    p = plan_organize(str(root), conflict_behavior="keep_both")
    by = {r.name: r for r in p.rows}
    assert by["a.pdf"].status == "rename" and by["a.pdf"].dst.endswith("a (2).pdf")
    assert by["b.png"].status == "blocked" and not by["b.png"].approvable
    assert plan_organize(str(root), conflict_behavior="skip").rows[0].status == "skip"
    custom = plan_organize(str(root), {"documents": "Papers", "images": "../evil"})
    names = {r.name: r.folder_name for r in custom.rows}
    assert names["a.pdf"] == "Papers" and names["b.png"] == "evil"      # path tricks are stripped to a folder name


def test_organizer_uses_manual_category(tmp_path):
    root = tmp_path / "Downloads"
    p = put(root, "script.py")
    plan = plan_organize(str(root), manual_categories={str(p).lower(): "documents"})
    assert plan.rows[0].folder_name == "Documents"


def test_organize_end_to_end_with_undo(db, tmp_path):
    root = tmp_path / "Downloads"
    for n in ("a.pdf", "b.png", "c.mp3"):
        put(root, n, n)
    scan(db, root)
    plan = plan_organize(str(root))
    r = run(db, [row.to_item() for row in plan.rows])
    assert r.done == 3 and sorted(os.listdir(root)) == ["Audio", "Documents", "Images"]
    assert db.file_by_path(str(root / "Documents/a.pdf")) and db.recent_batches()[0].undoable
    undo_batch(db, r.batch_id, threading.Event())
    assert sorted(os.listdir(root)) == ["a.pdf", "b.png", "c.mp3"]


# ------------------------------------------------------------------ bulk move/copy planning
def test_plan_transfer(db, tmp_path):
    root = tmp_path / "src"
    a, b = put(root, "a.txt"), put(root, "b.txt")
    dest = tmp_path / "dest"
    put(dest, "a.txt", "existing")
    scan(db, root)
    files = db.query_files(sort="name", desc=False)
    p = plan_transfer(files, str(dest), "move", "keep_both")
    assert [os.path.basename(i.dst) for i in p.items] == ["a (2).txt", "b.txt"] and p.renamed == 1
    assert [s[0] for s in plan_transfer(files, str(dest), "move", "skip").skipped] == ["a.txt"]
    same = plan_transfer(files, str(root), "move")
    assert len(same.skipped) == 2 and not same.items            # moving into its own folder does nothing
    assert len(plan_transfer(files, str(root), "copy").items) == 2   # but copying makes "(2)" duplicates


# ------------------------------------------------------------------ bulk rename
def names(plan):
    return [r.new for r in plan.rows]


NOEXIST = lambda p: False
TWO = [("/d/IMG 1.JPG", "IMG 1.JPG"), ("/d/IMG 2.JPG", "IMG 2.JPG")]


def test_rename_rules():
    plan = lambda rules, files=TWO: names(br.plan_renames(files, rules, exists=NOEXIST))
    assert plan(br.RenameRules(find="img", replace="Trip")) == ["Trip 1.JPG", "Trip 2.JPG"]       # case-insensitive find
    assert plan(br.RenameRules(prefix="2026-", case="lower")) == ["2026-img 1.JPG", "2026-img 2.JPG"]  # extension is left alone
    assert plan(br.RenameRules(numbering="replace", start=7, digits=3, prefix="Holiday ")) == ["Holiday 007.JPG", "Holiday 008.JPG"]
    assert plan(br.RenameRules(numbering="append", digits=2)) == ["IMG 1 01.JPG", "IMG 2 02.JPG"]
    assert plan(br.RenameRules(case="upper", prefix="a-")) == ["A-IMG 1.JPG", "A-IMG 2.JPG"]
    assert br.new_name("a.tar.gz", 0, br.RenameRules(suffix="_x")) == "a.tar_x.gz"
    assert br.new_name("a.txt", 0, br.RenameRules(suffix="_x", keep_ext=False)) == "a.txt_x"       # whole name when asked
    assert br.new_name("a.txt", 0, br.RenameRules(find="a", replace="\\1$&")) == "\\1$&.txt"          # no regex surprises
    assert br.new_name("a.txt", 0, br.RenameRules(find="txt", replace="doc")) == "a.txt"          # extension protected by default
    assert br.new_name("a.txt", 0, br.RenameRules(find="txt", replace="doc", keep_ext=False)) == "a.doc"


def test_rename_validation_and_collisions():
    f = [("/d/a.txt", "a.txt"), ("/d/b.txt", "b.txt")]
    # a -> b collides with the existing file b.txt
    swap = br.plan_renames(f, br.RenameRules(find="a", replace="b"), exists=lambda p: p.endswith("b.txt"))
    assert swap.errors and not swap.can_apply
    # a file that exists on disk but is not part of the selection
    blocked = br.plan_renames([("/d/a.txt", "a.txt")], br.RenameRules(find="a", replace="b"), exists=lambda p: p.endswith("b.txt"))
    assert "already exists" in blocked.rows[0].error
    # renaming onto the current name of ANOTHER selected file is refused, even if that file is also being renamed
    twin = br.plan_renames([("/d/p.txt", "p.txt"), ("/d/q.txt", "q.txt")], br.RenameRules(find="q", replace="p"), exists=NOEXIST)
    assert twin.errors == 1 and "another selected file" in twin.rows[1].error
    # two files that would receive the same new name
    dup = br.plan_renames([("/d/x1.txt", "x1.txt"), ("/d/x2.txt", "x2.txt")], br.RenameRules(find="x", replace="y"), exists=NOEXIST)
    assert names(dup) == ["y1.txt", "y2.txt"] and dup.can_apply
    same = br.plan_renames([("/d/a1.txt", "a1.txt"), ("/d/a2.txt", "a2.txt")], br.RenameRules(find="1", replace="2"), exists=NOEXIST)
    assert same.rows[0].new == "a2.txt" and "another selected file" in same.rows[0].error     # a1->a2 hits a2.txt
    # same name in different folders is fine
    ok = br.plan_renames([("/d1/a.txt", "a.txt"), ("/d2/a.txt", "a.txt")], br.RenameRules(prefix="n_"), exists=NOEXIST)
    assert ok.can_apply
    # validation
    for bad, why in (("a:b.txt", "allow"), ("con.txt", "reserved"), ("x.txt.", "dot"), ("n" * 300, "long")):
        assert why in (br.validate_name(bad) or ""), bad
    stripped = br.plan_renames([("/d/a.txt", "a.txt")], br.RenameRules(find="a", replace=""), exists=NOEXIST)
    assert "empty" in stripped.rows[0].error and not stripped.can_apply        # would leave only ".txt"
    assert br.plan_renames([("/d/.env", ".env")], br.RenameRules(prefix=""), exists=NOEXIST).changes == 0
    assert br.validate_name("fine name (1).txt") is None
    none = br.plan_renames(f, br.RenameRules(), exists=NOEXIST)
    assert none.changes == 0 and not none.can_apply

"""Every operation that changes user files goes through here: no-clobber moves/copies, a persistent log,
and undo. No Qt. Deletion is Recycle Bin only (see file_operations).

Safety rules enforced in this module:
  * an existing file is never overwritten, whatever the caller asks;
  * a file that changed since it was previewed is not touched;
  * every successful step is logged *as it happens*, so even a cancelled or crashed batch can be undone;
  * undo refuses to touch files that were modified after the operation.
"""
from __future__ import annotations

import errno
import logging
import os
import re
import shutil
import sys
import threading
from dataclasses import dataclass, field
from typing import Callable

from app.core.categorizer import categorize
from app.database.database import Database
from app.utils.helpers import format_size

log = logging.getLogger(__name__)
Progress = Callable[[int, int, str], None]
MTIME_TOLERANCE = 0.002


class ChangedSincePreview(OSError):
    pass


def friendly_error(exc: OSError) -> str:
    """Plain-language reason instead of raw OS error text."""
    if isinstance(exc, ChangedSincePreview):
        return str(exc)
    if isinstance(exc, FileNotFoundError):
        return "the file no longer exists"
    if isinstance(exc, PermissionError):
        return "access was denied (the file may be open in another program)"
    if isinstance(exc, FileExistsError):
        return "a file with that name already exists"
    if getattr(exc, "winerror", 0) == 32 or exc.errno == errno.EBUSY:
        return "the file is in use by another program"
    if exc.errno == errno.ENOSPC:
        return "there is not enough free space"
    return exc.strerror or str(exc)


# --------------------------------------------------------------------------- low-level, no-clobber primitives
def unique_name(path: str, taken: set[str] | None = None, suffix_label: str = "") -> str:
    """'a.txt' -> 'a (2).txt' (or 'a (restored).txt') — first name that is free on disk and not in ``taken``."""
    folder, name = os.path.split(path)
    stem, ext = os.path.splitext(name)
    taken = taken or set()
    n = 2
    while True:
        cand = os.path.join(folder, f"{stem} ({suffix_label or n}){ext}")
        if not os.path.lexists(cand) and os.path.normcase(cand) not in taken:
            return cand
        if suffix_label:
            suffix_label, n = "", 2
            continue
        n += 1


def _cross_device(exc: OSError) -> bool:
    return exc.errno == errno.EXDEV or getattr(exc, "winerror", 0) == 17


def safe_copy(src: str, dst: str) -> None:
    """Copy using exclusive creation, so an existing destination can never be overwritten."""
    try:
        with open(src, "rb") as fi, open(dst, "xb") as fo:
            shutil.copyfileobj(fi, fo, 8 * 1024 * 1024)
        shutil.copystat(src, dst)
    except BaseException:
        try:
            if os.path.exists(dst) and os.path.getsize(dst) != os.path.getsize(src):
                os.unlink(dst)                              # remove only a partial file WE created
        except OSError:
            pass
        raise


def safe_move(src: str, dst: str) -> None:
    """Move a file without ever replacing an existing one. Falls back to copy+verify+delete across volumes."""
    if os.path.normcase(src) == os.path.normcase(dst) and src != dst:      # case-only rename on Windows
        tmp = unique_name(src + ".fm-tmp")
        os.rename(src, tmp)
        os.rename(tmp, dst)
        return
    if os.path.lexists(dst):
        raise FileExistsError(f"{os.path.basename(dst)} already exists")
    if sys.platform != "win32":                                            # POSIX rename() would overwrite
        try:
            os.link(src, dst)                                              # atomic and fails if dst exists
        except FileExistsError:
            raise
        except OSError:
            pass                                                           # no hard links here: use rename below
        else:
            os.unlink(src)
            return
    try:
        os.rename(src, dst)                                                # Windows: fails if dst exists
    except OSError as exc:
        if not _cross_device(exc):
            raise
        safe_copy(src, dst)
        if os.path.getsize(dst) != os.path.getsize(src):
            os.unlink(dst)
            raise OSError("copy verification failed; original left in place")
        os.unlink(src)


def missing_dirs(folder: str) -> list[str]:
    """Directories that don't exist yet on the way to ``folder``, outermost first."""
    out = []
    cur = os.path.abspath(folder)
    while cur and not os.path.isdir(cur):
        out.append(cur)
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return out[::-1]


# --------------------------------------------------------------------------- batches
@dataclass
class OpItem:
    kind: str                    # move | copy | rename
    src: str
    dst: str                     # final destination path, already de-conflicted at preview time
    size: int = 0                # expected size/mtime; checked again at execution (0 = skip the check)
    mtime: float = 0.0
    category: str | None = None  # category to store for the moved file (ignored for manual categories)


@dataclass
class OpResult:
    kind: str = "move"
    title: str = ""
    batch_id: int | None = None
    done: int = 0
    skipped: int = 0
    failed: list[tuple[str, str]] = field(default_factory=list)
    cancelled: bool = False
    bytes: int = 0
    undoable: bool = True
    ok: bool = True

    @property
    def summary(self) -> str:
        verb = {"move": "Moved", "organize": "Organized", "copy": "Copied", "rename": "Renamed",
                "categorize": "Updated the category of", "trash": "Moved to the Recycle Bin:"}.get(self.kind, "Processed")
        s = f"{verb} {self.done:,} file{'s' if self.done != 1 else ''}"
        if self.bytes and self.kind in ("trash",):
            s += f"  ·  {format_size(self.bytes)} freed"
        if self.skipped:
            s += f"  ·  {self.skipped:,} skipped"
        if self.failed:
            s += f"  ·  {len(self.failed):,} failed"
        if self.cancelled:
            s += "  ·  stopped early (completed steps can be undone)"
        elif self.undoable and self.done:
            s += "  ·  undo is available on the Organizer page"
        return s


def run_items(db: Database, kind: str, title: str, items: list[OpItem], cancel: threading.Event,
              progress: Progress | None = None, on_conflict: str = "keep_both") -> OpResult:
    """Execute approved operations one at a time, logging each success immediately."""
    batch = db.begin_batch(kind, title, True)
    res = OpResult(kind, title, batch)
    created: list[str] = []
    for i, it in enumerate(items, 1):
        if cancel.is_set():
            res.cancelled = True
            break
        if progress:
            progress(i, len(items), f"{'Copying' if it.kind == 'copy' else 'Moving'} · {os.path.basename(it.src)}")
        try:
            st = os.stat(it.src)
            if it.mtime and (st.st_size != it.size or abs(st.st_mtime - it.mtime) > MTIME_TOLERANCE):
                raise ChangedSincePreview("the file changed after it was previewed")
            dst = it.dst
            for d in missing_dirs(os.path.dirname(dst)):
                os.mkdir(d)
                created.append(d)
                db.log_op(batch, "mkdir", d, d)
            if os.path.lexists(dst):                       # something appeared at the target since the preview
                if on_conflict == "skip":
                    res.skipped += 1
                    continue
                dst = unique_name(dst)
            if it.kind == "copy":
                safe_copy(it.src, dst)
            else:
                safe_move(it.src, dst)
            new_mtime = os.stat(dst).st_mtime
            db.log_op(batch, it.kind, it.src, dst, st.st_size, new_mtime)
            if it.kind == "copy":
                db.index_file(dst)
            else:
                db.relocate_file(it.src, dst, it.category or categorize(dst).value)
            res.done += 1
            res.bytes += st.st_size
        except OSError as exc:
            log.warning("%s failed for %s: %s", it.kind, it.src, exc)
            res.failed.append((it.src, friendly_error(exc)))
    if res.done == 0:                                      # nothing happened: leave no trace
        for d in reversed(created):
            try:
                os.rmdir(d)
            except OSError:
                pass
        db.delete_batch(batch)
        res.batch_id = None
    else:
        db.finish_batch(batch, res.done)
    return res


def categorize_files(db: Database, ids: list[int], category: str | None) -> OpResult:
    """Set (or, with ``category=None``, reset to automatic) the category of indexed files. Undoable."""
    batch = db.begin_batch("categorize", "Changed category", True)
    res = OpResult("categorize", "Changed category", batch)
    for fid in ids:
        rec = db.get_file(fid)
        state = db.category_state(fid)
        if rec is None or state is None:
            continue
        new, manual = (category, True) if category else (categorize(rec.name).value, False)
        if (new, int(manual)) == (state[0], state[1]):
            res.skipped += 1
            continue
        db.log_op(batch, "category", rec.path, new, note=f"{state[0]}|{state[1]}")
        db.set_category(fid, new, manual)
        res.done += 1
    if res.done:
        db.finish_batch(batch, res.done, f"Changed category of {res.done} files")
    else:
        db.delete_batch(batch)
        res.batch_id = None
    return res


def trash_files(db: Database, files, cancel: threading.Event, progress: Progress | None = None) -> OpResult:
    """Recycle-Bin deletion with a history entry (not undoable here: restore from the Recycle Bin)."""
    from app.core.file_operations import move_to_recycle_bin
    r = move_to_recycle_bin(list(files), db, cancel, progress)
    res = OpResult("trash", "Moved files to the Recycle Bin", None, len(r.moved), 0,
                   [(f.path, why) for f, why in r.failed], r.cancelled, r.bytes, False)
    if r.moved:
        b = db.begin_batch("trash", f"Moved {len(r.moved)} files to the Recycle Bin", False)
        for f in r.moved:
            db.log_op(b, "trash", f.path, "", f.size, 0.0)
        db.finish_batch(b, len(r.moved))
        res.batch_id = b
    return res


# --------------------------------------------------------------------------- undo
@dataclass
class UndoResult:
    restored: int = 0
    failed: list[tuple[str, str]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    ok: bool = True

    @property
    def summary(self) -> str:
        s = f"Undid {self.restored:,} change{'s' if self.restored != 1 else ''}"
        if self.failed:
            s += f"  ·  {len(self.failed):,} could not be undone (files changed or are missing)"
        if self.notes:
            s += f"  ·  {len(self.notes)} note{'s' if len(self.notes) != 1 else ''}"
        return s


def _unchanged(path: str, size: int, mtime: float) -> bool:
    try:
        st = os.stat(path)
    except OSError:
        return False
    return st.st_size == size and abs(st.st_mtime - mtime) <= MTIME_TOLERANCE


def undo_batch(db: Database, batch_id: int, cancel: threading.Event, progress: Progress | None = None) -> UndoResult:
    """Reverse a batch, newest step first. Only files still exactly as FileMind left them are touched."""
    res = UndoResult()
    ops = db.batch_ops(batch_id, "done")[::-1]
    for i, op in enumerate(ops, 1):
        if cancel.is_set():
            break
        if progress:
            progress(i, len(ops), f"Undoing · {os.path.basename(op.src) or op.src}")
        try:
            if op.kind in ("move", "rename"):
                if not os.path.lexists(op.dst):
                    raise OSError("the file is no longer at its new location")
                if not _unchanged(op.dst, op.size, op.mtime):
                    raise OSError("the file was modified after it was moved")
                target = op.src
                if os.path.lexists(target):
                    target = unique_name(target, suffix_label="restored")
                    res.notes.append(f"{os.path.basename(op.src)} was restored as {os.path.basename(target)}")
                os.makedirs(os.path.dirname(target), exist_ok=True)
                safe_move(op.dst, target)
                db.relocate_file(op.dst, target, categorize(target).value)
            elif op.kind == "copy":
                if os.path.lexists(op.dst):
                    if not _unchanged(op.dst, op.size, op.mtime):
                        raise OSError("the copy was modified after it was made")
                    from app.core.file_operations import RecycleBinUnavailable, move_to_recycle_bin  # noqa: F401
                    try:
                        from send2trash import send2trash
                    except ImportError as exc:
                        raise OSError("the send2trash package is needed to remove the copy safely") from exc
                    send2trash(op.dst)
                db.forget_path(op.dst)
            elif op.kind == "mkdir":
                try:
                    os.rmdir(op.dst)                       # only succeeds if empty
                except OSError:
                    res.notes.append(f"{op.dst} was left in place because it is not empty")
            elif op.kind == "category":
                old_cat, old_manual = op.note.split("|")
                db.set_category_by_path(op.src, old_cat, bool(int(old_manual)))
            else:
                continue
            db.mark_op(op.id, "undone")
            if op.kind != "mkdir":
                res.restored += 1
        except OSError as exc:
            res.failed.append((op.src, friendly_error(exc)))
    if not db.batch_ops(batch_id, "done") or not any(o.kind != "mkdir" for o in db.batch_ops(batch_id, "done")):
        db.mark_batch_undone(batch_id)
    return res


# --------------------------------------------------------------------------- planning helpers
@dataclass
class TransferPlan:
    items: list[OpItem] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    renamed: int = 0


def plan_transfer(files, dest_dir: str, kind: str, conflict_behavior: str = "keep_both") -> TransferPlan:
    """Plan a bulk move/copy of indexed files into ``dest_dir``. Existing names are never overwritten."""
    plan, taken = TransferPlan(), set()
    for f in files:
        dst = os.path.join(dest_dir, f.name)
        same_folder = os.path.normcase(os.path.dirname(f.path)) == os.path.normcase(os.path.abspath(dest_dir))
        if same_folder and kind == "move":
            plan.skipped.append((f.name, "already in that folder"))
            continue
        if os.path.lexists(dst) or os.path.normcase(dst) in taken:
            if conflict_behavior == "skip":
                plan.skipped.append((f.name, "a file with this name already exists there"))
                continue
            dst = unique_name(dst, taken)
            plan.renamed += 1
        taken.add(os.path.normcase(dst))
        plan.items.append(OpItem(kind, f.path, dst, f.size, f.modified.timestamp(), None))
    return plan


_SAFE_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_folder_name(name: str, default: str) -> str:
    name = _SAFE_NAME.sub("", (name or "").strip()).strip(". ")
    return name if name and name not in (".", "..") else default

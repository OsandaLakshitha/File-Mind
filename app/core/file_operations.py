"""Filesystem operations that change user data. Deletion is Recycle Bin only — never permanent."""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from typing import Callable

from app.database.database import Database
from app.database.models import FileRecord
from app.utils.helpers import format_size

log = logging.getLogger(__name__)


class RecycleBinUnavailable(RuntimeError):
    pass


def recycle_bin_available() -> bool:
    try:
        import send2trash  # noqa: F401
        return True
    except ImportError:
        return False


@dataclass
class TrashResult:
    moved: list[FileRecord] = field(default_factory=list)
    failed: list[tuple[FileRecord, str]] = field(default_factory=list)
    cancelled: bool = False
    ok: bool = True

    @property
    def bytes(self) -> int:
        return sum(f.size for f in self.moved)

    @property
    def summary(self) -> str:
        s = f"Moved {len(self.moved):,} file{'s' if len(self.moved) != 1 else ''} to the Recycle Bin  ·  {format_size(self.bytes)} freed"
        if self.failed:
            s += f"  ·  {len(self.failed)} could not be moved"
        return s


def move_to_recycle_bin(files: list[FileRecord], db: Database | None = None,
                        cancel: threading.Event | None = None,
                        progress: Callable[[int, int, str], None] | None = None) -> TrashResult:
    """Send files to the Recycle Bin one at a time so a failure never affects the others.

    If the Recycle Bin can't be used the files are left untouched (no permanent-delete fallback).
    """
    try:
        from send2trash import send2trash
    except ImportError as exc:
        raise RecycleBinUnavailable("The send2trash package is missing, so nothing was moved or deleted. "
                                    "Install it with: python -m pip install send2trash") from exc
    res = TrashResult()
    for i, f in enumerate(files, 1):
        if cancel is not None and cancel.is_set():
            res.cancelled = True
            break
        if progress:
            progress(i, len(files), f"Moving to Recycle Bin · {f.name}")
        try:
            if not os.path.exists(f.path):
                raise FileNotFoundError("file no longer exists")
            send2trash(f.path)
            res.moved.append(f)
        except Exception as exc:
            log.warning("Could not recycle %s: %s", f.path, exc)
            res.failed.append((f, str(exc)))
    if db is not None and res.moved:
        db.delete_files([f.id for f in res.moved])
    return res


def reveal_in_file_manager(path: str) -> None:
    """Open the OS file manager with the file selected (best effort)."""
    try:
        if sys.platform == "win32":
            subprocess.Popen(["explorer", f"/select,{os.path.normpath(path)}"])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", path])
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(path)])
    except OSError as exc:
        log.warning("Cannot open file manager: %s", exc)

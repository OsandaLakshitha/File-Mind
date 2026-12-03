"""Incremental filesystem scanner. Pure Python: no Qt, cancellable, safe by default."""
from __future__ import annotations

import fnmatch
import logging
import ntpath
import os
import sys
import threading
import time
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Callable, Iterable

from app.core.categorizer import Categorizer, default_categorizer
from app.database.database import Database, FileRow

log = logging.getLogger(__name__)

FILE_ATTRIBUTE_SYSTEM = 0x4
FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000      # OneDrive "online-only": reading would download it
IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003               # junctions
IO_REPARSE_TAG_SYMLINK = 0xA000000C
_LINK_TAGS = (IO_REPARSE_TAG_MOUNT_POINT, IO_REPARSE_TAG_SYMLINK)
_CLOUD_BITS = FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_RECALL_ON_OPEN | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS


def classify_attributes(attrs: int, reparse_tag: int = 0) -> str:
    """Decide how to treat a Windows entry: 'skip' (links, system), 'cloud' (online-only) or 'normal'.

    Reparse points are NOT all links: OneDrive/Dropbox files carry the flag too, so only symlinks and
    junctions are skipped. Online-only files are indexed by name/size but never opened.
    """
    if attrs & FILE_ATTRIBUTE_REPARSE_POINT and reparse_tag in _LINK_TAGS:
        return "skip"
    if attrs & FILE_ATTRIBUTE_SYSTEM:
        return "skip"
    return "cloud" if attrs & _CLOUD_BITS else "normal"


class ProtectedPathError(Exception):
    """Raised when the user asks to scan a protected system location."""


@lru_cache(maxsize=1)
def _protected_prefixes() -> tuple[str, ...]:
    if sys.platform == "win32":
        keys = ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "ProgramData")
        return tuple(os.path.normcase(os.path.normpath(os.environ[k])) for k in keys if os.environ.get(k))
    return ("/proc", "/sys", "/dev")


_PROTECTED_NAMES = {"$recycle.bin", "system volume information", "$winreagent", "recovery", "config.msi", "windows.old"}


def is_protected(path: str) -> bool:
    p = os.path.normcase(os.path.normpath(path))
    if any(p == pre or p.startswith(pre + os.sep) for pre in _protected_prefixes()):
        return True
    if sys.platform == "win32":
        return any(part.lower() in _PROTECTED_NAMES for part in p.split(os.sep))
    return False


class ExclusionMatcher:
    """Rules are one per line. A bare name matches any file/folder with that name (wildcards allowed);
    a rule containing a path separator matches that folder and everything below it."""

    def __init__(self, rules: Iterable[str]) -> None:
        self.names: list[str] = []
        self.paths: list[str] = []
        for r in rules:
            r = r.strip()
            if not r or r.startswith("#"):
                continue
            if "/" in r or "\\" in r:
                self.paths.append(os.path.normcase(os.path.normpath(r)))
            else:
                self.names.append(r.lower())

    def excluded(self, name: str, path: str) -> bool:
        n = name.lower()
        if any(fnmatch.fnmatchcase(n, pat) for pat in self.names):
            return True
        p = os.path.normcase(path)
        for rule in self.paths:
            if any(ch in rule for ch in "*?["):
                if fnmatch.fnmatchcase(p, rule):
                    return True
            elif p == rule or p.startswith(rule + os.sep):
                return True
        return False


@dataclass
class ScanOptions:
    exclusions: list[str] = field(default_factory=list)


@dataclass
class ScanProgress:
    files: int
    dirs: int
    errors: int
    current: str


@dataclass
class ScanSummary:
    scan_id: int
    root: str
    status: str = "running"          # completed | cancelled | failed
    seen: int = 0
    dirs: int = 0
    added: int = 0
    updated: int = 0
    removed: int = 0
    skipped: int = 0
    cloud: int = 0
    errors: int = 0
    bytes_seen: int = 0
    elapsed: float = 0.0
    error: str = ""


class Scanner:
    def __init__(self, db: Database, categorizer: Categorizer = default_categorizer, batch_size: int = 400) -> None:
        self.db, self.cat, self.batch_size = db, categorizer, batch_size

    def scan(self, root: str, options: ScanOptions, cancel: threading.Event,
             on_progress: Callable[[ScanProgress], None] | None = None) -> ScanSummary:
        root = os.path.abspath(root)
        if not os.path.isdir(root):
            raise NotADirectoryError(root)
        if is_protected(root):
            raise ProtectedPathError(f"{root} is a protected system location and is never scanned.")

        matcher = ExclusionMatcher(options.exclusions)
        s = ScanSummary(self.db.begin_scan(root), root)
        t0 = time.monotonic()
        batch: list[FileRow] = []

        def flush() -> None:
            if batch:
                a, u = self.db.upsert_batch(batch, s.scan_id)
                s.added += a
                s.updated += u
                batch.clear()

        def report(cur: str) -> None:
            if on_progress:
                on_progress(ScanProgress(s.seen, s.dirs, s.errors, cur))

        try:
            stack = [root]
            while stack and not cancel.is_set():
                d = stack.pop()
                s.dirs += 1
                report(d)
                try:
                    it = os.scandir(d)
                except OSError as exc:            # permission denied, vanished, etc.
                    s.errors += 1
                    log.debug("Cannot read %s: %s", d, exc)
                    continue
                with it:
                    try:
                        for entry in it:
                            if cancel.is_set():
                                break
                            self._handle(entry, d, matcher, stack, batch, s)
                            if len(batch) >= self.batch_size:
                                flush()
                                report(d)
                    except OSError as exc:
                        s.errors += 1
                        log.debug("Error while reading %s: %s", d, exc)
            flush()
            if cancel.is_set():
                s.status = "cancelled"
            else:
                s.removed = self.db.delete_unseen(root, s.scan_id)   # only after a full, uncancelled walk
                s.status = "completed"
        except Exception as exc:                  # never leave a scan marked "running"
            log.exception("Scan failed")
            s.status, s.error = "failed", str(exc)
        s.elapsed = time.monotonic() - t0
        self.db.finish_scan(s.scan_id, s.status, s.seen, s.added, s.updated, s.removed, s.skipped, s.errors)
        report(root)
        return s

    def _handle(self, entry: os.DirEntry, parent: str, matcher: ExclusionMatcher, stack: list[str],
                batch: list[FileRow], s: ScanSummary) -> None:
        try:
            if entry.is_symlink():
                s.skipped += 1
                return
            st = entry.stat(follow_symlinks=False)
            kind = classify_attributes(getattr(st, "st_file_attributes", 0), getattr(st, "st_reparse_tag", 0))
            if kind == "skip":
                s.skipped += 1
                return
            if entry.is_dir(follow_symlinks=False):
                if matcher.excluded(entry.name, entry.path) or is_protected(entry.path):
                    s.skipped += 1
                else:
                    stack.append(entry.path)
                return
            if not entry.is_file(follow_symlinks=False) or matcher.excluded(entry.name, entry.path):
                s.skipped += 1
                return
        except OSError as exc:
            s.errors += 1
            log.debug("Cannot stat %s: %s", entry.path, exc)
            return
        name = entry.name
        ext = ntpath.splitext(name)[1].lstrip(".").lower()
        created = getattr(st, "st_birthtime", st.st_ctime)
        batch.append((entry.path, parent, name, ext, st.st_size, created, st.st_mtime,
                      self.cat.categorize(name).value, 1 if kind == "cloud" else 0))
        s.cloud += kind == "cloud"
        s.seen += 1
        s.bytes_seen += st.st_size

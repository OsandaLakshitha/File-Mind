"""Duplicate detection: group by size, rule out with a quick fingerprint, confirm with SHA-256.

Also builds *removal plans* with every safety check in one place so the UI cannot bypass them.
"""
from __future__ import annotations

import logging
import os
import threading
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Callable

from app.core.inspector import quick_hash, sha256_file
from app.database.database import Database
from app.database.models import DuplicateGroup, FileRecord
from app.utils.helpers import format_size

log = logging.getLogger(__name__)
Progress = Callable[[int, int, str], None]


@dataclass
class DetectResult:
    groups: int = 0
    redundant: int = 0
    recoverable: int = 0
    files_hashed: int = 0
    bytes_hashed: int = 0
    missing: int = 0
    errors: int = 0
    candidates: int = 0       # files that share their size with at least one other file
    cloud_only: int = 0       # online-only files that were deliberately not read
    cancelled: bool = False
    ok: bool = True

    @property
    def summary(self) -> str:
        if self.cancelled:
            return "Duplicate search stopped  ·  hashes computed so far are kept"
        if not self.groups:
            msg = ("No two indexed files have the same size, so none can be identical"
                   if not self.candidates else
                   f"No duplicates found  ·  {self.candidates:,} files with matching sizes were compared by content")
            return msg + self._notes()
        return (f"Found {self.groups:,} duplicate group{'s' if self.groups != 1 else ''}  ·  "
                f"{self.redundant:,} redundant files  ·  {format_size(self.recoverable)} recoverable") + self._notes()

    def _notes(self) -> str:
        n = ""
        if self.cloud_only:
            n += f"  ·  {self.cloud_only:,} online-only files were not downloaded"
        if self.errors or self.missing:
            n += f"  ·  {self.errors + self.missing:,} files could not be read or had changed"
        return n


def unchanged(rec: FileRecord, st: os.stat_result) -> bool:
    return st.st_size == rec.size and abs(st.st_mtime - rec.modified.timestamp()) < 0.002


class DuplicateDetector:
    def __init__(self, db: Database) -> None:
        self.db = db

    def run(self, cancel: threading.Event, progress: Progress | None = None) -> DetectResult:
        res = DetectResult()
        total = res.candidates = self.db.duplicate_candidate_total()
        res.cloud_only = self.db.cloud_only_count()
        done = 0
        for size in self.db.duplicate_size_candidates():
            if cancel.is_set():
                break
            files = self.db.files_with_size(size)
            self._process(files, cancel, res, progress, done, total)
            done += len(files)
            if progress:
                progress(done, total, f"Comparing files · {done:,} of {total:,}")
        res.cancelled = cancel.is_set()
        s = self.db.duplicate_summary()
        res.groups, res.redundant, res.recoverable = s["groups"], s["redundant"], s["recoverable"]
        return res

    def _process(self, files: list[FileRecord], cancel, res: DetectResult, progress, done: int, total: int) -> None:
        live: list[FileRecord] = []
        for f in files:
            try:
                if unchanged(f, os.stat(f.path)):
                    live.append(f)
                else:
                    res.missing += 1
            except OSError:
                res.missing += 1
        if len(live) < 2:
            return
        cached = self.db.valid_hashes([f.id for f in live])
        by_quick: dict[str, list[FileRecord]] = defaultdict(list)
        for f in live:
            try:
                by_quick[quick_hash(f.path, f.size)].append(f)
            except OSError:
                res.errors += 1
        for group in by_quick.values():
            if len(group) < 2:
                continue                                  # unique fingerprint: cannot be a duplicate
            for f in group:
                if cancel.is_set() or f.id in cached:
                    continue
                if progress:
                    progress(done, total, f"Hashing · {f.name}")
                try:
                    def _pct(d: int, t: int, f=f) -> None:
                        if progress and t:
                            progress(done, total, f"Hashing · {f.name} · {d * 100 // t}%")
                    digest = sha256_file(f.path, cancel, _pct)
                    if digest is None:
                        return
                    if not unchanged(f, os.stat(f.path)):  # modified while hashing: don't trust the result
                        res.missing += 1
                        continue
                    self.db.set_hash(f.id, digest)
                    res.files_hashed += 1
                    res.bytes_hashed += f.size
                except OSError as exc:
                    res.errors += 1
                    log.debug("Cannot hash %s: %s", f.path, exc)


# --- removal plans -------------------------------------------------------------------------------
@dataclass
class RemovalGroup:
    keep: list[FileRecord]
    remove: list[FileRecord]
    size: int
    similar: bool = False


@dataclass
class RemovalPlan:
    groups: list[RemovalGroup] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def has_similar(self) -> bool:
        return any(g.similar for g in self.groups)

    @property
    def files(self) -> list[FileRecord]:
        return [f for g in self.groups for f in g.remove]

    @property
    def count(self) -> int:
        return len(self.files)

    @property
    def bytes(self) -> int:
        return sum(f.size for f in self.files)


def build_removal_plan(selections: list[tuple[DuplicateGroup, set[int]]]) -> RemovalPlan:
    """Turn "files the user ticked" into a verified plan.

    Rules (enforced here, not just in the UI):
      * at least one copy per group must remain,
      * every file in the plan, and every copy that stays, must still exist unmodified on disk,
      * anything failing a check is dropped from the plan and explained in ``problems``.
    """
    plan = RemovalPlan()

    def ok(f: FileRecord) -> bool:
        try:
            return unchanged(f, os.stat(f.path))
        except OSError:
            return False

    for group, chosen in selections:
        marked = [f for f in group.files if f.id in chosen]
        keep = [f for f in group.files if f.id not in chosen]
        if not marked:
            continue
        if not keep:
            plan.problems.append(f"“{group.files[0].name}”: every copy was selected, so the group was skipped.")
            continue
        verified_keep = [f for f in keep if ok(f)]
        if not verified_keep:
            plan.problems.append(f"“{group.files[0].name}”: the copy that should stay is missing or changed; skipped.")
            continue
        remove = []
        for f in marked:
            if ok(f):
                remove.append(f)
            else:
                plan.problems.append(f"“{f.name}” changed or disappeared since it was hashed; left alone.")
        if remove:
            plan.groups.append(RemovalGroup(verified_keep, remove, group.size, group.similar))
    return plan


def hash_file_cached(db: Database, rec: FileRecord, cancel: threading.Event,
                     progress: Callable[[int, int], None] | None = None) -> str | None:
    """SHA-256 for the inspector; also feeds the duplicate cache when the file is unchanged."""
    digest = sha256_file(rec.path, cancel, progress)
    if digest is not None and unchanged(rec, os.stat(rec.path)):
        db.set_hash(rec.id, digest)
    return digest

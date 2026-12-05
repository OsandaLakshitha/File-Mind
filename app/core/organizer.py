"""Smart Downloads organizer: turns a folder listing into a *proposal*. Nothing here touches the disk."""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field

from app.core.categorizer import Category, categorize
from app.core.operations import OpItem, safe_folder_name, unique_name
from app.core.scanner import ProtectedPathError, is_protected
from app.utils.config import DEFAULT_DESTINATIONS

log = logging.getLogger(__name__)

IN_PROGRESS_EXTS = {"crdownload", "part", "partial", "download", "opdownload", "tmp", "temp", "!ut"}
IGNORED_NAMES = {"desktop.ini", "thumbs.db", ".ds_store"}
RECENT_SECONDS = 60          # a file touched this recently may still be downloading
ATTR_HIDDEN, ATTR_SYSTEM, ATTR_REPARSE = 0x2, 0x4, 0x400


def destination_key(category: Category) -> str:
    if category == Category.APPLICATIONS:
        return "installers"
    return category.value if category.value in ("documents", "images", "videos", "audio", "archives") else "other"


@dataclass
class OrganizeRow:
    name: str
    src: str
    size: int
    mtime: float
    category: Category
    folder_name: str
    dst: str                 # final path (already de-conflicted for "rename")
    status: str              # ready | rename | skip | blocked
    note: str = ""

    @property
    def approvable(self) -> bool:
        return self.status in ("ready", "rename")

    def to_item(self) -> OpItem:
        return OpItem("move", self.src, self.dst, self.size, self.mtime, self.category.value)


@dataclass
class OrganizePlan:
    folder: str
    rows: list[OrganizeRow] = field(default_factory=list)
    ignored: list[tuple[str, str]] = field(default_factory=list)
    subfolders: int = 0          # not searched: the organizer only sorts loose files at the top level


def plan_organize(folder: str, destinations: dict[str, str] | None = None, conflict_behavior: str = "keep_both",
                  manual_categories: dict[str, str] | None = None, now: float | None = None) -> OrganizePlan:
    """List the top level of ``folder`` and propose a destination subfolder for each file."""
    folder = os.path.abspath(folder)
    if os.path.dirname(folder) == folder:
        raise ProtectedPathError("Choose a folder, not a whole drive.")
    if is_protected(folder):
        raise ProtectedPathError(f"{folder} is a protected system location and is never reorganized.")
    dests = {**DEFAULT_DESTINATIONS, **(destinations or {})}
    manual = manual_categories or {}
    now = time.time() if now is None else now
    plan = OrganizePlan(folder)
    taken: set[str] = set()
    with os.scandir(folder) as it:
        entries = sorted(it, key=lambda e: e.name.lower())
    for e in entries:
        try:
            if e.is_symlink():
                continue
            if e.is_dir(follow_symlinks=False):
                plan.subfolders += 1                               # only loose files; never folders or links
                continue
            st = e.stat(follow_symlinks=False)
        except OSError as exc:
            plan.ignored.append((e.name, f"cannot read ({exc.strerror or exc})"))
            continue
        attrs = getattr(st, "st_file_attributes", 0)
        ext = os.path.splitext(e.name)[1].lstrip(".").lower()
        if attrs & (ATTR_SYSTEM | ATTR_REPARSE) or e.name.lower() in IGNORED_NAMES:
            plan.ignored.append((e.name, "system or link"))
            continue
        if ext in IN_PROGRESS_EXTS or e.name.startswith("~$"):
            plan.ignored.append((e.name, "looks like an unfinished download or temp file"))
            continue
        if now - st.st_mtime < RECENT_SECONDS:
            plan.ignored.append((e.name, "modified a moment ago — it may still be downloading"))
            continue
        cat = Category(manual[e.path.lower()]) if e.path.lower() in manual else categorize(e.name)
        key = destination_key(cat)
        folder_name = safe_folder_name(dests.get(key, ""), DEFAULT_DESTINATIONS[key])
        dest_dir = os.path.join(folder, folder_name)
        dst = os.path.join(dest_dir, e.name)
        row = OrganizeRow(e.name, e.path, st.st_size, st.st_mtime, cat, folder_name, dst, "ready")
        if os.path.lexists(dest_dir) and not os.path.isdir(dest_dir):
            row.status, row.note = "blocked", f"A file named “{folder_name}” is in the way of the destination folder"
        elif os.path.lexists(dst) or os.path.normcase(dst) in taken:
            if conflict_behavior == "skip":
                row.status, row.note = "skip", "A file with this name already exists there — skipped by your settings"
            else:
                row.dst = unique_name(dst, taken)
                row.status = "rename"
                row.note = f"A file with this name exists — will be saved as “{os.path.basename(row.dst)}”"
        taken.add(os.path.normcase(row.dst))
        plan.rows.append(row)
    return plan

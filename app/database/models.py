"""Plain data objects shared between layers."""
from __future__ import annotations

import ntpath
from dataclasses import dataclass
from datetime import datetime

from app.core.categorizer import Category


@dataclass(slots=True)
class FileRecord:
    id: int
    path: str
    size: int
    created: datetime
    modified: datetime
    category: Category
    cloud: bool = False      # online-only placeholder (e.g. OneDrive): never read, so never downloaded

    # ntpath understands both "\" and "/" so records behave the same everywhere.
    @property
    def name(self) -> str:
        return ntpath.basename(self.path)

    @property
    def ext(self) -> str:
        return ntpath.splitext(self.path)[1].lstrip(".").lower()

    @property
    def folder(self) -> str:
        return ntpath.dirname(self.path)

    @property
    def kind(self) -> str:
        base = f"{self.ext.upper()} file" if self.ext else "File"
        return base + " · online-only" if self.cloud else base


@dataclass(slots=True)
class DuplicateGroup:
    size: int
    files: list[FileRecord]
    sha256: str = ""
    similar: bool = False      # matched by length + picture content, NOT byte-identical

    @property
    def recoverable(self) -> int:
        if self.similar:        # sizes differ: everything except the largest copy
            return sum(f.size for f in self.files) - max(f.size for f in self.files)
        return self.size * (len(self.files) - 1)


@dataclass(slots=True)
class FileFilter:
    """Criteria shared by the All Files table and Smart Search."""
    text: str = ""                       # tokens: "word" matches the name, ".pdf" matches the extension
    category: Category | None = None
    size_min: int | None = None
    size_max: int | None = None          # exclusive
    modified_since: float | None = None  # POSIX timestamp


@dataclass(slots=True)
class ScanRecord:
    id: int
    root: str
    started: datetime
    finished: datetime | None
    status: str                          # running | completed | cancelled | failed | interrupted
    files_seen: int
    added: int
    updated: int
    removed: int
    errors: int
    library_files: int
    library_size: int


@dataclass(slots=True)
class BatchRecord:
    id: int
    created: datetime
    kind: str            # organize | move | copy | rename | categorize | trash
    title: str
    total: int
    undone: bool
    undoable: bool


@dataclass(slots=True)
class OpRecord:
    id: int
    batch_id: int
    kind: str            # move | copy | rename | mkdir | category | trash
    src: str
    dst: str
    size: int
    mtime: float
    status: str          # done | undone
    note: str

"""Plain data objects shared between layers."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import PureWindowsPath

from app.core.categorizer import Category


@dataclass(slots=True)
class FileRecord:
    id: int
    path: str
    size: int
    created: datetime
    modified: datetime
    category: Category

    @property
    def name(self) -> str:
        return PureWindowsPath(self.path).name

    @property
    def ext(self) -> str:
        return PureWindowsPath(self.path).suffix.lstrip(".").lower()

    @property
    def folder(self) -> str:
        return str(PureWindowsPath(self.path).parent)

    @property
    def kind(self) -> str:
        return f"{self.ext.upper()} file" if self.ext else "File"


@dataclass(slots=True)
class DuplicateGroup:
    size: int
    files: list[FileRecord]

    @property
    def recoverable(self) -> int:
        return self.size * (len(self.files) - 1)

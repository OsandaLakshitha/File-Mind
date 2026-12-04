"""Bulk rename rules, validation and previews. Pure functions — no filesystem changes."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


@dataclass
class RenameRules:
    find: str = ""
    replace: str = ""
    prefix: str = ""
    suffix: str = ""
    numbering: str = "none"      # none | append | replace
    start: int = 1
    digits: int = 2
    case: str = "keep"           # keep | lower | upper | title
    keep_ext: bool = True


def new_name(old: str, index: int, r: RenameRules) -> str:
    stem, ext = os.path.splitext(old) if r.keep_ext else (old, "")
    if r.find:
        stem = re.sub(re.escape(r.find), lambda _m: r.replace, stem, flags=re.IGNORECASE)
    if r.numbering != "none":
        num = f"{r.start + index:0{max(r.digits, 1)}d}"
        stem = f"{stem} {num}" if r.numbering == "append" else num
    stem = f"{r.prefix}{stem}{r.suffix}"
    stem = {"lower": stem.lower(), "upper": stem.upper(), "title": stem.title()}.get(r.case, stem)
    return stem + ext


def validate_name(name: str) -> str | None:
    """Reason a Windows file name is not allowed, or None if it is fine."""
    stem = os.path.splitext(name)[0]
    if not name.strip() or not stem.strip():
        return "name would be empty"
    if _INVALID.search(name):
        return "contains a character Windows does not allow"
    if name != name.rstrip(" ."):
        return "cannot end with a space or a dot"
    if stem.lower() in _RESERVED:
        return "is a reserved Windows name"
    if len(name) > 255:
        return "is too long"
    return None


@dataclass
class RenameRow:
    path: str
    old: str
    new: str
    error: str = ""

    @property
    def changed(self) -> bool:
        return self.new != self.old

    @property
    def dst(self) -> str:
        return os.path.join(os.path.dirname(self.path), self.new)


@dataclass
class RenamePlan:
    rows: list[RenameRow] = field(default_factory=list)

    @property
    def errors(self) -> int:
        return sum(1 for r in self.rows if r.error)

    @property
    def changes(self) -> int:
        return sum(1 for r in self.rows if r.changed and not r.error)

    @property
    def can_apply(self) -> bool:
        return self.errors == 0 and self.changes > 0


def plan_renames(files: list[tuple[str, str]], rules: RenameRules, exists=os.path.lexists) -> RenamePlan:
    """files: (full path, current name) in the order numbering should follow."""
    plan = RenamePlan([RenameRow(p, n, new_name(n, i, rules)) for i, (p, n) in enumerate(files)])
    current = {(os.path.dirname(r.path), os.path.normcase(r.old)) for r in plan.rows}
    seen: dict[tuple[str, str], int] = {}
    for r in plan.rows:
        if not r.changed:
            continue
        reason = validate_name(r.new)
        if not reason and r.new.startswith(".") and not r.old.startswith("."):
            reason = "name would be empty (only the extension would be left)"
        key = (os.path.dirname(r.path), os.path.normcase(r.new))
        if not reason and key in seen:
            reason = "two files would get this name"
        elif not reason and key in current and os.path.normcase(r.new) != os.path.normcase(r.old):
            reason = "another selected file already has this name"
        elif not reason and os.path.normcase(r.new) != os.path.normcase(r.old) and exists(r.dst):
            reason = "a file with this name already exists"
        seen[key] = 1
        r.error = reason or ""
    return plan

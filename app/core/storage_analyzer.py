"""Pure aggregation helpers over file records (no I/O, no Qt)."""
from __future__ import annotations

from collections import defaultdict
from typing import Iterable

from app.core.categorizer import Category
from app.database.models import FileRecord


def category_totals(files: Iterable[FileRecord]) -> dict[Category, tuple[int, int]]:
    """Return {category: (file_count, total_bytes)} for every category."""
    out = {c: [0, 0] for c in Category}
    for f in files:
        out[f.category][0] += 1
        out[f.category][1] += f.size
    return {c: (v[0], v[1]) for c, v in out.items()}


def folder_totals(files: Iterable[FileRecord], limit: int = 8) -> list[tuple[str, int]]:
    """Largest folders by the combined size of the files directly inside them."""
    acc: dict[str, int] = defaultdict(int)
    for f in files:
        acc[f.folder] += f.size
    return sorted(acc.items(), key=lambda kv: kv[1], reverse=True)[:limit]

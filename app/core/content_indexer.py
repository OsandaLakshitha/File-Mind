"""Builds the FTS5 content index for PDF / DOCX / TXT files. Incremental and cancellable."""
from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass, field
from typing import Callable

from app.core.dependencies import COMPONENTS, install_hint
from app.core.extractors import INDEXABLE_EXTS, ExtractionError, MissingDependency, extract_text
from app.database.database import Database

log = logging.getLogger(__name__)


@dataclass
class IndexResult:
    indexed: int = 0
    skipped: int = 0
    cancelled: bool = False
    ok: bool = True
    missing: dict[str, int] = field(default_factory=dict)   # package -> documents waiting for it

    @property
    def summary(self) -> str:
        s = f"Document index updated  ·  {self.indexed:,} indexed"
        if self.skipped:
            s += f"  ·  {self.skipped:,} skipped (no readable text)"
        if self.missing:
            from app.core.dependencies import COMPONENTS as C
            hint = install_hint([c for c in C if c.pip_name in self.missing or c.import_name in self.missing])
            s += f"  ·  {sum(self.missing.values()):,} documents need an extra package ({hint})"
        return s + ("  ·  stopped early" if self.cancelled else "")


class ContentIndexer:
    def __init__(self, db: Database) -> None:
        self.db = db

    def run(self, max_bytes: int, cancel: threading.Event,
            progress: Callable[[int, int, str], None] | None = None) -> IndexResult:
        res = IndexResult()
        if not self.db.fts_available:
            raise RuntimeError("This SQLite build has no FTS5 support")
        self.db.purge_orphans()
        for comp in COMPONENTS:                  # a package was installed since last time: retry its files
            if comp.available:
                self.db.retry_missing_dep(comp.import_name)
        total = self.db.content_candidate_count(INDEXABLE_EXTS, max_bytes)
        done = 0
        while not cancel.is_set():
            batch = self.db.content_candidates(INDEXABLE_EXTS, max_bytes, 100)
            if not batch:
                break
            for rec in batch:
                if cancel.is_set():
                    break
                done += 1
                if progress:
                    progress(done, total, f"Indexing documents · {done:,} of {total:,} · {rec.name}")
                try:
                    st = os.stat(rec.path)
                    if st.st_size != rec.size:
                        self.db.set_content(rec.id, None, "skipped", "changed since scan")
                        res.skipped += 1
                        continue
                    text = extract_text(rec.path, rec.ext)
                    self.db.set_content(rec.id, text, "indexed")
                    res.indexed += 1
                except MissingDependency as exc:
                    self.db.set_content(rec.id, None, "missing_dep", exc.package)
                    res.missing[exc.package] = res.missing.get(exc.package, 0) + 1
                except ExtractionError as exc:
                    self.db.set_content(rec.id, None, "skipped", str(exc))
                    res.skipped += 1
                except OSError as exc:            # missing / locked: leave it, a rescan will clean it up
                    log.debug("Cannot index %s: %s", rec.path, exc)
                    self.db.set_content(rec.id, None, "skipped", "unreadable")
                    res.skipped += 1
        res.cancelled = cancel.is_set()
        return res

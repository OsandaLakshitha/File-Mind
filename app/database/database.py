"""SQLite persistence. One connection per thread (WAL mode lets the UI read while a scan writes)."""
from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Iterable, Sequence

from app.core.categorizer import Category
from app.database.models import FileFilter, FileRecord, ScanRecord

log = logging.getLogger(__name__)

MIGRATIONS: list[str] = [
    """
    CREATE TABLE files (
        id INTEGER PRIMARY KEY,
        path TEXT NOT NULL UNIQUE COLLATE NOCASE,
        folder TEXT NOT NULL,
        name TEXT NOT NULL,
        ext TEXT NOT NULL,
        size INTEGER NOT NULL,
        created REAL NOT NULL,
        modified REAL NOT NULL,
        category TEXT NOT NULL,
        last_seen_scan INTEGER NOT NULL
    );
    CREATE INDEX idx_files_category ON files(category);
    CREATE INDEX idx_files_size ON files(size);
    CREATE INDEX idx_files_modified ON files(modified);
    CREATE INDEX idx_files_created ON files(created);
    CREATE INDEX idx_files_folder ON files(folder);
    CREATE INDEX idx_files_ext ON files(ext);
    CREATE TABLE scans (
        id INTEGER PRIMARY KEY,
        root TEXT NOT NULL,
        started REAL NOT NULL,
        finished REAL,
        status TEXT NOT NULL,
        files_seen INTEGER NOT NULL DEFAULT 0,
        added INTEGER NOT NULL DEFAULT 0,
        updated INTEGER NOT NULL DEFAULT 0,
        removed INTEGER NOT NULL DEFAULT 0,
        skipped INTEGER NOT NULL DEFAULT 0,
        errors INTEGER NOT NULL DEFAULT 0,
        library_files INTEGER NOT NULL DEFAULT 0,
        library_size INTEGER NOT NULL DEFAULT 0
    );
    """,
]

# Whitelist: sort keys come from the UI, never interpolate them unchecked.
SORT_COLUMNS = {
    "name": "name COLLATE NOCASE", "kind": "ext COLLATE NOCASE", "size": "size",
    "modified": "modified", "created": "created", "location": "folder COLLATE NOCASE",
}

FileRow = tuple[str, str, str, str, int, float, float, str]   # path, folder, name, ext, size, created, modified, category


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _where(f: FileFilter | None) -> tuple[str, list]:
    if f is None:
        return "", []
    clauses, params = [], []
    for tok in f.text.split():
        if tok.startswith(".") and len(tok) > 1:
            clauses.append("ext = ?")
            params.append(tok[1:].lower())
        else:
            clauses.append("name LIKE ? ESCAPE '\\'")
            params.append(f"%{_esc(tok)}%")
    if f.category:
        clauses.append("category = ?")
        params.append(f.category.value)
    if f.size_min is not None:
        clauses.append("size >= ?")
        params.append(f.size_min)
    if f.size_max is not None:
        clauses.append("size < ?")
        params.append(f.size_max)
    if f.modified_since is not None:
        clauses.append("modified >= ?")
        params.append(f.modified_since)
    return ("WHERE " + " AND ".join(clauses)) if clauses else "", params


def _record(r: sqlite3.Row) -> FileRecord:
    return FileRecord(r["id"], r["path"], r["size"], datetime.fromtimestamp(r["created"]),
                      datetime.fromtimestamp(r["modified"]), Category(r["category"]))


class Database:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        self._local = threading.local()
        self._migrate()
        self.conn().execute("UPDATE scans SET status='interrupted' WHERE status='running'")
        self.conn().commit()

    # -- connection / schema ----------------------------------------------
    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            self._local.c = c
        return c

    def close_thread_connection(self) -> None:
        c = getattr(self._local, "c", None)
        if c is not None:
            c.close()
            self._local.c = None

    def _migrate(self) -> None:
        c = self.conn()
        version = c.execute("PRAGMA user_version").fetchone()[0]
        for i, script in enumerate(MIGRATIONS[version:], start=version + 1):
            log.info("Applying database migration %d", i)
            c.executescript(script)
            c.execute(f"PRAGMA user_version={i}")
            c.commit()

    # -- writes ------------------------------------------------------------
    def upsert_batch(self, rows: Sequence[FileRow], scan_id: int) -> tuple[int, int]:
        """Insert new files, update changed ones, mark the rest as seen. Returns (added, updated)."""
        if not rows:
            return 0, 0
        c = self.conn()
        marks = ",".join("?" * len(rows))
        existing = {p.lower(): (s, m) for p, s, m in c.execute(
            f"SELECT path, size, modified FROM files WHERE path IN ({marks})", [r[0] for r in rows])}
        new, changed, same = [], [], []
        for r in rows:
            old = existing.get(r[0].lower())
            if old is None:
                new.append((*r, scan_id))
            elif old != (r[4], r[6]):
                changed.append((r[1], r[2], r[3], r[4], r[5], r[6], r[7], scan_id, r[0]))
            else:
                same.append((scan_id, r[0]))
        with c:
            c.executemany("INSERT INTO files(path,folder,name,ext,size,created,modified,category,last_seen_scan) "
                          "VALUES (?,?,?,?,?,?,?,?,?)", new)
            c.executemany("UPDATE files SET folder=?,name=?,ext=?,size=?,created=?,modified=?,category=?,"
                          "last_seen_scan=? WHERE path=?", changed)
            c.executemany("UPDATE files SET last_seen_scan=? WHERE path=?", same)
        return len(new), len(changed)

    def delete_unseen(self, root: str, scan_id: int) -> int:
        """Remove records under ``root`` that a completed scan no longer found."""
        like = _esc(root.rstrip("\\/") + os.sep) + "%"
        c = self.conn()
        with c:
            cur = c.execute("DELETE FROM files WHERE path LIKE ? ESCAPE '\\' AND last_seen_scan != ?", (like, scan_id))
        return cur.rowcount

    def begin_scan(self, root: str) -> int:
        c = self.conn()
        with c:
            return c.execute("INSERT INTO scans(root, started, status) VALUES (?,?, 'running')",
                             (root, time.time())).lastrowid

    def finish_scan(self, scan_id: int, status: str, seen: int, added: int, updated: int, removed: int,
                    skipped: int, errors: int) -> None:
        c = self.conn()
        n, size = c.execute("SELECT COUNT(*), COALESCE(SUM(size),0) FROM files").fetchone()
        with c:
            c.execute("UPDATE scans SET finished=?, status=?, files_seen=?, added=?, updated=?, removed=?, skipped=?, "
                      "errors=?, library_files=?, library_size=? WHERE id=?",
                      (time.time(), status, seen, added, updated, removed, skipped, errors, n, size, scan_id))

    def clear(self) -> None:
        c = self.conn()
        with c:
            c.execute("DELETE FROM files")
            c.execute("DELETE FROM scans")
        c.execute("VACUUM")

    # -- reads -------------------------------------------------------------
    def query_files(self, f: FileFilter | None = None, sort: str = "modified", desc: bool = True,
                    limit: int = 500, offset: int = 0) -> list[FileRecord]:
        where, params = _where(f)
        order = SORT_COLUMNS.get(sort, "modified")
        sql = (f"SELECT * FROM files {where} ORDER BY {order} {'DESC' if desc else 'ASC'}, id LIMIT ? OFFSET ?")
        return [_record(r) for r in self.conn().execute(sql, [*params, limit, offset])]

    def count(self, f: FileFilter | None = None) -> tuple[int, int]:
        where, params = _where(f)
        n, size = self.conn().execute(f"SELECT COUNT(*), COALESCE(SUM(size),0) FROM files {where}", params).fetchone()
        return n, size

    def get_file(self, file_id: int) -> FileRecord | None:
        r = self.conn().execute("SELECT * FROM files WHERE id=?", (file_id,)).fetchone()
        return _record(r) if r else None

    def stats(self) -> dict:
        n, size, folders = self.conn().execute(
            "SELECT COUNT(*), COALESCE(SUM(size),0), COUNT(DISTINCT folder) FROM files").fetchone()
        return {"count": n, "size": size, "folders": folders}

    def category_totals(self) -> dict[Category, tuple[int, int]]:
        out = {c: (0, 0) for c in Category}
        for cat, n, size in self.conn().execute(
                "SELECT category, COUNT(*), COALESCE(SUM(size),0) FROM files GROUP BY category"):
            out[Category(cat)] = (n, size)
        return out

    def folder_totals(self, limit: int = 8) -> list[tuple[str, int]]:
        return [(r[0], r[1]) for r in self.conn().execute(
            "SELECT folder, SUM(size) s FROM files GROUP BY folder ORDER BY s DESC LIMIT ?", (limit,))]

    def largest(self, limit: int = 8, category: Category | None = None) -> list[FileRecord]:
        return self.query_files(FileFilter(category=category), sort="size", desc=True, limit=limit)

    def recent(self, limit: int = 6, by: str = "modified", category: Category | None = None) -> list[FileRecord]:
        return self.query_files(FileFilter(category=category), sort=by, desc=True, limit=limit)

    def recent_scans(self, limit: int = 5) -> list[ScanRecord]:
        out = []
        for r in self.conn().execute("SELECT * FROM scans WHERE status != 'running' ORDER BY id DESC LIMIT ?", (limit,)):
            out.append(ScanRecord(r["id"], r["root"], datetime.fromtimestamp(r["started"]),
                                  datetime.fromtimestamp(r["finished"]) if r["finished"] else None, r["status"],
                                  r["files_seen"], r["added"], r["updated"], r["removed"], r["errors"],
                                  r["library_files"], r["library_size"]))
        return out

    def trend(self, limit: int = 12) -> list[tuple[datetime, int]]:
        rows = self.conn().execute("SELECT finished, library_size FROM scans WHERE status='completed' "
                                   "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [(datetime.fromtimestamp(r[0]), r[1]) for r in reversed(rows)]

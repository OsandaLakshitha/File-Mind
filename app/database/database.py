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
from app.database.models import BatchRecord, DuplicateGroup, FileFilter, FileRecord, OpRecord, ScanRecord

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
    """
    CREATE TABLE file_hashes (
        file_id INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
        size INTEGER NOT NULL,
        modified REAL NOT NULL,
        sha256 TEXT NOT NULL
    );
    CREATE INDEX idx_hashes_sha ON file_hashes(sha256);
    CREATE TABLE content_index (
        file_id INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
        size INTEGER NOT NULL,
        modified REAL NOT NULL,
        status TEXT NOT NULL,
        chars INTEGER NOT NULL DEFAULT 0,
        note TEXT
    );
    """,
    "ALTER TABLE files ADD COLUMN cloud INTEGER NOT NULL DEFAULT 0;",
    """
    CREATE TABLE video_info (
        file_id INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
        size INTEGER NOT NULL,
        modified REAL NOT NULL,
        duration REAL NOT NULL,
        width INTEGER NOT NULL DEFAULT 0,
        height INTEGER NOT NULL DEFAULT 0,
        fp TEXT
    );
    """,
    """
    ALTER TABLE files ADD COLUMN manual INTEGER NOT NULL DEFAULT 0;
    CREATE TABLE op_batches (
        id INTEGER PRIMARY KEY,
        created REAL NOT NULL,
        kind TEXT NOT NULL,
        title TEXT NOT NULL,
        total INTEGER NOT NULL DEFAULT 0,
        undone INTEGER NOT NULL DEFAULT 0,
        undoable INTEGER NOT NULL DEFAULT 1
    );
    CREATE TABLE operations (
        id INTEGER PRIMARY KEY,
        batch_id INTEGER NOT NULL REFERENCES op_batches(id) ON DELETE CASCADE,
        kind TEXT NOT NULL,
        src TEXT NOT NULL,
        dst TEXT NOT NULL,
        size INTEGER NOT NULL DEFAULT 0,
        mtime REAL NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'done',
        note TEXT NOT NULL DEFAULT ''
    );
    CREATE INDEX idx_ops_batch ON operations(batch_id);
    """,
]

# Whitelist: sort keys come from the UI, never interpolate them unchecked.
SORT_COLUMNS = {
    "name": "name COLLATE NOCASE", "kind": "ext COLLATE NOCASE", "size": "size",
    "modified": "modified", "created": "created", "location": "folder COLLATE NOCASE",
}

FileRow = tuple[str, str, str, str, int, float, float, str, int]   # path, folder, name, ext, size, created, modified, category, cloud


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _clauses(f: FileFilter | None, with_text: bool = True) -> tuple[list[str], list]:
    if f is None:
        return [], []
    clauses, params = [], []
    for tok in (f.text.split() if with_text else []):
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
    return clauses, params


def _where(f: FileFilter | None) -> tuple[str, list]:
    clauses, params = _clauses(f)
    return ("WHERE " + " AND ".join(clauses)) if clauses else "", params


def _record(r: sqlite3.Row) -> FileRecord:
    return FileRecord(r["id"], r["path"], r["size"], datetime.fromtimestamp(r["created"]),
                      datetime.fromtimestamp(r["modified"]), Category(r["category"]), bool(r["cloud"]))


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
            c.execute("PRAGMA foreign_keys=ON")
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
        self.fts_available = True
        try:   # FTS5 ships with python.org builds; degrade gracefully if a build lacks it
            c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS content_fts USING fts5(body, tokenize='unicode61 remove_diacritics 2')")
            c.commit()
        except sqlite3.OperationalError as exc:
            log.warning("FTS5 unavailable, content search disabled: %s", exc)
            self.fts_available = False

    # -- writes ------------------------------------------------------------
    def upsert_batch(self, rows: Sequence[FileRow], scan_id: int) -> tuple[int, int]:
        """Insert new files, update changed ones, mark the rest as seen. Returns (added, updated)."""
        if not rows:
            return 0, 0
        c = self.conn()
        marks = ",".join("?" * len(rows))
        existing = {p.lower(): (s, m, cl) for p, s, m, cl in c.execute(
            f"SELECT path, size, modified, cloud FROM files WHERE path IN ({marks})", [r[0] for r in rows])}
        new, changed, same = [], [], []
        for r in rows:
            old = existing.get(r[0].lower())
            if old is None:
                new.append((*r, scan_id))
            elif old != (r[4], r[6], r[8]):
                changed.append((r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], scan_id, r[0]))
            else:
                same.append((scan_id, r[0]))
        with c:
            c.executemany("INSERT INTO files(path,folder,name,ext,size,created,modified,category,cloud,last_seen_scan) "
                          "VALUES (?,?,?,?,?,?,?,?,?,?)", new)
            c.executemany("UPDATE files SET folder=?,name=?,ext=?,size=?,created=?,modified=?,"
                          "category=CASE WHEN manual=1 THEN category ELSE ? END,cloud=?,"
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
            if self.fts_available:
                c.execute("DELETE FROM content_fts")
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


    # -- duplicates ----------------------------------------------------------
    def duplicate_size_candidates(self) -> list[int]:
        return [r[0] for r in self.conn().execute(
            "SELECT size FROM files WHERE size > 0 AND cloud = 0 GROUP BY size HAVING COUNT(*) > 1 ORDER BY size DESC")]

    def duplicate_candidate_total(self) -> int:
        return self.conn().execute("SELECT COALESCE(SUM(c),0) FROM (SELECT COUNT(*) c FROM files WHERE size > 0 AND cloud = 0 "
                                   "GROUP BY size HAVING c > 1)").fetchone()[0]

    def files_with_size(self, size: int) -> list[FileRecord]:
        return [_record(r) for r in self.conn().execute("SELECT * FROM files WHERE size=? AND cloud=0 ORDER BY id", (size,))]

    def valid_hashes(self, ids: Sequence[int]) -> dict[int, str]:
        """Cached SHA-256 values that still match the file's recorded size and modified time."""
        out: dict[int, str] = {}
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            marks = ",".join("?" * len(chunk))
            for r in self.conn().execute(
                    f"SELECT h.file_id, h.sha256 FROM file_hashes h JOIN files f ON f.id=h.file_id "
                    f"WHERE h.size=f.size AND h.modified=f.modified AND h.file_id IN ({marks})", chunk):
                out[r[0]] = r[1]
        return out

    def set_hash(self, file_id: int, sha256: str) -> None:
        """Store a hash tagged with the file's *recorded* size/mtime (copied in SQL to avoid float drift)."""
        c = self.conn()
        with c:
            c.execute("INSERT OR REPLACE INTO file_hashes(file_id,size,modified,sha256) "
                      "SELECT id,size,modified,? FROM files WHERE id=?", (sha256, file_id))

    _VALID = "h.size=f.size AND h.modified=f.modified"

    def duplicate_groups(self, limit: int = 300) -> list[DuplicateGroup]:
        c = self.conn()
        heads = c.execute(
            f"SELECT h.sha256, f.size, COUNT(*) n FROM file_hashes h JOIN files f ON f.id=h.file_id "
            f"WHERE {self._VALID} AND f.size > 0 GROUP BY h.sha256 HAVING n > 1 "
            f"ORDER BY f.size * (n - 1) DESC LIMIT ?", (limit,)).fetchall()
        groups = []
        for sha, size, _n in heads:
            rows = c.execute(f"SELECT f.* FROM files f JOIN file_hashes h ON h.file_id=f.id "
                             f"WHERE h.sha256=? AND {self._VALID} ORDER BY f.modified, f.id", (sha,)).fetchall()
            groups.append(DuplicateGroup(size, [_record(r) for r in rows], sha))
        return groups

    def duplicate_summary(self) -> dict:
        r = self.conn().execute(
            f"SELECT COUNT(*), COALESCE(SUM(n-1),0), COALESCE(SUM(sz*(n-1)),0) FROM ("
            f"SELECT COUNT(*) n, MAX(f.size) sz FROM file_hashes h JOIN files f ON f.id=h.file_id "
            f"WHERE {self._VALID} AND f.size > 0 GROUP BY h.sha256 HAVING n > 1)").fetchone()
        hashed = self.conn().execute("SELECT COUNT(*) FROM file_hashes").fetchone()[0]
        return {"groups": r[0], "redundant": r[1], "recoverable": r[2], "hashed": hashed}

    def delete_files(self, ids: Sequence[int]) -> int:
        """Remove records (hash/content rows cascade). Used after files were moved to the Recycle Bin."""
        c, n = self.conn(), 0
        with c:
            for i in range(0, len(ids), 500):
                chunk = list(ids[i:i + 500])
                marks = ",".join("?" * len(chunk))
                if self.fts_available:
                    c.execute(f"DELETE FROM content_fts WHERE rowid IN ({marks})", chunk)
                n += c.execute(f"DELETE FROM files WHERE id IN ({marks})", chunk).rowcount
        return n

    # -- content index ---------------------------------------------------------
    def _eligible(self, exts: Sequence[str], max_size: int) -> tuple[str, list]:
        marks = ",".join("?" * len(exts))
        return f"f.ext IN ({marks}) AND f.size > 0 AND f.size <= ? AND f.cloud = 0", [*exts, max_size]

    def content_candidates(self, exts: Sequence[str], max_size: int, limit: int = 200) -> list[FileRecord]:
        cond, params = self._eligible(exts, max_size)
        return [_record(r) for r in self.conn().execute(
            f"SELECT f.* FROM files f LEFT JOIN content_index c ON c.file_id=f.id WHERE {cond} AND "
            f"(c.file_id IS NULL OR c.size != f.size OR c.modified != f.modified) ORDER BY f.id LIMIT ?",
            [*params, limit])]

    def content_candidate_count(self, exts: Sequence[str], max_size: int) -> int:
        cond, params = self._eligible(exts, max_size)
        return self.conn().execute(
            f"SELECT COUNT(*) FROM files f LEFT JOIN content_index c ON c.file_id=f.id WHERE {cond} AND "
            f"(c.file_id IS NULL OR c.size != f.size OR c.modified != f.modified)", params).fetchone()[0]

    def content_stats(self, exts: Sequence[str], max_size: int) -> tuple[int, int]:
        """(eligible documents, documents whose text is searchable)."""
        cond, params = self._eligible(exts, max_size)
        eligible = self.conn().execute(f"SELECT COUNT(*) FROM files f WHERE {cond}", params).fetchone()[0]
        indexed = self.conn().execute(
            f"SELECT COUNT(*) FROM files f JOIN content_index c ON c.file_id=f.id WHERE {cond} AND "
            f"c.status='indexed' AND c.size=f.size AND c.modified=f.modified", params).fetchone()[0]
        return eligible, indexed

    def set_content(self, file_id: int, text: str | None, status: str = "indexed", note: str = "") -> None:
        c = self.conn()
        with c:
            if self.fts_available:
                c.execute("DELETE FROM content_fts WHERE rowid=?", (file_id,))
                if text:
                    c.execute("INSERT INTO content_fts(rowid, body) VALUES (?,?)", (file_id, text))
            c.execute("INSERT OR REPLACE INTO content_index(file_id,size,modified,status,chars,note) "
                      "SELECT id,size,modified,?,?,? FROM files WHERE id=?",
                      (status, len(text or ""), note, file_id))

    def purge_orphans(self) -> None:
        if self.fts_available:
            c = self.conn()
            with c:
                c.execute("DELETE FROM content_fts WHERE rowid NOT IN (SELECT id FROM files)")

    def search_content(self, query: str, flt: FileFilter | None = None, limit: int = 60
                       ) -> tuple[list[tuple[FileRecord, str]], int]:
        """Full-text search. User input is reduced to quoted word tokens, so FTS operators can't be injected."""
        import re
        words = re.findall(r"\w+", query, re.UNICODE)
        if not words or not self.fts_available:
            return [], 0
        match = " ".join(f'"{w}"' for w in words[:-1]) + (" " if len(words) > 1 else "") + f'"{words[-1]}"*'
        clauses, params = _clauses(flt, with_text=False)
        extra = (" AND " + " AND ".join(clauses)) if clauses else ""
        c = self.conn()
        total = c.execute(f"SELECT COUNT(*) FROM content_fts JOIN files ON files.id=content_fts.rowid "
                          f"WHERE content_fts MATCH ?{extra}", [match, *params]).fetchone()[0]
        rows = c.execute(
            f"SELECT files.*, snippet(content_fts, 0, char(2), char(3), '…', 16) AS snip FROM content_fts "
            f"JOIN files ON files.id=content_fts.rowid WHERE content_fts MATCH ?{extra} "
            f"ORDER BY bm25(content_fts) LIMIT ?", [match, *params, limit]).fetchall()
        return [(_record(r), r["snip"] or "") for r in rows], total

    def cloud_only_count(self) -> int:
        return self.conn().execute("SELECT COUNT(*) FROM files WHERE cloud=1").fetchone()[0]

    def missing_dep_counts(self) -> dict[str, int]:
        """Documents that couldn't be indexed only because an optional package isn't installed."""
        return {r[0]: r[1] for r in self.conn().execute(
            "SELECT note, COUNT(*) FROM content_index WHERE status='missing_dep' GROUP BY note")}

    def retry_missing_dep(self, package: str) -> None:
        """The package is installed now: forget the 'missing' marks so those files are indexed again."""
        c = self.conn()
        with c:
            c.execute("DELETE FROM content_index WHERE status='missing_dep' AND note=?", (package,))

    # -- video matching ----------------------------------------------------------
    def videos_needing_probe(self) -> list[FileRecord]:
        return [_record(r) for r in self.conn().execute(
            "SELECT f.* FROM files f LEFT JOIN video_info v ON v.file_id=f.id WHERE f.category='videos' AND "
            "f.cloud=0 AND f.size>0 AND (v.file_id IS NULL OR v.size!=f.size OR v.modified!=f.modified) ORDER BY f.id")]

    def set_video_info(self, file_id: int, duration: float, width: int, height: int) -> None:
        c = self.conn()
        with c:
            c.execute("INSERT OR REPLACE INTO video_info(file_id,size,modified,duration,width,height,fp) "
                      "SELECT id,size,modified,?,?,?,NULL FROM files WHERE id=?", (duration, width, height, file_id))

    def set_video_fp(self, file_id: int, fp: str) -> None:
        c = self.conn()
        with c:
            c.execute("UPDATE video_info SET fp=? WHERE file_id=?", (fp, file_id))

    def video_infos(self) -> list[tuple[int, float, str | None]]:
        """(file id, duration, fingerprint-or-None) for videos whose cached details are still current."""
        return [(r[0], r[1], r[2]) for r in self.conn().execute(
            "SELECT v.file_id, v.duration, v.fp FROM video_info v JOIN files f ON f.id=v.file_id "
            "WHERE v.size=f.size AND v.modified=f.modified AND v.duration > 0")]

    def video_info_map(self, ids: Sequence[int]) -> dict[int, tuple[float, int, int]]:
        out: dict[int, tuple[float, int, int]] = {}
        for i in range(0, len(ids), 500):
            chunk = list(ids[i:i + 500])
            marks = ",".join("?" * len(chunk))
            for r in self.conn().execute(f"SELECT file_id, duration, width, height FROM video_info "
                                         f"WHERE file_id IN ({marks})", chunk):
                out[r[0]] = (r[1], r[2], r[3])
        return out

    def get_files(self, ids: Sequence[int]) -> list[FileRecord]:
        out: list[FileRecord] = []
        for i in range(0, len(ids), 500):
            chunk = list(ids[i:i + 500])
            marks = ",".join("?" * len(chunk))
            out.extend(_record(r) for r in self.conn().execute(f"SELECT * FROM files WHERE id IN ({marks})", chunk))
        return out

    def video_counts(self) -> tuple[int, int]:
        """(videos indexed, videos with a usable length)"""
        n = self.conn().execute("SELECT COUNT(*) FROM files WHERE category='videos' AND cloud=0").fetchone()[0]
        return n, len(self.video_infos())

    # -- operations history / undo -------------------------------------------------
    def begin_batch(self, kind: str, title: str, undoable: bool = True) -> int:
        c = self.conn()
        with c:
            return c.execute("INSERT INTO op_batches(created,kind,title,undoable) VALUES (?,?,?,?)",
                             (time.time(), kind, title, 1 if undoable else 0)).lastrowid

    def log_op(self, batch_id: int, kind: str, src: str, dst: str, size: int = 0, mtime: float = 0.0,
               note: str = "") -> int:
        c = self.conn()
        with c:
            return c.execute("INSERT INTO operations(batch_id,kind,src,dst,size,mtime,note) VALUES (?,?,?,?,?,?,?)",
                             (batch_id, kind, src, dst, size, mtime, note)).lastrowid

    def finish_batch(self, batch_id: int, total: int, title: str | None = None) -> None:
        c = self.conn()
        with c:
            c.execute("UPDATE op_batches SET total=?, title=COALESCE(?, title) WHERE id=?", (total, title, batch_id))

    def delete_batch(self, batch_id: int) -> None:
        c = self.conn()
        with c:
            c.execute("DELETE FROM op_batches WHERE id=?", (batch_id,))

    def recent_batches(self, limit: int = 8) -> list[BatchRecord]:
        return [BatchRecord(r["id"], datetime.fromtimestamp(r["created"]), r["kind"], r["title"], r["total"],
                            bool(r["undone"]), bool(r["undoable"])) for r in self.conn().execute(
            "SELECT * FROM op_batches WHERE total > 0 ORDER BY id DESC LIMIT ?", (limit,))]

    def get_batch(self, batch_id: int) -> BatchRecord | None:
        r = self.conn().execute("SELECT * FROM op_batches WHERE id=?", (batch_id,)).fetchone()
        return BatchRecord(r["id"], datetime.fromtimestamp(r["created"]), r["kind"], r["title"], r["total"],
                           bool(r["undone"]), bool(r["undoable"])) if r else None

    def batch_ops(self, batch_id: int, status: str | None = None) -> list[OpRecord]:
        sql, params = "SELECT * FROM operations WHERE batch_id=?", [batch_id]
        if status:
            sql, params = sql + " AND status=?", [*params, status]
        return [OpRecord(r["id"], r["batch_id"], r["kind"], r["src"], r["dst"], r["size"], r["mtime"], r["status"],
                         r["note"]) for r in self.conn().execute(sql + " ORDER BY id", params)]

    def mark_op(self, op_id: int, status: str) -> None:
        c = self.conn()
        with c:
            c.execute("UPDATE operations SET status=? WHERE id=?", (status, op_id))

    def mark_batch_undone(self, batch_id: int) -> None:
        c = self.conn()
        with c:
            c.execute("UPDATE op_batches SET undone=1 WHERE id=?", (batch_id,))

    # -- keeping the index in step with changes made on disk -------------------------
    def file_by_path(self, path: str) -> FileRecord | None:
        r = self.conn().execute("SELECT * FROM files WHERE path=?", (path,)).fetchone()
        return _record(r) if r else None

    def relocate_file(self, old: str, new: str, category: str | None = None) -> bool:
        """Point an indexed file at its new path (id, hashes and content index are kept)."""
        import ntpath
        c = self.conn()
        with c:
            row = c.execute("SELECT id FROM files WHERE path=?", (old,)).fetchone()
            if not row:
                return False
            name = os.path.basename(new)
            ext = ntpath.splitext(name)[1].lstrip(".").lower()
            c.execute("DELETE FROM files WHERE path=? AND id!=?", (new, row[0]))      # stale row at the target
            c.execute("UPDATE files SET path=?, folder=?, name=?, ext=?, "
                      "category=CASE WHEN manual=1 OR ? IS NULL THEN category ELSE ? END WHERE id=?",
                      (new, os.path.dirname(new), name, ext, category, category, row[0]))
        return True

    def forget_path(self, path: str) -> None:
        if self.fts_available:
            r = self.conn().execute("SELECT id FROM files WHERE path=?", (path,)).fetchone()
            if r:
                self.delete_files([r[0]])
                return
        c = self.conn()
        with c:
            c.execute("DELETE FROM files WHERE path=?", (path,))

    def index_file(self, path: str) -> bool:
        """Add a file created by FileMind (e.g. a copy) to the index without a full scan."""
        import ntpath
        from app.core.categorizer import categorize
        try:
            st = os.stat(path)
        except OSError:
            return False
        name = os.path.basename(path)
        row = (path, os.path.dirname(path), name, ntpath.splitext(name)[1].lstrip(".").lower(), st.st_size,
               getattr(st, "st_birthtime", st.st_ctime), st.st_mtime, categorize(name).value, 0)
        self.upsert_batch([row], 0)
        return True

    def manual_categories(self, paths: Sequence[str]) -> dict[str, str]:
        """{lower-cased path: category} for files whose category the user set by hand."""
        out: dict[str, str] = {}
        for i in range(0, len(paths), 500):
            chunk = list(paths[i:i + 500])
            marks = ",".join("?" * len(chunk))
            for r in self.conn().execute(f"SELECT path, category FROM files WHERE manual=1 AND path IN ({marks})", chunk):
                out[r[0].lower()] = r[1]
        return out

    def category_state(self, file_id: int) -> tuple[str, int] | None:
        r = self.conn().execute("SELECT category, manual FROM files WHERE id=?", (file_id,)).fetchone()
        return (r[0], r[1]) if r else None

    def set_category(self, file_id: int, category: str, manual: bool) -> None:
        c = self.conn()
        with c:
            c.execute("UPDATE files SET category=?, manual=? WHERE id=?", (category, 1 if manual else 0, file_id))

    def set_category_by_path(self, path: str, category: str, manual: bool) -> bool:
        c = self.conn()
        with c:
            return c.execute("UPDATE files SET category=?, manual=? WHERE path=?",
                             (category, 1 if manual else 0, path)).rowcount > 0

    def recent_scan_roots(self, limit: int = 6) -> list[str]:
        """Folders the user scanned, most recent first."""
        return [r[0] for r in self.conn().execute(
            "SELECT root, MAX(id) m FROM scans WHERE status IN ('completed','cancelled') "
            "GROUP BY root ORDER BY m DESC LIMIT ?", (limit,))]

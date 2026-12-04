"""Finds the same video saved as different files (other name, container, resolution or bitrate).

Stages (all cached in SQLite, so re-runs only look at new or changed files):
  1. read each video's length and picture size,
  2. only for videos whose length matches another video's, fingerprint frames at fixed fractions of the runtime,
  3. group videos whose frames look alike.
Nothing is ever modified; this only produces candidate groups for the user to review.
"""
from __future__ import annotations

import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable

from app.core import media
from app.core.duplicate_detector import unchanged
from app.database.database import Database
from app.database.models import DuplicateGroup, FileRecord

log = logging.getLogger(__name__)
Progress = Callable[[int, int, str], None]
WORKERS = max(1, min(4, (os.cpu_count() or 2)))


@dataclass
class VideoResult:
    groups: int = 0
    videos: int = 0
    probed: int = 0
    fingerprinted: int = 0
    unreadable: int = 0
    cancelled: bool = False
    ok: bool = True

    @property
    def summary(self) -> str:
        if self.cancelled:
            return "Video search stopped  ·  what was analysed so far is kept"
        s = (f"Found {self.groups:,} set{'s' if self.groups != 1 else ''} of the same video  ·  "
             f"{self.videos:,} files" if self.groups else "No videos with the same length and picture were found")
        if self.unreadable:
            s += f"  ·  {self.unreadable:,} videos could not be read"
        return s


def duration_tolerance(d: float) -> float:
    return max(2.0, 0.02 * d)


def candidate_pairs(infos: list[tuple[int, float, str | None]]) -> list[tuple[int, int]]:
    """Pairs of videos whose lengths are close enough to be the same video."""
    srt = sorted(infos, key=lambda t: t[1])
    out = []
    for i, (a, da, _) in enumerate(srt):
        for b, db_, _ in srt[i + 1:]:
            if db_ - da > duration_tolerance(da):
                break
            out.append((a, b))
    return out


class VideoMatcher:
    def __init__(self, db: Database, ffmpeg: str | None = None) -> None:
        self.db = db
        self.ffmpeg = ffmpeg or media.find_ffmpeg()

    def run(self, cancel: threading.Event, progress: Progress | None = None) -> VideoResult:
        if not self.ffmpeg:
            raise media.MissingFFmpeg("ffmpeg was not found. Install it with: python -m pip install imageio-ffmpeg")
        res = VideoResult()
        ff = self.ffmpeg

        # 1. probe
        pending = self.db.videos_needing_probe()
        done = 0
        with ThreadPoolExecutor(WORKERS) as pool:
            for i in range(0, len(pending), WORKERS * 4):
                if cancel.is_set():
                    break
                batch = pending[i:i + WORKERS * 4]
                for rec, info in zip(batch, pool.map(lambda r: self._probe(r, ff), batch)):
                    done += 1
                    if progress:
                        progress(done, len(pending), f"Reading video details · {done:,} of {len(pending):,} · {rec.name}")
                    if info is None:
                        self.db.set_video_info(rec.id, 0.0, 0, 0)       # remember so we don't retry every run
                        res.unreadable += 1
                    else:
                        self.db.set_video_info(rec.id, info.duration, info.width, info.height)
                        res.probed += 1

            # 2. fingerprint only videos that have a same-length partner
            infos = self.db.video_infos()
            in_pairs = {x for p in candidate_pairs(infos) for x in p}
            todo_ids = [i for i, _d, fp in infos if i in in_pairs and fp is None]
            durations = {i: d for i, d, _ in infos}
            records = {r.id: r for r in self.db.get_files(todo_ids)}
            done = 0
            for i in range(0, len(todo_ids), WORKERS * 2):
                if cancel.is_set():
                    break
                batch = [records[x] for x in todo_ids[i:i + WORKERS * 2] if x in records]
                for rec, fp in zip(batch, pool.map(lambda r: self._fp(r, durations[r.id], ff, cancel), batch)):
                    done += 1
                    if progress:
                        progress(done, len(todo_ids), f"Comparing pictures · {done:,} of {len(todo_ids):,} · {rec.name}")
                    if fp is not None and not cancel.is_set():
                        self.db.set_video_fp(rec.id, fp)
                        res.fingerprinted += 1

        res.cancelled = cancel.is_set()
        groups = similar_groups(self.db)
        res.groups, res.videos = len(groups), sum(len(g.files) for g in groups)
        return res

    @staticmethod
    def _probe(rec: FileRecord, ffmpeg: str):
        try:
            if not unchanged(rec, os.stat(rec.path)):
                return None
        except OSError:
            return None
        return media.probe(rec.path, ffmpeg)

    @staticmethod
    def _fp(rec: FileRecord, duration: float, ffmpeg: str, cancel: threading.Event) -> str | None:
        try:
            if not unchanged(rec, os.stat(rec.path)):
                return None
        except OSError:
            return None
        fp = media.fingerprint(rec.path, duration, ffmpeg, cancel)
        return fp if fp.count(",") == len(media.SAMPLE_POINTS) - 1 else None    # incomplete if cancelled


def similar_groups(db: Database, limit: int = 300) -> list[DuplicateGroup]:
    """Groups of files that are the same video, built from cached fingerprints."""
    infos = db.video_infos()
    fps = {i: fp for i, _d, fp in infos if fp}
    parent: dict[int, int] = {}

    def find(x: int) -> int:
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for a, b in candidate_pairs(infos):
        if a in fps and b in fps and media.same_video(fps[a], fps[b]):
            parent[find(a)] = find(b)
    members: dict[int, list[int]] = {}
    for x in list(parent):
        members.setdefault(find(x), []).append(x)
    groups = []
    for ids in members.values():
        if len(ids) < 2:
            continue
        files = sorted(db.get_files(ids), key=lambda f: (-f.size, f.path))
        groups.append(DuplicateGroup(max(f.size for f in files), files, "", True))
    groups.sort(key=lambda g: -g.recoverable)
    return groups[:limit]

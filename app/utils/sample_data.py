"""Deterministic SAMPLE data used by the Phase 1 interface.

Everything here is temporary: Phase 2 replaces it with real scan results from
SQLite. It is isolated in one module so the swap is a one-line change per page.
"""
from __future__ import annotations

import math
import random
from datetime import datetime, timedelta
from pathlib import PureWindowsPath

from app.core.categorizer import Category, categorize
from app.database.models import DuplicateGroup, FileRecord

_rng = random.Random(7)
NOW = datetime.now().replace(second=0, microsecond=0)
USER = PureWindowsPath("C:/Users/Alex")

_SPEC: dict[Category, dict] = {
    Category.DOCUMENTS: dict(n=120, size=(30e3, 18e6), ext=["pdf", "docx", "xlsx", "txt", "pptx"],
                             base=["Quarterly Report", "Invoice", "Meeting Notes", "Contract Draft", "Resume",
                                   "Tax Summary", "Project Brief", "Budget", "Research Paper", "Lease Agreement"],
                             dirs=["Documents/Work", "Documents/Personal", "Documents/Finance", "Downloads"]),
    Category.IMAGES: dict(n=130, size=(150e3, 9e6), ext=["jpg", "png", "heic", "webp"],
                          base=["IMG", "Screenshot", "Holiday", "Portrait", "Scan"],
                          dirs=["Pictures/Camera Roll", "Pictures/Screenshots", "Downloads"]),
    Category.VIDEOS: dict(n=22, size=(80e6, 3.2e9), ext=["mp4", "mov", "mkv"],
                          base=["Clip", "Screen Recording", "Interview", "Trip Highlights"],
                          dirs=["Videos/Projects", "Videos/Recordings"]),
    Category.AUDIO: dict(n=60, size=(2e6, 60e6), ext=["mp3", "wav", "flac", "m4a"],
                         base=["Voice Memo", "Track", "Podcast Episode", "Session Take"],
                         dirs=["Music/Library", "Music/Voice Memos"]),
    Category.ARCHIVES: dict(n=24, size=(5e6, 1.2e9), ext=["zip", "7z", "rar"],
                            base=["backup", "project-assets", "photos-export", "site-dump"],
                            dirs=["Documents/Backups", "Downloads"]),
    Category.APPLICATIONS: dict(n=16, size=(40e6, 900e6), ext=["exe", "msi"],
                                base=["Setup", "Installer", "Updater", "Driver Pack"], dirs=["Downloads"]),
    Category.CODE: dict(n=70, size=(1e3, 400e3), ext=["py", "js", "ts", "json", "html", "css"],
                        base=["main", "utils", "index", "server", "config", "router", "styles"],
                        dirs=["Projects/atlas", "Projects/site", "Projects/scripts"]),
    Category.OTHER: dict(n=28, size=(1e3, 30e6), ext=["dat", "log", "bin", "tmp"],
                         base=["data", "dump", "cache", "session"], dirs=["Documents/Misc"]),
}


def _make_files() -> list[FileRecord]:
    files: list[FileRecord] = []
    fid = 1
    for cat, s in _SPEC.items():
        lo, hi = s["size"]
        for i in range(s["n"]):
            ext = _rng.choice(s["ext"])
            base = _rng.choice(s["base"])
            name = f"{base} {_rng.randint(100, 9999)}.{ext}" if cat in (Category.IMAGES, Category.AUDIO) \
                else f"{base} {i + 1}.{ext}"
            size = int(math.exp(_rng.uniform(math.log(lo), math.log(hi))))
            age = min(_rng.expovariate(1 / 70), 720)
            modified = NOW - timedelta(days=age, minutes=_rng.randint(0, 1400))
            created = modified - timedelta(days=_rng.uniform(0, 120))
            folder = USER / _rng.choice(s["dirs"])
            files.append(FileRecord(fid, str(folder / name), size, created, modified, categorize(name)))
            fid += 1
    return files


FILES: list[FileRecord] = _make_files()


def duplicate_groups() -> list[DuplicateGroup]:
    spec = [
        (842_000_000, [("Downloads/Wedding Photos.zip", 12), ("Documents/Backups/Wedding Photos.zip", 160)]),
        (4_300_000, [("Pictures/Camera Roll/IMG_4021.jpg", 30), ("Downloads/IMG_4021.jpg", 28),
                     ("Pictures/Screenshots/IMG_4021 (1).jpg", 3)]),
        (1_900_000, [("Documents/Personal/Lease Agreement.pdf", 220), ("Downloads/Lease Agreement (1).pdf", 41)]),
        (92_000_000, [("Downloads/ChromeSetup.exe", 55), ("Downloads/ChromeSetup (1).exe", 20),
                      ("Downloads/ChromeSetup (2).exe", 6)]),
        (48_500_000, [("Music/Library/Podcast Episode 12.mp3", 90), ("Downloads/podcast-ep12.mp3", 64)]),
        (655_000, [("Documents/Finance/Budget 2025.xlsx", 300), ("Documents/Work/Budget 2025 copy.xlsx", 140)]),
    ]
    groups, fid = [], 10_000
    for size, items in spec:
        recs = []
        for rel, age in items:
            mod = NOW - timedelta(days=age, minutes=_rng.randint(0, 900))
            recs.append(FileRecord(fid, str(USER / rel), size, mod - timedelta(days=2), mod, categorize(rel)))
            fid += 1
        groups.append(DuplicateGroup(size, recs))
    return groups


def organizer_inputs() -> list[tuple[str, int, bool]]:
    """(filename, size, destination_already_has_same_name) for a sample Downloads folder."""
    return [
        ("Invoice-2291.pdf", 412_000, False), ("IMG_2201.heic", 3_100_000, False),
        ("Setup_Zoom.exe", 78_000_000, False), ("Lecture Recording.mp4", 640_000_000, False),
        ("podcast-episode.mp3", 41_000_000, False), ("project-assets.zip", 212_000_000, False),
        ("Resume v4.docx", 96_000, True), ("Screenshot 2026-03-14.png", 820_000, False),
        ("notes.txt", 4_200, False), ("DriverUpdate.msi", 156_000_000, False),
        ("vacation-clip.mov", 410_000_000, False), ("data-export.csv", 1_800_000, False),
        ("Budget 2026.xlsx", 310_000, False), ("track-07.flac", 33_000_000, False),
        ("untitled.dat", 18_000, False),
    ]


def trend() -> list[tuple[str, int]]:
    """Monthly total indexed size, ending at the sample library's real total."""
    total = sum(f.size for f in FILES)
    out, m = [], NOW.replace(day=1)
    months = []
    for _ in range(12):
        months.append(m)
        m = (m - timedelta(days=1)).replace(day=1)
    months.reverse()
    for i, mm in enumerate(months):
        frac = 0.58 + 0.42 * (i / 11) ** 1.4 + (0.015 * math.sin(i * 1.7))
        out.append((mm.strftime("%b"), int(total * min(frac, 1.0) if i < 11 else total)))
    return out


ACTIVITY = [
    ("refresh", "Scanned Downloads — 214 files indexed", NOW - timedelta(hours=2)),
    ("layers", "Organized 12 files into Documents and Images", NOW - timedelta(days=1, hours=3)),
    ("trash", "Moved 3 duplicate files to the Recycle Bin", NOW - timedelta(days=3)),
    ("search", "Indexed 48 documents for content search", NOW - timedelta(days=3, hours=5)),
]

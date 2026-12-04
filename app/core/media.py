"""Video probing and visual fingerprints through ffmpeg. No Qt.

ffmpeg comes from the system PATH or, failing that, the ``imageio-ffmpeg`` package (which ships a binary).
"""
from __future__ import annotations

import functools
import logging
import re
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass

log = logging.getLogger(__name__)

SAMPLE_POINTS = (0.12, 0.28, 0.45, 0.62, 0.78, 0.90)   # where in the video frames are compared
_NO_WINDOW = {"creationflags": 0x08000000} if sys.platform == "win32" else {}   # no console flash on Windows


class MissingFFmpeg(RuntimeError):
    pass


@functools.lru_cache(maxsize=1)
def find_ffmpeg() -> str | None:
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


@dataclass(frozen=True)
class VideoProbe:
    duration: float
    width: int
    height: int


_DURATION = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_VIDEO = re.compile(r"Video:.*?\b(\d{2,5})x(\d{2,5})\b")


def parse_probe(stderr: str) -> VideoProbe | None:
    """Pull length and picture size out of ``ffmpeg -i`` output."""
    m = _DURATION.search(stderr)
    if not m:
        return None
    dur = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
    v = _VIDEO.search(stderr)
    return VideoProbe(dur, int(v[1]) if v else 0, int(v[2]) if v else 0)


def probe(path: str, ffmpeg: str, timeout: int = 30) -> VideoProbe | None:
    try:
        out = subprocess.run([ffmpeg, "-hide_banner", "-i", path], stdin=subprocess.DEVNULL, capture_output=True,
                             timeout=timeout, **_NO_WINDOW)
        return parse_probe(out.stderr.decode("utf-8", errors="replace"))
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("Probe failed for %s: %s", path, exc)
        return None


def dhash_from_gray(raw: bytes) -> int | None:
    """64-bit difference hash from a 9x8 grayscale frame. None for flat frames (black, title cards)."""
    if len(raw) != 72 or max(raw) - min(raw) < 24:
        return None
    bits = 0
    for r in range(8):
        row = raw[r * 9:(r + 1) * 9]
        for c in range(8):
            bits = (bits << 1) | (1 if row[c] > row[c + 1] else 0)
    return bits


def frame_hash(path: str, at: float, ffmpeg: str, timeout: int = 40) -> int | None:
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", f"{at:.3f}", "-i", path, "-frames:v", "1",
           "-an", "-sn", "-vf", "scale=9:8:flags=area,format=gray", "-f", "rawvideo", "-"]
    try:
        out = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, **_NO_WINDOW)
        return dhash_from_gray(out.stdout)
    except (OSError, subprocess.SubprocessError) as exc:
        log.debug("Frame grab failed for %s @ %.1fs: %s", path, at, exc)
        return None


def fingerprint(path: str, duration: float, ffmpeg: str, cancel: threading.Event | None = None) -> str:
    """Serialised hashes of frames at fixed fractions of the runtime ('-' where a frame wasn't usable)."""
    parts = []
    for frac in SAMPLE_POINTS:
        if cancel is not None and cancel.is_set():
            break
        h = frame_hash(path, duration * frac, ffmpeg)
        parts.append("-" if h is None else f"{h:016x}")
    return ",".join(parts)


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def parse_fp(fp: str) -> list[int | None]:
    return [None if p == "-" else int(p, 16) for p in fp.split(",")]


def same_video(fp_a: str, fp_b: str, max_dist: int = 10, min_samples: int = 3, min_ratio: float = 0.8) -> bool:
    """True when enough comparable frames look alike. Flat frames never count as evidence either way."""
    pairs = [(a, b) for a, b in zip(parse_fp(fp_a), parse_fp(fp_b)) if a is not None and b is not None]
    if len(pairs) < min_samples:
        return False
    close = sum(hamming(a, b) <= max_dist for a, b in pairs)
    return close / len(pairs) >= min_ratio

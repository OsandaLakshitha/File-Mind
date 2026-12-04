"""File inspection: streaming SHA-256 and best-effort metadata. No Qt."""
from __future__ import annotations

import hashlib
import logging
import os
import threading
from datetime import datetime
from typing import Callable

log = logging.getLogger(__name__)

CHUNK = 8 * 1024 * 1024      # fewer GIL hand-offs between the worker and a busy UI thread
IMAGE_EXTS = {"jpg", "jpeg", "png", "gif", "bmp", "webp", "tif", "tiff", "heic", "ico"}


def sha256_file(path: str, cancel: threading.Event | None = None,
                progress: Callable[[int, int], None] | None = None) -> str | None:
    """Hash a file in 1 MB chunks. Returns None if cancelled. Raises OSError if unreadable."""
    total = os.path.getsize(path)
    h, done = hashlib.sha256(), 0
    with open(path, "rb") as fh:
        while True:
            if cancel is not None and cancel.is_set():
                return None
            chunk = fh.read(CHUNK)
            if not chunk:
                break
            h.update(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    return h.hexdigest()


def quick_hash(path: str, size: int, span: int = 64 * 1024) -> str:
    """Cheap fingerprint (first + last 64 KB) used to rule out files before a full hash."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        h.update(fh.read(span))
        if size > 2 * span:
            fh.seek(-span, os.SEEK_END)
            h.update(fh.read(span))
    return h.hexdigest()


def _exif_rows(img) -> list[tuple[str, str]]:
    from PIL import ExifTags
    rows: list[tuple[str, str]] = []
    try:
        exif = img.getexif()
    except Exception:
        return rows
    if not exif:
        return rows
    tags = ExifTags.TAGS
    base = {tags.get(k, k): v for k, v in exif.items()}
    try:
        sub = {tags.get(k, k): v for k, v in exif.get_ifd(0x8769).items()}
    except Exception:
        sub = {}
    merged = {**base, **sub}
    cam = " ".join(str(merged[k]).strip() for k in ("Make", "Model") if merged.get(k))
    if cam:
        rows.append(("Camera", cam))
    if merged.get("DateTimeOriginal"):
        rows.append(("Taken", str(merged["DateTimeOriginal"])))
    for key, label, fmt in (("ExposureTime", "Exposure", lambda v: f"{float(v):.4g} s"),
                            ("FNumber", "Aperture", lambda v: f"f/{float(v):.2g}"),
                            ("ISOSpeedRatings", "ISO", str),
                            ("FocalLength", "Focal length", lambda v: f"{float(v):.4g} mm")):
        if merged.get(key) is not None:
            try:
                rows.append((label, fmt(merged[key])))
            except Exception:
                pass
    try:
        if exif.get_ifd(0x8825):            # GPS block exists — report presence only, never coordinates
            rows.append(("Location data", "Embedded GPS location present"))
    except Exception:
        pass
    return rows


def read_metadata(path: str, ext: str) -> list[tuple[str, str]]:
    """Available metadata as (label, value) rows. Never raises; returns [] if nothing is available."""
    ext = ext.lower()
    rows: list[tuple[str, str]] = []
    try:
        if ext in IMAGE_EXTS:
            try:
                from PIL import Image
            except ImportError:
                return [("Image details", "Install Pillow to show dimensions and EXIF")]
            with Image.open(path) as img:
                rows.append(("Dimensions", f"{img.width} × {img.height} px"))
                rows.append(("Format", f"{img.format or ext.upper()} · {img.mode}"))
                rows.extend(_exif_rows(img))
        elif ext == "pdf":
            try:
                from pypdf import PdfReader
            except ImportError:
                return [("PDF details", "Install pypdf to show page count")]
            r = PdfReader(path)
            if r.is_encrypted:
                try:
                    r.decrypt("")
                except Exception:
                    return [("Pages", "Encrypted PDF")]
            rows.append(("Pages", str(len(r.pages))))
            meta = r.metadata
            if meta:
                if meta.title:
                    rows.append(("Title", str(meta.title)))
                if meta.author:
                    rows.append(("Author", str(meta.author)))
    except Exception as exc:
        log.debug("Metadata unavailable for %s: %s", path, exc)
    return rows

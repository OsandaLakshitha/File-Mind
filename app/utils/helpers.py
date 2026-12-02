"""Small formatting helpers shared by UI and core."""
from __future__ import annotations

from datetime import datetime


def format_size(n: int | float) -> str:
    """Human readable size using 1024-based units (as Windows Explorer does)."""
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(n)} B"
            return f"{n:.1f} {unit}" if n < 100 else f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def format_date(dt: datetime) -> str:
    return dt.strftime("%d %b %Y, %H:%M")


def relative_time(dt: datetime, now: datetime | None = None) -> str:
    now = now or datetime.now()
    secs = (now - dt).total_seconds()
    if secs < 60:
        return "Just now"
    if secs < 3600:
        return f"{int(secs // 60)} min ago"
    if secs < 86400:
        h = int(secs // 3600)
        return f"{h} hour{'s' if h != 1 else ''} ago"
    d = int(secs // 86400)
    if d == 1:
        return "Yesterday"
    if d < 30:
        return f"{d} days ago"
    if d < 365:
        m = d // 30
        return f"{m} month{'s' if m != 1 else ''} ago"
    return dt.strftime("%d %b %Y")

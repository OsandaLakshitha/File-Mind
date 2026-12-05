"""Persistent user settings (JSON) and application paths."""
from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

log = logging.getLogger(__name__)

APP_NAME = "FileMind"
APP_VERSION = "0.4.2"

DEFAULT_DESTINATIONS: dict[str, str] = {
    "documents": "Documents",
    "images": "Images",
    "videos": "Videos",
    "audio": "Audio",
    "archives": "Archives",
    "installers": "Installers",
    "other": "Other",
}


def data_dir() -> Path:
    """Per-user writable data directory (settings, database, logs)."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    path = base / APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def logs_dir() -> Path:
    path = data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def database_path() -> Path:
    return data_dir() / "filemind.db"


@dataclass
class Settings:
    theme: str = "system"                 # light | dark | system
    startup_page: str = "home"            # home | last
    last_page: str = "home"
    default_scan_dir: str = str(Path.home() / "Downloads")
    exclusions: str = "node_modules\n.git\n$RECYCLE.BIN\nSystem Volume Information"
    max_index_size_mb: int = 25
    background_scanning: bool = False     # reserved: live file watching arrives in Phase 5
    index_contents: bool = True           # index PDF/DOCX/TXT text after each scan
    conflict_behavior: str = "keep_both"  # keep_both | skip   (never overwrite)
    confirm_moves: bool = True
    destinations: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_DESTINATIONS))


_settings: Settings | None = None
_path_override: Path | None = None


def _settings_path() -> Path:
    return _path_override or data_dir() / "settings.json"


def load_settings(path: Path | None = None) -> Settings:
    """Load settings from disk, falling back to defaults on any problem."""
    global _settings, _path_override
    if path is not None:
        _path_override = path
    s = Settings()
    p = _settings_path()
    try:
        if p.exists():
            raw = json.loads(p.read_text(encoding="utf-8"))
            known = {f.name for f in fields(Settings)}
            for key, value in raw.items():
                if key in known:
                    setattr(s, key, value)
            s.destinations = {**DEFAULT_DESTINATIONS, **(s.destinations or {})}
    except (OSError, ValueError) as exc:
        log.warning("Could not read settings (%s); using defaults", exc)
    _settings = s
    return s


def get_settings() -> Settings:
    return _settings if _settings is not None else load_settings()


def save_settings() -> None:
    """Atomic write so a crash can never leave a half-written settings file."""
    p = _settings_path()
    tmp = p.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(asdict(get_settings()), indent=2), encoding="utf-8")
        os.replace(tmp, p)
    except OSError as exc:
        log.error("Could not save settings: %s", exc)

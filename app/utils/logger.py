"""Application logging: rotating file + console."""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler

from app.utils.config import logs_dir


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    root = logging.getLogger()
    if any(getattr(h, "_filemind", False) for h in root.handlers):
        return logging.getLogger("filemind")
    root.setLevel(level)
    fmt = logging.Formatter("%(asctime)s  %(levelname)-7s %(name)s: %(message)s")
    try:
        fh = RotatingFileHandler(logs_dir() / "filemind.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        fh.setFormatter(fmt)
        fh._filemind = True  # type: ignore[attr-defined]
        root.addHandler(fh)
    except OSError:
        pass
    ch = logging.StreamHandler(sys.stderr)
    ch.setFormatter(fmt)
    root.addHandler(ch)

    def _hook(exc_type, exc, tb):
        logging.getLogger("filemind").critical("Unhandled exception", exc_info=(exc_type, exc, tb))
        sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = _hook
    return logging.getLogger("filemind")

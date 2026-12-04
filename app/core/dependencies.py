"""Optional components FileMind relies on, and a plain-language way to report what's missing."""
from __future__ import annotations

import importlib
from dataclasses import dataclass


@dataclass(frozen=True)
class Component:
    import_name: str
    pip_name: str
    purpose: str

    @property
    def available(self) -> bool:
        if self.import_name == "imageio_ffmpeg":          # a system-wide ffmpeg works just as well
            from app.core import media
            return media.find_ffmpeg() is not None
        try:
            importlib.import_module(self.import_name)
            return True
        except ImportError:
            return False


COMPONENTS = (
    Component("send2trash", "send2trash", "moving files to the Recycle Bin"),
    Component("pypdf", "pypdf", "searching inside PDFs and showing page counts"),
    Component("PIL", "Pillow", "image dimensions and EXIF details"),
    Component("imageio_ffmpeg", "imageio-ffmpeg", "finding the same video saved as different files (needs ffmpeg)"),
)


def missing() -> list[Component]:
    return [c for c in COMPONENTS if not c.available]


def install_hint(items: list[Component] | None = None) -> str:
    names = " ".join(c.pip_name for c in (items if items is not None else missing()))
    return f"python -m pip install {names}" if names else ""

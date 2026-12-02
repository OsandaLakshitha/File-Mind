"""Extension-based file categorisation. Extensible via ``Categorizer.register``."""
from __future__ import annotations

from enum import Enum
from pathlib import Path


class Category(str, Enum):
    DOCUMENTS = "documents"
    IMAGES = "images"
    VIDEOS = "videos"
    AUDIO = "audio"
    ARCHIVES = "archives"
    APPLICATIONS = "applications"
    CODE = "code"
    OTHER = "other"

    @property
    def label(self) -> str:
        return self.value.capitalize()


_DEFAULTS: dict[Category, tuple[str, ...]] = {
    Category.DOCUMENTS: ("pdf", "doc", "docx", "txt", "rtf", "odt", "xls", "xlsx", "csv", "ppt", "pptx", "md", "epub"),
    Category.IMAGES: ("jpg", "jpeg", "png", "gif", "bmp", "webp", "heic", "tif", "tiff", "svg", "ico", "raw"),
    Category.VIDEOS: ("mp4", "mov", "mkv", "avi", "wmv", "webm", "m4v", "flv"),
    Category.AUDIO: ("mp3", "wav", "flac", "aac", "m4a", "ogg", "wma"),
    Category.ARCHIVES: ("zip", "rar", "7z", "tar", "gz", "bz2", "xz", "iso"),
    Category.APPLICATIONS: ("exe", "msi", "msix", "appx"),
    Category.CODE: ("py", "js", "ts", "tsx", "jsx", "json", "html", "css", "c", "cpp", "h", "java", "cs", "go",
                    "rs", "rb", "php", "sh", "ps1", "bat", "sql", "yml", "yaml", "xml", "toml"),
}


class Categorizer:
    def __init__(self) -> None:
        self._map: dict[str, Category] = {}
        for cat, exts in _DEFAULTS.items():
            self.register(cat, exts)

    def register(self, category: Category, extensions) -> None:
        """Add or override extension mappings (extension without the dot)."""
        for ext in extensions:
            self._map[ext.lower().lstrip(".")] = category

    def categorize(self, name: str | Path) -> Category:
        ext = Path(str(name)).suffix.lstrip(".").lower()
        return self._map.get(ext, Category.OTHER)


default_categorizer = Categorizer()


def categorize(name: str | Path) -> Category:
    return default_categorizer.categorize(name)

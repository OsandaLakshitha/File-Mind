"""Text extraction for content indexing. Only PDF, DOCX and plain text — never arbitrary binaries."""
from __future__ import annotations

import html
import logging
import re
import zipfile

log = logging.getLogger(__name__)

TEXT_EXTS = ("txt", "md", "csv")
INDEXABLE_EXTS = ("pdf", "docx") + TEXT_EXTS
MAX_CHARS = 1_000_000
MAX_PDF_PAGES = 300
_MAX_XML = 64 * 1024 * 1024


class ExtractionError(Exception):
    """The file can't be turned into searchable text (encrypted, binary, no text layer, ...)."""


class MissingDependency(ExtractionError):
    """An optional package is not installed. Not the file's fault, so it must be retried later."""

    def __init__(self, package: str) -> None:
        super().__init__(f"{package} is not installed")
        self.package = package


def extract_text(path: str, ext: str) -> str:
    ext = ext.lower()
    if ext in TEXT_EXTS:
        return _plain(path)
    if ext == "docx":
        return _docx(path)
    if ext == "pdf":
        return _pdf(path)
    raise ExtractionError("unsupported type")


def _plain(path: str) -> str:
    with open(path, "rb") as fh:
        data = fh.read(4 * 1024 * 1024)
    if b"\x00" in data[:8192] and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise ExtractionError("binary content")
    for bom, enc in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if data.startswith(bom):
            return data.decode(enc, errors="replace")[:MAX_CHARS]
    return data.decode("utf-8", errors="replace")[:MAX_CHARS]


_P_END, _TAG = re.compile(r"</w:p>|<w:br\s*/>|<w:tab\s*/>"), re.compile(r"<[^>]+>")


def _docx(path: str) -> str:
    try:
        with zipfile.ZipFile(path) as z:
            info = z.getinfo("word/document.xml")
            if info.file_size > _MAX_XML:
                raise ExtractionError("document too large")
            xml = z.read(info).decode("utf-8", errors="replace")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise ExtractionError(f"not a readable DOCX ({exc})") from exc
    # Regex instead of an XML parser: immune to entity-expansion tricks in hostile files.
    xml = _P_END.sub("\n", xml)
    return html.unescape(_TAG.sub("", xml))[:MAX_CHARS]


def _pdf(path: str) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise MissingDependency("pypdf") from exc
    try:
        r = PdfReader(path)
        if r.is_encrypted:
            try:
                if not r.decrypt(""):
                    raise ExtractionError("encrypted PDF")
            except ExtractionError:
                raise
            except Exception as exc:
                raise ExtractionError("encrypted PDF") from exc
        parts, n = [], 0
        for page in r.pages[:MAX_PDF_PAGES]:
            try:
                t = page.extract_text() or ""
            except Exception:
                continue
            parts.append(t)
            n += len(t)
            if n >= MAX_CHARS:
                break
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError(f"unreadable PDF ({type(exc).__name__})") from exc
    text = "\n".join(parts).strip()
    if not text:
        raise ExtractionError("no text layer (scanned PDF?)")
    return text[:MAX_CHARS]

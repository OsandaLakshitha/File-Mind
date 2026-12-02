import json
from datetime import datetime, timedelta

from app.core.categorizer import Categorizer, Category, categorize
from app.core.storage_analyzer import category_totals, folder_totals
from app.database.models import DuplicateGroup, FileRecord
from app.utils import config
from app.utils.helpers import format_size, relative_time


def test_categorize_common_extensions():
    assert categorize("a/b/Report.PDF") == Category.DOCUMENTS
    assert categorize("photo.heic") == Category.IMAGES
    assert categorize("setup.exe") == Category.APPLICATIONS
    assert categorize("main.py") == Category.CODE
    assert categorize("mystery.xyz") == Category.OTHER
    assert categorize("noextension") == Category.OTHER


def test_categorizer_is_extensible():
    c = Categorizer()
    assert c.categorize("model.blend") == Category.OTHER
    c.register(Category.IMAGES, [".blend"])
    assert c.categorize("model.blend") == Category.IMAGES


def test_format_size():
    assert format_size(0) == "0 B"
    assert format_size(1536) == "1.5 KB"
    assert format_size(5 * 1024**3) == "5.0 GB"


def test_relative_time():
    now = datetime(2026, 1, 10, 12, 0)
    assert relative_time(now - timedelta(minutes=5), now) == "5 min ago"
    assert relative_time(now - timedelta(days=1, hours=1), now) == "Yesterday"


def _rec(i, path, size, cat):
    t = datetime(2026, 1, 1)
    return FileRecord(i, path, size, t, t, cat)


def test_analyzer():
    files = [_rec(1, r"C:\a\x.pdf", 100, Category.DOCUMENTS), _rec(2, r"C:\a\y.pdf", 50, Category.DOCUMENTS),
             _rec(3, r"C:\b\z.mp4", 900, Category.VIDEOS)]
    t = category_totals(files)
    assert t[Category.DOCUMENTS] == (2, 150) and t[Category.VIDEOS] == (1, 900) and t[Category.AUDIO] == (0, 0)
    assert folder_totals(files, 1) == [("C:\\b", 900)]


def test_duplicate_group_recoverable():
    f = [_rec(i, rf"C:\d\{i}.bin", 10, Category.OTHER) for i in range(3)]
    assert DuplicateGroup(10, f).recoverable == 20


def test_settings_roundtrip_and_corruption(tmp_path):
    p = tmp_path / "settings.json"
    s = config.load_settings(p)
    s.theme = "dark"
    s.destinations["images"] = "Pics"
    config.save_settings()
    s2 = config.load_settings(p)
    assert s2.theme == "dark" and s2.destinations["images"] == "Pics" and "audio" in s2.destinations
    p.write_text("{not json")
    assert config.load_settings(p).theme == "system"      # falls back safely
    p.write_text(json.dumps({"theme": "light", "unknown_key": 1}))
    assert config.load_settings(p).theme == "light"       # ignores unknown keys

import os
import subprocess
import threading

import pytest

from app.core import media
from app.core.duplicate_detector import build_removal_plan
from app.core.scanner import ScanOptions, Scanner
from app.core.video_matcher import VideoMatcher, candidate_pairs, similar_groups
from app.database.database import Database

FF = media.find_ffmpeg()
needs_ffmpeg = pytest.mark.skipif(FF is None, reason="ffmpeg not available")


# ------------------------------------------------------------- pure logic
def test_parse_probe():
    err = ("  Duration: 00:42:10.50, start: 0.000000, bitrate: 1650 kb/s\n"
           "  Stream #0:0(und): Video: h264 (High) (avc1 / 0x31637661), yuv420p(progressive), 1920x1080 "
           "[SAR 1:1 DAR 16:9], 23.98 fps\n")
    p = media.parse_probe(err)
    assert (p.duration, p.width, p.height) == (2530.5, 1920, 1080)
    assert media.parse_probe("Duration: N/A, bitrate: N/A") is None
    assert media.parse_probe("garbage") is None


def test_same_video_rules():
    a = "ff00ff00ff00ff00," * 5 + "ff00ff00ff00ff00"
    near = ",".join(["ff00ff00ff00ff01"] * 6)               # 1 bit off per frame
    far = ",".join(["00ff00ff00ff00ff"] * 6)
    assert media.same_video(a, near) and not media.same_video(a, far)
    assert not media.same_video("-,-,-,-,-,-", "-,-,-,-,-,-")                       # flat frames prove nothing
    assert not media.same_video("ff00ff00ff00ff00,-,-,-,-,-", "ff00ff00ff00ff00,-,-,-,-,-")   # too few samples
    mixed = ",".join(["ff00ff00ff00ff00"] * 3 + ["00ff00ff00ff00ff"] * 3)
    assert not media.same_video(a, mixed)                                           # half the frames differ


def test_dhash_ignores_flat_frames():
    assert media.dhash_from_gray(bytes([10] * 72)) is None
    assert media.dhash_from_gray(bytes([10, 200] * 36)) is not None
    assert media.dhash_from_gray(b"short") is None


def test_candidate_pairs_by_length():
    infos = [(1, 1000.0, None), (2, 1001.5, None), (3, 1500.0, None), (4, 30.0, None), (5, 31.0, None)]
    assert sorted(candidate_pairs(infos)) == [(1, 2), (4, 5)]


# ------------------------------------------------------------- real videos
def gen(path, *args):
    subprocess.run([FF, "-hide_banner", "-loglevel", "error", "-y", *args, str(path)], check=True)


@pytest.fixture
def library(tmp_path):
    root = tmp_path / "Shows"
    (root / "A").mkdir(parents=True)
    (root / "B").mkdir()
    gen(root / "A/Series S01E01.mp4", "-f", "lavfi", "-i", "testsrc=duration=10:size=640x360:rate=25",
        "-c:v", "libx264", "-crf", "20", "-pix_fmt", "yuv420p")
    gen(root / "B/totally different name.mkv", "-i", str(root / "A/Series S01E01.mp4"), "-vf", "scale=320:180",
        "-c:v", "libx264", "-crf", "35")
    gen(root / "A/other episode.mp4", "-f", "lavfi", "-i", "mandelbrot=size=640x360:rate=25", "-t", "10",
        "-c:v", "libx264", "-pix_fmt", "yuv420p")
    gen(root / "B/black.mp4", "-f", "lavfi", "-i", "color=c=black:s=640x360:d=10:r=25", "-c:v", "libx264")
    gen(root / "B/black copy.mp4", "-f", "lavfi", "-i", "color=c=black:s=640x360:d=10:r=25", "-c:v", "libx264")
    gen(root / "A/short clip.mp4", "-f", "lavfi", "-i", "testsrc=duration=4:size=640x360:rate=25", "-c:v", "libx264")
    (root / "notes.txt").write_text("not a video")
    db = Database(tmp_path / "v.db")
    Scanner(db).scan(str(root), ScanOptions([]), threading.Event())
    return db, root


@needs_ffmpeg
def test_same_video_found_across_names_containers_and_quality(library):
    db, root = library
    res = VideoMatcher(db).run(threading.Event())
    assert res.ok and res.groups == 1 and res.videos == 2
    (g,) = similar_groups(db)
    assert g.similar and {f.name for f in g.files} == {"Series S01E01.mp4", "totally different name.mkv"}
    assert g.files[0].size >= g.files[1].size and g.size == g.files[0].size
    assert g.recoverable == g.files[1].size                      # everything but the largest copy
    info = db.video_info_map([f.id for f in g.files])
    assert {(round(d), w, h) for d, w, h in info.values()} == {(10, 640, 360), (10, 320, 180)}


@needs_ffmpeg
def test_only_same_length_videos_are_compared_and_results_are_cached(library):
    db, root = library
    r1 = VideoMatcher(db).run(threading.Event())
    assert r1.probed == 6
    # "short clip" (4 s) has no same-length partner, so it was never fingerprinted
    short = next(f for f in db.query_files(limit=50) if f.name == "short clip.mp4")
    assert dict((i, fp) for i, _d, fp in db.video_infos())[short.id] is None
    r2 = VideoMatcher(db).run(threading.Event())
    assert r2.probed == 0 and r2.fingerprinted == 0 and r2.groups == 1       # nothing redone


@needs_ffmpeg
def test_black_videos_are_never_matched(library):
    db, root = library
    VideoMatcher(db).run(threading.Event())
    assert not any("black" in f.name for g in similar_groups(db) for f in g.files)


@needs_ffmpeg
def test_cancel_leaves_no_partial_fingerprints(library):
    db, root = library
    ev = threading.Event()
    ev.set()
    r = VideoMatcher(db).run(ev)
    assert r.cancelled and r.groups == 0


@needs_ffmpeg
def test_removal_plan_marks_similar_groups_and_keeps_one(library):
    db, root = library
    VideoMatcher(db).run(threading.Event())
    (g,) = similar_groups(db)
    plan = build_removal_plan([(g, {f.id for f in g.files})])        # try to remove everything
    assert plan.count == 0 and plan.problems
    plan = build_removal_plan([(g, {g.files[1].id})])
    assert plan.count == 1 and plan.has_similar and plan.groups[0].keep[0].id == g.files[0].id


def test_missing_ffmpeg_is_explained(tmp_path, monkeypatch):
    db = Database(tmp_path / "x.db")
    monkeypatch.setattr(media, "find_ffmpeg", lambda: None)
    with pytest.raises(media.MissingFFmpeg, match="imageio-ffmpeg"):
        VideoMatcher(db, ffmpeg=None).run(threading.Event())

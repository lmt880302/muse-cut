"""Tests for muse_cut.core.export.

Uses the real dataclasses from muse_cut.core.models when available;
otherwise falls back to simple stub objects with to_dict() compatible
with the SPEC contract.
"""
import csv
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    from muse_cut.core.models import (
        MediaItem, ProjectSettings, Segment, SubtitleCue, TimelineClip,
    )
except Exception:  # models.py not present yet: SPEC-compatible stubs
    from dataclasses import dataclass, field, fields

    def _mk(name, spec):
        def to_dict(self):
            return {f.name: getattr(self, f.name) for f in fields(self)}
        cls = dataclass(type(name, (), {"__annotations__": {k: v[0] for k, v in spec.items()},
                                        "to_dict": to_dict, **{k: v[1] for k, v in spec.items()}}))
        return cls

    MediaItem = _mk("MediaItem", {
        "id": (str, ""), "path": (str, ""), "filename": (str, ""),
        "duration": (float, 0.0), "width": (int, 0), "height": (int, 0),
        "fps": (float, 0.0), "capture_date": (object, None),
        "capture_source": (str, "unknown"), "subtitle_enabled": (bool, False),
        "subtitle_lang": (str, "auto"), "sort_order": (int, 0), "missing": (bool, False)})
    Segment = _mk("Segment", {
        "id": (str, ""), "media_id": (str, ""), "start": (float, 0.0),
        "end": (float, 0.0), "kind": (str, "scene"), "decision": (str, "REVIEW"),
        "reason": (str, ""), "manual": (bool, False)})
    SubtitleCue = _mk("SubtitleCue", {
        "id": (str, ""), "media_id": (str, ""), "start": (float, 0.0),
        "end": (float, 0.0), "text": (str, "")})
    TimelineClip = _mk("TimelineClip", {
        "id": (str, ""), "media_id": (str, ""), "source_in": (float, 0.0),
        "source_out": (float, 0.0), "order": (int, 0)})
    ProjectSettings = _mk("ProjectSettings", {
        "silence_db": (float, -35.0), "silence_min": (float, 1.5),
        "silence_buffer": (float, 0.2), "scene_threshold": (float, 27.0),
        "whisper_model": (str, "small"), "export_dir": (str, "")})

from muse_cut.core.export import (  # noqa: E402
    build_capcut_draft, export_project, make_minimal_test_project,
    retime_cues_local,
)


def fake_project():
    media = [
        MediaItem(id="m1", path=r"C:\Videos\clip_a.mp4", filename="clip_a.mp4",
                  duration=20.0, width=1920, height=1080, fps=30.0,
                  capture_date="2026-01-02T09:30:00+08:00",
                  capture_source="metadata", subtitle_enabled=True, sort_order=0),
        MediaItem(id="m2", path=r"C:\Videos\clip_b.mp4", filename="clip_b.mp4",
                  duration=10.0, width=1920, height=1080, fps=30.0,
                  capture_date="2026-01-03T15:45:00+08:00",
                  capture_source="file", subtitle_enabled=True, sort_order=1),
    ]
    # Deliberately out of order in the list; order field decides.
    clips = [
        TimelineClip(id="c2", media_id="m2", source_in=1.0, source_out=4.0, order=1),
        TimelineClip(id="c1", media_id="m1", source_in=2.0, source_out=7.5, order=0),
    ]
    cues = [
        SubtitleCue(id="s1", media_id="m1", start=2.5, end=4.5, text="第一句"),
        SubtitleCue(id="s2", media_id="m1", start=10.0, end=11.0, text="被剪掉"),
        SubtitleCue(id="s3", media_id="m2", start=1.5, end=3.0, text="第二句"),
        SubtitleCue(id="s4", media_id="m1", start=7.0, end=9.0, text="跨界裁切"),
    ]
    segments = [
        Segment(id="g1", media_id="m1", start=2.0, end=7.5, kind="scene",
                decision="KEEP", reason="保留"),
        Segment(id="g2", media_id="m1", start=7.5, end=20.0, kind="silence",
                decision="REMOVE", reason="靜音"),
    ]
    return media, clips, cues, segments, ProjectSettings()


def test_retime_local():
    media, clips, cues, _, _ = fake_project()
    out = retime_cues_local(cues, clips)
    texts = [c["text"] for c in out]
    assert texts == ["第一句", "跨界裁切", "第二句"]  # removed cue dropped
    assert (out[0]["start"], out[0]["end"]) == (0.5, 2.5)
    assert (out[0]["original_start"], out[0]["original_end"]) == (2.5, 4.5)
    # clipped at clip out 7.5 -> timeline 5.0..5.5
    assert (out[1]["start"], out[1]["end"]) == (5.0, 5.5)
    # second clip starts at timeline 5.5, cue 1.5..3.0 in source (in=1.0)
    assert (out[2]["start"], out[2]["end"]) == (6.0, 7.5)


def test_build_capcut_draft_structure():
    media, clips, cues, _, _ = fake_project()
    cues_tl = retime_cues_local(cues, clips)
    draft = build_capcut_draft(media, clips, cues_tl, "Test Project")
    assert draft["name"] == "Test Project"
    assert draft["canvas_config"] == {"background": None, "height": 1080,
                                      "ratio": "16:9", "width": 1920}
    assert draft["fps"] == 30
    assert draft["duration"] == 8_500_000  # 5.5 + 3.0 seconds in us
    assert draft["platform"]["app_source"] == "cc"
    assert draft["platform"]["app_version"] == "6.0.1"

    videos = draft["materials"]["videos"]
    assert [v["material_name"] for v in videos] == ["clip_a.mp4", "clip_b.mp4"]
    assert videos[0]["path"] == r"C:\Videos\clip_a.mp4"  # windows path untouched
    assert videos[0]["duration"] == 20_000_000
    assert (videos[0]["width"], videos[0]["height"]) == (1920, 1080)
    assert videos[0]["local_material_id"]

    video_track, text_track = draft["tracks"]
    assert video_track["type"] == "video" and text_track["type"] == "text"
    segs = video_track["segments"]
    assert [s["material_id"] for s in segs] == [videos[0]["id"], videos[1]["id"]]
    assert segs[0]["source_timerange"] == {"start": 2_000_000, "duration": 5_500_000}
    assert segs[0]["target_timerange"] == {"start": 0, "duration": 5_500_000}
    assert segs[1]["source_timerange"] == {"start": 1_000_000, "duration": 3_000_000}
    assert segs[1]["target_timerange"] == {"start": 5_500_000, "duration": 3_000_000}
    for seg in segs:  # companion refs resolve into materials
        all_ids = {m["id"] for items in draft["materials"].values() for m in items}
        assert set(seg["extra_material_refs"]) <= all_ids
        assert seg["clip"]["transform"] == {"x": 0.0, "y": 0.0}

    texts = draft["materials"]["texts"]
    assert len(texts) == len(text_track["segments"]) == 3
    first = json.loads(texts[0]["content"])  # JSON-in-JSON
    assert first["text"] == "第一句"
    # range is UTF-16-LE byte offsets: 3 CJK chars = 6 bytes
    assert first["styles"][0]["range"] == [0, 6]
    assert text_track["segments"][0]["target_timerange"] == {
        "start": 500_000, "duration": 2_000_000}
    assert text_track["segments"][0]["clip"]["transform"]["y"] == -0.8


def test_export_project_files(tmp_path):
    media, clips, cues, segments, settings = fake_project()
    paths = export_project(tmp_path, "My Project", media, clips, cues, segments, settings)
    root = tmp_path / "My Project"
    expected = [
        root / "CapCut_Project" / "draft_content.json",
        root / "CapCut_Project" / "draft_meta_info.json",
        root / "CapCut_Project" / "README_UNVERIFIED.txt",
        root / "Subtitles" / "subtitles_timeline.srt",
        root / "Subtitles" / "subtitles_original.srt",
        root / "Subtitles" / "subtitles.csv",
        root / "clips_timeline.csv",
        root / "project.json",
        root / "edit_decisions.json",
        root / "timeline.xml",
        root / "timeline.edl",
    ]
    for p in expected:
        assert p.is_file(), p
    assert Path(paths["draft_content"]) == expected[0]

    draft = json.loads(expected[0].read_text(encoding="utf-8"))
    meta = json.loads(expected[1].read_text(encoding="utf-8"))
    assert meta["draft_id"] == draft["id"]
    assert meta["draft_name"] == "My Project"
    assert meta["tm_duration"] == draft["duration"] == 8_500_000
    group0 = next(g for g in meta["draft_materials"] if g["type"] == 0)
    assert [e["file_Path"] for e in group0["value"]] == [
        r"C:\Videos\clip_a.mp4", r"C:\Videos\clip_b.mp4"]
    # local_material_id links meta entries to timeline materials
    assert [e["id"] for e in group0["value"]] == [
        v["local_material_id"] for v in draft["materials"]["videos"]]

    assert "未經驗證" in expected[2].read_text(encoding="utf-8")

    srt_tl = expected[3].read_text(encoding="utf-8")
    assert "00:00:00,500 --> 00:00:02,500" in srt_tl
    assert "00:00:06,000 --> 00:00:07,500" in srt_tl
    assert "被剪掉" not in srt_tl
    srt_orig = expected[4].read_text(encoding="utf-8")
    assert "00:00:02,500 --> 00:00:04,500" in srt_orig
    assert "被剪掉" in srt_orig  # original timing keeps everything

    rows = list(csv.DictReader(expected[5].open(encoding="utf-8")))
    assert len(rows) == 3
    assert rows[0]["timeline_start"] == "0.500"
    assert rows[0]["original_start"] == "2.500"
    assert rows[0]["filename"] == "clip_a.mp4"

    clip_rows = list(csv.DictReader(expected[6].open(encoding="utf-8")))
    assert [r["filename"] for r in clip_rows] == ["clip_a.mp4", "clip_b.mp4"]
    assert clip_rows[0]["timeline_start"] == "0.000"
    assert clip_rows[1]["timeline_start"] == "5.500"
    assert clip_rows[1]["capture_date"] == "2026-01-03T15:45:00+08:00"

    project = json.loads(expected[7].read_text(encoding="utf-8"))
    assert project["capcut_draft_verified"] is False
    assert project["timeline_duration"] == 8.5
    decisions = json.loads(expected[8].read_text(encoding="utf-8"))
    assert decisions["summary"] == {"KEEP": 1, "REMOVE": 1}

    xml_root = ET.parse(expected[9]).getroot()  # well-formed
    assert xml_root.tag == "xmeml"
    clipitems = xml_root.findall(".//video/track/clipitem")
    assert len(clipitems) == 2
    assert clipitems[0].findtext("in") == "60"    # 2.0s @30fps
    assert clipitems[0].findtext("out") == "225"  # 7.5s
    assert clipitems[1].findtext("start") == "165"  # 5.5s on timeline
    assert "clip_a.mp4" in clipitems[0].findtext("file/pathurl")

    edl = expected[10].read_text(encoding="utf-8")
    assert "TITLE: My Project" in edl and "FCM: NON-DROP FRAME" in edl
    assert "00:00:02:00 00:00:07:15 00:00:00:00 00:00:05:15" in edl
    assert "* FROM CLIP NAME: clip_b.mp4" in edl


def test_make_minimal_test_project(tmp_path):
    paths = make_minimal_test_project(
        tmp_path, [r"D:\Test\a.mp4", r"D:\Test\b.mp4"])
    draft = json.loads(Path(paths["draft_content"]).read_text(encoding="utf-8"))
    segs = draft["tracks"][0]["segments"]
    assert len(segs) == 2
    # different in/out and lengths by design
    assert segs[0]["source_timerange"] == {"start": 2_000_000, "duration": 5_500_000}
    assert segs[1]["source_timerange"] == {"start": 1_000_000, "duration": 3_000_000}
    project = json.loads(Path(paths["project_json"]).read_text(encoding="utf-8"))
    dates = [m["capture_date"] for m in project["media"]]
    assert dates[0] != dates[1]

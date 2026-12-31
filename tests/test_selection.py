"""SelectionSet + quick-cut (快速初剪) pure-logic tests."""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from muse_cut.core import quickcut
from muse_cut.core.db import ProjectDB
from muse_cut.core.models import MediaItem, ProjectSettings
from muse_cut.core.quickcut import QuickCutSettings
from muse_cut.core.selection import SelectionSet


def media(mid, duration, date="", name=None):
    return MediaItem(id=mid, filename=name or f"{mid}.mp4",
                     duration=duration, capture_date=date or None)


# ------------------------------------------------------------- SelectionSet
def test_add_clamp_and_min_length():
    sel = SelectionSet()
    assert sel.add("m1", -5, 100, duration=60).end == 60
    assert sel.add("m2", 10, 10.05, duration=60) is None      # too short
    assert sel.add("m2", 20, 15, duration=60).start == 15    # reversed swap
    assert len(sel) == 2


def test_merge_overlapping_and_adjacent_same_media_only():
    sel = SelectionSet()
    sel.add("m1", 0, 5)
    sel.add("m2", 3, 8)                 # different media: no merge
    merged = sel.add("m1", 4.9, 9)      # overlaps first
    assert len(sel) == 2
    assert (merged.start, merged.end) == (0, 9)
    assert sel.ranges[0].id == merged.id  # earliest position kept
    sel.add("m1", 9.03, 12)             # adjacent within merge_gap
    assert len(sel) == 2 and sel.ranges[0].end == 12


def test_remove_move_reorder_and_total():
    sel = SelectionSet()
    a = sel.add("m1", 0, 3)
    b = sel.add("m1", 10, 13)
    c = sel.add("m2", 0, 2)
    assert sel.total_duration() == 8
    assert sel.total_duration("m1") == 6
    assert sel.move_down(a.id) and [r.id for r in sel] == [b.id, a.id, c.id]
    assert sel.move_up(a.id) and [r.id for r in sel] == [a.id, b.id, c.id]
    assert sel.move(c.id, 0) and sel.ranges[0].id == c.id
    assert not sel.move_up(c.id)
    assert sel.remove(b.id) and not sel.remove("nope")
    assert [r.order for r in sel] == [0, 1]


def test_update_merges_and_rejects_too_short():
    sel = SelectionSet()
    a = sel.add("m1", 0, 3)
    b = sel.add("m1", 10, 13)
    assert sel.update(b.id, 10, 10.01) is None
    assert sel.get(b.id).end == 13                       # unchanged
    merged = sel.update(b.id, 2.5, 13)                   # now overlaps a
    assert len(sel) == 1 and (merged.start, merged.end) == (0, 13)


def test_persistence_roundtrip_and_timeline_clips():
    sel = SelectionSet()
    sel.add("m2", 5, 8.25)
    sel.add("m1", 0, 3)
    restored = SelectionSet.from_dict(sel.to_dict())
    assert [(r.media_id, r.start, r.end, r.order) for r in restored] == \
        [(r.media_id, r.start, r.end, r.order) for r in sel]
    clips = restored.to_timeline_clips()
    assert [(c.media_id, c.source_in, c.source_out, c.order) for c in clips] == \
        [("m2", 5, 8.25, 0), ("m1", 0, 3, 1)]            # chosen order kept
    assert SelectionSet.from_dict(None).ranges == []
    assert SelectionSet.from_dict({"ranges": [{"media_id": "x",
                                               "start": 5, "end": 5}]}).ranges == []


# ---------------------------------------------------------------- quick cut
def test_quickcut_long_video_multiple_picks():
    sel = quickcut.quick_cut([media("long", 60, "2026-01-01")])
    picks = [(r.start, r.end) for r in sel]
    assert len(picks) == 4                                # one per ~15s
    for start, end in picks:
        assert 3.0 <= end - start <= 3.5
        assert start >= 0.5 and end <= 59.5               # handles skipped
    for (_, prev_end), (start, _) in zip(picks, picks[1:]):
        assert start >= prev_end                          # no overlap


def test_quickcut_short_and_tiny_videos():
    sel = quickcut.quick_cut([
        media("tiny", 2.0, "2026-01-01"),
        media("exact", 3.4, "2026-01-02"),
        media("slightly", 4.0, "2026-01-03"),
        media("ten", 10.0, "2026-01-04"),
        media("zero", 0.0, "2026-01-05"),
    ])
    by_id = {r.media_id: r for r in sel}
    assert (by_id["tiny"].start, by_id["tiny"].end) == (0, 2.0)   # whole
    assert (by_id["exact"].start, by_id["exact"].end) == (0, 3.4)  # whole
    assert 3.0 <= by_id["slightly"].duration <= 3.5
    assert by_id["slightly"].start >= 0.5
    assert 3.0 <= by_id["ten"].duration <= 3.5
    assert "zero" not in by_id
    assert len(sel) == 4


def test_quickcut_chronological_order():
    sel = quickcut.quick_cut([
        media("c", 30, "2026-01-03"),
        media("a", 30, "2026-01-01"),
        media("b2", 30, "2026-01-02", name="b2.mp4"),
        media("b1", 30, "2026-01-02", name="b1.mp4"),
        media("nodate", 30, ""),
    ])
    order = []
    for r in sel:
        if r.media_id not in order:
            order.append(r.media_id)
    assert order == ["a", "b1", "b2", "c", "nodate"]


def test_quickcut_max_per_video_and_spacing():
    settings = QuickCutSettings(max_per_video=2)
    assert quickcut.clip_count(600, settings) == 2
    assert quickcut.clip_count(600, QuickCutSettings(spacing=60)) == 10
    assert quickcut.clip_count(600, QuickCutSettings(spacing=5)) <= 600 // 3
    sel = quickcut.quick_cut([media("long", 600)], settings)
    assert len(sel) == 2


def test_quickcut_custom_length_range():
    settings = QuickCutSettings(min_len=5.0, max_len=6.0)
    sel = quickcut.quick_cut([media("long", 120)], settings)
    assert sel.ranges and all(5.0 <= r.duration <= 6.0 for r in sel)
    # Invalid settings are normalized, not fatal.
    bad = QuickCutSettings(min_len=9, max_len=1).normalized()
    assert bad.max_len >= bad.min_len


def test_quickcut_scene_aware_snaps_to_scene_start():
    scenes = [(0, 30), (30, 45), (45, 60)]
    picks = quickcut.pick_ranges_for(
        60, QuickCutSettings(strategy="scene"), scenes=scenes)
    assert any(abs(start - 30) < 0.01 for start, _ in picks)
    assert any(abs(start - 45) < 0.01 for start, _ in picks)
    even = quickcut.pick_ranges_for(
        60, QuickCutSettings(strategy="even"), scenes=scenes)
    assert all(abs(start - 30) > 0.01 for start, _ in even)
    # No scene data -> still works (even spacing fallback).
    assert len(quickcut.pick_ranges_for(60, QuickCutSettings())) == 4


def test_quickcut_settings_from_project_settings():
    settings = ProjectSettings(quick_min_len=2.0, quick_max_len=2.5,
                               quick_strategy="even", quick_max_per_video=3,
                               quick_spacing=20)
    qc = QuickCutSettings.from_project_settings(settings)
    assert (qc.min_len, qc.max_len, qc.strategy,
            qc.max_per_video, qc.spacing) == (2.0, 2.5, "even", 3, 20)
    assert QuickCutSettings.from_project_settings(None).min_len == 3.0
    # Old project settings dicts (no quick fields) keep defaults.
    assert ProjectSettings.from_dict({"silence_db": -30}).edit_mode == "ai"


def test_db_selections_mode_and_confidence_migration(tmp_path):
    path = str(tmp_path / "old.db")
    conn = sqlite3.connect(path)  # pre-existing schema without new bits
    conn.executescript(
        "CREATE TABLE segments (id TEXT PRIMARY KEY, media_id TEXT,"
        " start REAL, end REAL, kind TEXT, decision TEXT, reason TEXT,"
        " manual INTEGER);"
        "INSERT INTO segments VALUES ('s1','m1',0,5,'scene','KEEP','ok',0);")
    conn.commit()
    conn.close()

    db = ProjectDB(path)
    segments = db.load_segments()
    assert segments[0].confidence == 0.0                  # migrated column
    segments[0].confidence = 0.9
    db.save_segments(segments)
    assert db.load_segments()[0].confidence == 0.9

    sel = SelectionSet()
    sel.add("m1", 1, 4.25)
    sel.add("m2", 0, 3)
    db.save_selections(sel)
    loaded = db.load_selections()
    assert [(r.media_id, r.start, r.end) for r in loaded] == \
        [("m1", 1, 4.25), ("m2", 0, 3)]

    db.save_settings(ProjectSettings(edit_mode="quick", quick_spacing=20))
    settings = db.load_settings()
    assert settings.edit_mode == "quick" and settings.quick_spacing == 20
    db.close()


def test_quickcut_clips_export_jianying_draft(tmp_path):
    """快速初剪片段走既有匯出 產出剪映草稿 draft_content.json"""
    import json

    from muse_cut.core.export import export_project

    items = [media("long", 60, "2026-01-01"), media("short", 2, "2026-01-02")]
    for item in items:
        item.path = f"C:\\Videos\\{item.filename}"
        item.width, item.height, item.fps = 1920, 1080, 30.0
    clips = quickcut.quick_cut(items).to_timeline_clips()
    paths = export_project(tmp_path, "Quick", items, clips, [], [],
                           ProjectSettings(edit_mode="quick"))
    draft = json.loads(
        (tmp_path / "Quick" / "CapCut_Project" / "draft_content.json")
        .read_text(encoding="utf-8"))
    video_track = next(t for t in draft["tracks"] if t["type"] == "video")
    assert len(video_track["segments"]) == len(clips) == 5
    total_us = sum(s["target_timerange"]["duration"]
                   for s in video_track["segments"])
    assert abs(total_us / 1e6 - sum(c.duration for c in clips)) < 0.01
    assert paths

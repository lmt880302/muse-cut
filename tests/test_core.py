"""Headless core tests. Synthetic media generated with ffmpeg lavfi."""
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from muse_cut.core import analysis, media, subtitles
from muse_cut.core.db import ProjectDB
from muse_cut.core.models import (MediaItem, ProjectSettings, Segment,
                                  SubtitleCue, TimelineClip)
from muse_cut.core.timeline import Timeline, format_clock, format_timecode


def make_synthetic(path):
    """6s video: black/white/black 2s each; sine, silence, sine audio.

    Black/white because ffmpeg's scene score is luma-based (red->green
    scores ~0), so colour-only cuts would not exercise the fallback.
    """
    cmd = [
        "ffmpeg", "-v", "error", "-y",
        "-f", "lavfi", "-i", "color=black:s=320x240:r=10:d=2",
        "-f", "lavfi", "-i", "color=white:s=320x240:r=10:d=2",
        "-f", "lavfi", "-i", "color=black:s=320x240:r=10:d=2",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
        "-f", "lavfi", "-i", "aevalsrc=0:duration=2",
        "-f", "lavfi", "-i", "sine=frequency=880:duration=2",
        "-filter_complex",
        "[0][1][2]concat=n=3:v=1:a=0[v];[3][4][5]concat=n=3:v=0:a=1[a]",
        "-map", "[v]", "-map", "[a]",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
        "-metadata", "creation_time=2024-05-06T07:08:09.000000Z",
        path,
    ]
    subprocess.run(cmd, check=True, capture_output=True, text=True)


class MediaFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.video = os.path.join(cls.tmp.name, "clip.mp4")
        make_synthetic(cls.video)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()


class TestMedia(MediaFixture):
    def test_probe(self):
        item = media.probe(self.video)
        self.assertEqual(item.filename, "clip.mp4")
        self.assertAlmostEqual(item.duration, 6.0, delta=0.3)
        self.assertEqual((item.width, item.height), (320, 240))
        self.assertAlmostEqual(item.fps, 10.0, delta=0.1)
        self.assertFalse(item.missing)

    def test_probe_capture_date_metadata(self):
        item = media.probe(self.video)
        self.assertEqual(item.capture_source, "metadata")
        self.assertTrue(item.capture_date.startswith("2024-05-06T07:08:09"))

    def test_thumbnail(self):
        out = os.path.join(self.tmp.name, "thumbs", "t.jpg")
        result = media.make_thumbnail(self.video, out, at=1.0, width=160)
        self.assertEqual(result, out)
        self.assertGreater(os.path.getsize(out), 0)
        # Seeking past the end falls back to frame 0 instead of failing.
        out2 = os.path.join(self.tmp.name, "thumbs", "t2.jpg")
        self.assertEqual(media.make_thumbnail(self.video, out2, at=999), out2)

    def test_scan_folder(self):
        sub = os.path.join(self.tmp.name, "sub")
        os.makedirs(sub, exist_ok=True)
        for name in ("a.MOV", "b.mkv", "note.txt"):
            open(os.path.join(sub, name), "wb").close()
        found = media.scan_folder(self.tmp.name, recursive=True)
        names = [os.path.basename(p) for p in found]
        self.assertIn("clip.mp4", names)
        self.assertIn("a.MOV", names)
        self.assertIn("b.mkv", names)
        self.assertNotIn("note.txt", names)
        flat = media.scan_folder(self.tmp.name, recursive=False)
        self.assertEqual([os.path.basename(p) for p in flat], ["clip.mp4"])


class TestCaptureDatePriority(unittest.TestCase):
    CTIME = 1700000000.0

    def test_metadata_beats_quicktime_and_file(self):
        iso, source = media.parse_capture_date(
            {"creation_time": "2024-01-02T03:04:05Z",
             "com.apple.quicktime.creationdate": "2020-01-01T00:00:00+08:00"},
            self.CTIME)
        self.assertEqual(source, "metadata")
        self.assertTrue(iso.startswith("2024-01-02T03:04:05"))

    def test_quicktime_beats_file(self):
        iso, source = media.parse_capture_date(
            {"com.apple.quicktime.creationdate": "2020-06-07T08:09:10+08:00"},
            self.CTIME)
        self.assertEqual(source, "quicktime")
        self.assertTrue(iso.startswith("2020-06-07T08:09:10"))

    def test_file_beats_manual_and_exif_format(self):
        iso, source = media.parse_capture_date({}, self.CTIME,
                                               manual="2019-01-01T00:00:00")
        self.assertEqual(source, "file")
        self.assertIsNotNone(iso)
        iso, source = media.parse_capture_date(
            {"DateTimeOriginal": "2023:11:12 13:14:15"}, None)
        self.assertEqual(source, "metadata")
        self.assertEqual(iso, "2023-11-12T13:14:15")

    def test_manual_and_unknown(self):
        iso, source = media.parse_capture_date({}, None,
                                               manual="2019-01-01 00:00:00")
        self.assertEqual((iso, source), ("2019-01-01T00:00:00", "manual"))
        self.assertEqual(media.parse_capture_date({}, None), (None, "unknown"))


class TestAnalysis(MediaFixture):
    def test_parse_silencedetect_pure(self):
        text = ("[silencedetect @ 0x0] silence_start: 2.01\n"
                "[silencedetect @ 0x0] silence_end: 3.99 | silence_duration: 1.98\n")
        self.assertEqual(analysis.parse_silencedetect(text), [(2.01, 3.99)])

    def test_detect_silence_finds_gap(self):
        ranges = analysis.detect_silence(self.video, db=-35, min_dur=1.0,
                                         buffer=0.0)
        self.assertTrue(ranges, "expected a silence range")
        start, end = ranges[0]
        self.assertAlmostEqual(start, 2.0, delta=0.5)
        self.assertAlmostEqual(end, 4.0, delta=0.5)
        # Buffer shrinks the range from both sides.
        buffered = analysis.detect_silence(self.video, db=-35, min_dur=1.0,
                                           buffer=0.2)
        self.assertGreater(buffered[0][0], start)
        self.assertLess(buffered[0][1], end)

    def test_detect_scenes_finds_cuts(self):
        ranges, method = analysis.detect_scenes_with_method(self.video)
        self.assertIn(method, ("pyscenedetect", "ffmpeg"))
        self.assertEqual(analysis.LAST_SCENE_METHOD, method)
        cuts = [r[0] for r in ranges[1:]]
        self.assertTrue(any(abs(c - 2.0) < 0.3 for c in cuts), ranges)
        self.assertTrue(any(abs(c - 4.0) < 0.3 for c in cuts), ranges)
        self.assertAlmostEqual(ranges[-1][1], 6.0, delta=0.3)

    def test_classify(self):
        segs = analysis.classify_segments(
            6.0, scenes=[(0, 2), (2, 4), (4, 6)], silences=[(2, 4)],
            media_id="m1")
        decisions = [(s["start"], s["end"], s["decision"]) for s in segs]
        self.assertEqual(decisions, [(0.0, 2.0, "KEEP"),
                                     (2.0, 4.0, "REMOVE"),
                                     (4.0, 6.0, "KEEP")])
        self.assertTrue(all(s["reason"] for s in segs))
        short = analysis.classify_segments(0.5, [(0, 0.5)], [])
        self.assertEqual(short[0]["decision"], "REVIEW")
        self.assertEqual(analysis.classify_segments(0, [], []), [])

    def test_manual_decisions_protected(self):
        segs = [Segment(id="a", start=0, end=2, decision="KEEP", manual=True),
                Segment(id="b", start=2, end=4, decision="REMOVE")]
        out = analysis.apply_decisions(segs, {"a": "REMOVE", "b": "KEEP"})
        self.assertEqual(out[0].decision, "KEEP")   # manual untouched
        self.assertEqual(out[1].decision, "KEEP")   # override applied
        self.assertTrue(out[1].manual)
        # Dict input stays dicts; originals unmutated.
        dicts = analysis.apply_decisions(
            [{"id": "x", "start": 0, "end": 1, "decision": "KEEP",
              "manual": False}], {"x": "REMOVE"})
        self.assertEqual(dicts[0]["decision"], "REMOVE")
        self.assertEqual(segs[1].decision, "REMOVE")


class TestSubtitles(unittest.TestCase):
    def setUp(self):
        self.cues = [
            SubtitleCue(id="c1", media_id="m1", start=0.5, end=1.5,
                        text="第一句"),
            SubtitleCue(id="c2", media_id="m1", start=2.5, end=3.5,
                        text="被移除的一句"),
            SubtitleCue(id="c3", media_id="m1", start=3.8, end=4.6,
                        text="跨界一句"),
            SubtitleCue(id="c4", media_id="m1", start=5.0, end=5.8,
                        text="最後一句"),
        ]
        # Keep 0-2 and 4-6 of m1: middle removed.
        self.clips = [TimelineClip(id="k1", media_id="m1", source_in=0,
                                   source_out=2, order=0),
                      TimelineClip(id="k2", media_id="m1", source_in=4,
                                   source_out=6, order=1)]

    def test_retime_drops_removed_and_clips(self):
        out = subtitles.retime_cues_to_timeline(self.cues, self.clips)
        texts = [c.text for c in out]
        self.assertNotIn("被移除的一句", texts)
        by_text = {c.text: c for c in out}
        self.assertEqual((by_text["第一句"].start, by_text["第一句"].end),
                         (0.5, 1.5))
        # 跨界一句 3.8-4.6 clipped to 4.0-4.6, shifted to timeline 2.0-2.6.
        self.assertEqual((by_text["跨界一句"].start, by_text["跨界一句"].end),
                         (2.0, 2.6))
        self.assertEqual((by_text["最後一句"].start, by_text["最後一句"].end),
                         (3.0, 3.8))

    def test_srt_roundtrip(self):
        srt = subtitles.cues_to_srt(self.cues)
        self.assertIn("00:00:00,500 --> 00:00:01,500", srt)
        parsed = subtitles.parse_srt(srt, media_id="m1")
        self.assertEqual(len(parsed), len(self.cues))
        for orig, got in zip(self.cues, parsed):
            self.assertAlmostEqual(orig.start, got.start, places=3)
            self.assertAlmostEqual(orig.end, got.end, places=3)
            self.assertEqual(orig.text, got.text)
            self.assertEqual(got.media_id, "m1")

    def test_csv(self):
        csv_text = subtitles.cues_to_csv(
            self.cues, {"m1": MediaItem(id="m1", filename="clip.mp4")})
        lines = csv_text.strip().split("\n")
        self.assertEqual(lines[0], "media_id,filename,start,end,text")
        self.assertEqual(len(lines), 5)
        self.assertIn("clip.mp4", lines[1])

    def test_merge_and_split(self):
        merged = subtitles.merge_cues(self.cues, ["c1", "c2"])
        self.assertEqual(len(merged), 3)
        self.assertEqual((merged[0].start, merged[0].end), (0.5, 3.5))
        self.assertIn("第一句", merged[0].text)
        parts = subtitles.split_cue(
            SubtitleCue(id="s", media_id="m1", start=0, end=4,
                        text="hello world again"), at=2.0)
        self.assertEqual(len(parts), 2)
        self.assertEqual(parts[0].end, 2.0)
        self.assertEqual(parts[1].start, 2.0)
        with self.assertRaises(ValueError):
            subtitles.split_cue(self.cues[0], at=99)

    def test_transcribe_missing_dependency(self):
        try:
            import faster_whisper  # noqa: F401
            self.skipTest("faster-whisper installed")
        except ImportError:
            with self.assertRaises(RuntimeError):
                subtitles.transcribe("whatever.mp4")


class TestTimeline(unittest.TestCase):
    def test_math_move_trim(self):
        tl = Timeline()
        a = tl.add("m1", 0, 2)
        b = tl.add("m1", 4, 6)
        c = tl.add(TimelineClip(media_id="m2", source_in=1, source_out=4))
        self.assertEqual(tl.total_duration(), 7.0)
        self.assertEqual(tl.timeline_offset(b.id), 2.0)
        self.assertEqual(tl.source_to_timeline("m1", 5.0), 3.0)
        self.assertIsNone(tl.source_to_timeline("m1", 3.0))  # removed range
        tl.move(c.id, 0)
        self.assertEqual([x.id for x in tl.clips], [c.id, a.id, b.id])
        self.assertEqual(tl.timeline_offset(a.id), 3.0)
        tl.trim(a.id, 0.5, 2.0)
        self.assertEqual(tl.total_duration(), 6.5)
        self.assertTrue(tl.remove(b.id))
        self.assertFalse(tl.remove("nope"))
        with self.assertRaises(ValueError):
            tl.add("m1", 5, 5)

    def test_undo_redo(self):
        tl = Timeline()
        a = tl.add("m1", 0, 2)
        tl.add("m1", 4, 6)
        tl.trim(a.id, 0, 1)
        self.assertEqual(tl.total_duration(), 3.0)
        self.assertTrue(tl.undo())          # undo trim
        self.assertEqual(tl.total_duration(), 4.0)
        self.assertTrue(tl.undo())          # undo second add
        self.assertEqual(len(tl), 1)
        self.assertTrue(tl.redo())
        self.assertEqual(len(tl), 2)
        tl.add("m2", 0, 1)                 # new mutation clears redo
        self.assertFalse(tl.redo())
        while tl.undo():
            pass
        self.assertEqual(len(tl), 0)
        self.assertFalse(tl.undo())

    def test_serialization_and_timecode(self):
        tl = Timeline([TimelineClip(id="k", media_id="m", source_in=1,
                                    source_out=3, order=0)])
        restored = Timeline.from_dict(tl.to_dict())
        self.assertEqual(restored.total_duration(), 2.0)
        self.assertEqual(restored.clips[0].id, "k")
        self.assertEqual(format_timecode(3661.5, fps=30), "01:01:01:15")
        self.assertEqual(format_timecode(0), "00:00:00:00")
        self.assertEqual(format_clock(75.25), "01:15.2")
        self.assertEqual(format_clock(5), "00:05.0")


class TestDB(unittest.TestCase):
    def test_persistence_reopen(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "project.db")
            db = ProjectDB(path)
            db.save_media([MediaItem(id="m1", path="/x/clip.mp4",
                                     filename="clip.mp4", duration=6,
                                     width=320, height=240, fps=10,
                                     capture_date="2024-05-06T07:08:09+00:00",
                                     capture_source="metadata",
                                     subtitle_enabled=True,
                                     subtitle_lang="zh", sort_order=0)])
            db.save_segments([Segment(id="s1", media_id="m1", start=2, end=4,
                                      kind="silence", decision="REMOVE",
                                      reason="靜音區段建議移除", manual=True)])
            db.save_cues([SubtitleCue(id="c1", media_id="m1", start=0.5,
                                      end=1.5, text="第一句")])
            db.save_timeline([TimelineClip(id="k1", media_id="m1",
                                           source_in=0, source_out=2, order=0),
                              TimelineClip(id="k2", media_id="m1",
                                           source_in=4, source_out=6, order=1)])
            db.save_settings(ProjectSettings(silence_db=-40, whisper_model="base",
                                            export_dir="/tmp/out"))
            db.log_error("測試錯誤")
            db.close()

            db2 = ProjectDB(path)
            media_items = db2.load_media()
            self.assertEqual(len(media_items), 1)
            self.assertEqual(media_items[0].filename, "clip.mp4")
            self.assertTrue(media_items[0].subtitle_enabled)
            self.assertEqual(media_items[0].capture_source, "metadata")
            segs = db2.load_segments()
            self.assertEqual(segs[0].decision, "REMOVE")
            self.assertTrue(segs[0].manual)
            cues = db2.load_cues()
            self.assertEqual(cues[0].text, "第一句")
            clips = db2.load_timeline()
            self.assertEqual([c.id for c in clips], ["k1", "k2"])
            self.assertEqual(clips[1].source_in, 4.0)
            settings = db2.load_settings()
            self.assertEqual(settings.silence_db, -40)
            self.assertEqual(settings.whisper_model, "base")
            self.assertEqual(settings.scene_threshold, 27)  # default kept
            self.assertEqual(db2.errors(), ["測試錯誤"])
            # Replace-all semantics: saving empty clears the table.
            db2.save_cues([])
            self.assertEqual(db2.load_cues(), [])
            db2.close()


class TestModels(unittest.TestCase):
    def test_roundtrip_and_defaults(self):
        item = MediaItem(path="/a.mp4", filename="a.mp4")
        self.assertTrue(item.id)
        self.assertEqual(MediaItem.from_dict(item.to_dict()).to_dict(),
                         item.to_dict())
        self.assertEqual(ProjectSettings().silence_db, -35)
        self.assertEqual(Segment.from_dict({"start": "1.5"}).start, 1.5)


if __name__ == "__main__":
    unittest.main(verbosity=2)

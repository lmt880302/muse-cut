"""AI autopilot tests with injected fake detectors (no ffmpeg needed)."""
import os
import sys
import threading

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from muse_cut.core import autopilot
from muse_cut.core.models import MediaItem, ProjectSettings, Segment


def media(mid, duration=12.0):
    return MediaItem(id=mid, filename=f"{mid}.mp4", path=f"/x/{mid}.mp4",
                     duration=duration)


SCENES = {"m1": [(0, 6), (6, 12)], "m2": [(0, 12)]}
SILENCES = {"m1": [(6, 9)], "m2": []}


def run(media_list, **kwargs):
    kwargs.setdefault("scene_detector", lambda m: SCENES[m.id])
    kwargs.setdefault("silence_detector", lambda m: SILENCES[m.id])
    return autopilot.run_autopilot(media_list, ProjectSettings(), **kwargs)


def test_batch_decisions_confidence_and_timeline():
    result = run([media("m1"), media("m2")])
    decisions = [(s.media_id, s.start, s.end, s.decision)
                 for s in result.segments]
    assert ("m1", 0.0, 6.0, "KEEP") in decisions
    assert ("m1", 6.0, 9.0, "REMOVE") in decisions
    # 9-12 is a 3s tail of a half-silent scene -> REVIEW, still on timeline.
    assert ("m1", 9.0, 12.0, "REVIEW") in decisions
    assert all(0 < s.confidence <= 1 for s in result.segments)
    review = next(s for s in result.segments if s.decision == "REVIEW")
    assert review.confidence < 0.6 and "靜音" in review.reason
    assert result.summary["keep"] == 2
    assert result.summary["remove"] == 1
    assert result.summary["review"] == 1
    # Timeline: KEEP+REVIEW in media order, REMOVE excluded.
    assert [(c.media_id, c.source_in, c.source_out) for c in result.clips] == \
        [("m1", 0.0, 6.0), ("m1", 9.0, 12.0), ("m2", 0.0, 12.0)]
    assert result.summary["timeline_duration"] == 21.0
    assert not result.cancelled and not result.errors


def test_include_review_false_and_short_scene_review():
    scenes = {"m1": [(0, 1.2), (1.2, 12)]}
    result = autopilot.run_autopilot(
        [media("m1")], scene_detector=lambda m: scenes[m.id],
        silence_detector=lambda m: [], include_review=False)
    short = result.segments[0]
    assert short.decision == "REVIEW" and short.confidence < 0.6
    assert [(c.source_in, c.source_out) for c in result.clips] == [(1.2, 12.0)]


def test_manual_overrides_protected():
    existing = [
        # Flip the AI REMOVE (6-9) to KEEP manually.
        Segment(id="man1", media_id="m1", start=6, end=9,
                decision="KEEP", manual=True, reason="手動調整"),
        # A manual range the AI would not produce at all.
        Segment(id="man2", media_id="m2", start=2, end=4,
                decision="REMOVE", manual=True, reason="手動調整"),
    ]
    result = run([media("m1"), media("m2")], existing_segments=existing)
    flipped = next(s for s in result.segments
                   if s.media_id == "m1" and s.start == 6)
    assert flipped.decision == "KEEP" and flipped.manual
    carried = next(s for s in result.segments if s.id == "man2")
    assert carried.decision == "REMOVE" and carried.manual
    # Manual KEEP merges with neighbouring kept ranges: no duplicate footage.
    m1_clips = [(c.source_in, c.source_out) for c in result.clips
                if c.media_id == "m1"]
    assert m1_clips == [(0.0, 12.0)]


def test_detector_failure_marks_review_and_continues():
    def bad_scenes(m):
        if m.id == "m1":
            raise RuntimeError("ffmpeg missing")
        return SCENES[m.id]

    result = autopilot.run_autopilot(
        [media("m1"), media("m2")], scene_detector=bad_scenes,
        silence_detector=lambda m: SILENCES[m.id])
    assert result.errors and result.errors[0][0] == "m1"
    failed = [s for s in result.segments if s.media_id == "m1"]
    assert len(failed) == 1 and failed[0].decision == "REVIEW"
    assert failed[0].confidence <= 0.2
    assert any(s.media_id == "m2" and s.decision == "KEEP"
               for s in result.segments)


def test_cancel_returns_partial_and_progress_reported():
    cancel = threading.Event()
    progress = []

    def scenes(m):
        if m.id == "m2":
            cancel.set()
        return SCENES[m.id]

    result = autopilot.run_autopilot(
        [media("m1"), media("m2")], scene_detector=scenes,
        silence_detector=lambda m: SILENCES[m.id],
        progress_callback=lambda pct, msg: progress.append(pct),
        cancel_event=cancel)
    assert result.cancelled
    assert {s.media_id for s in result.segments} == {"m1"}
    assert progress and progress == sorted(progress)


def test_build_timeline_clips_merges_overlaps_and_orders_media():
    segments = [
        Segment(media_id="m2", start=0, end=5, decision="KEEP"),
        Segment(media_id="m1", start=4, end=8, decision="REVIEW"),
        Segment(media_id="m1", start=0, end=5, decision="KEEP"),
        Segment(media_id="m1", start=8, end=9, decision="REMOVE"),
    ]
    clips = autopilot.build_timeline_clips(segments, media_order=["m1", "m2"])
    assert [(c.media_id, c.source_in, c.source_out, c.order) for c in clips] == \
        [("m1", 0, 8, 0), ("m2", 0, 5, 1)]

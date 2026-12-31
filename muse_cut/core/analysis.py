"""Silence / scene detection and KEEP-REMOVE-REVIEW classification.

PySceneDetect is lazy-imported when available; otherwise an ffmpeg scene
select filter is used. The method actually used is recorded in
LAST_SCENE_METHOD and available via detect_scenes_with_method().
"""
from __future__ import annotations

import copy
import re
import subprocess
import uuid

from .models import Segment

LAST_SCENE_METHOD: str | None = None
LAST_SILENCE_METHOD: str | None = None

_SILENCE_START = re.compile(r"silence_start:\s*(-?[\d.]+)")
_SILENCE_END = re.compile(r"silence_end:\s*(-?[\d.]+)")
_SHOWINFO_PTS = re.compile(r"pts_time:\s*(-?[\d.]+)")


def _duration(path: str) -> float:
    try:
        from .media import probe
        return probe(path).duration
    except Exception:
        return 0.0


# ---------------------------------------------------------------- silence
def parse_silencedetect(text: str) -> list[tuple[float, float]]:
    """Pure parser for ffmpeg silencedetect stderr output."""
    ranges: list[tuple[float, float]] = []
    pending: float | None = None
    for line in (text or "").splitlines():
        m = _SILENCE_START.search(line)
        if m:
            pending = max(0.0, float(m.group(1)))
            continue
        m = _SILENCE_END.search(line)
        if m and pending is not None:
            end = float(m.group(1))
            if end > pending:
                ranges.append((pending, end))
            pending = None
    if pending is not None:
        # Silence running to EOF with no end line; caller clips to duration.
        ranges.append((pending, float("inf")))
    return ranges


def detect_silence(path: str, db: float = -35, min_dur: float = 1.5,
                   buffer: float = 0.2) -> list[tuple[float, float]]:
    """Detect silent ranges via ffmpeg silencedetect.

    Each range is shrunk by `buffer` on both sides so a little room tone
    stays around speech; ranges that vanish after shrinking are dropped.
    """
    global LAST_SILENCE_METHOD
    LAST_SILENCE_METHOD = "ffmpeg"
    proc = subprocess.run(
        ["ffmpeg", "-v", "info", "-i", str(path), "-vn",
         "-af", "silencedetect=noise=%sdB:d=%s" % (db, min_dur),
         "-f", "null", "-"],
        capture_output=True, text=True, timeout=3600)
    ranges = parse_silencedetect(proc.stderr or "")
    duration = _duration(path)
    out: list[tuple[float, float]] = []
    for start, end in ranges:
        if end == float("inf"):
            end = duration if duration else start
        start = max(0.0, start + buffer)
        end = end - buffer
        if duration:
            end = min(end, duration)
        if end > start:
            out.append((round(start, 3), round(end, 3)))
    return out


# ------------------------------------------------------------------ scenes
def _cuts_to_ranges(cuts: list[float], duration: float) -> list[tuple[float, float]]:
    points = [0.0] + sorted(c for c in cuts if 0.0 < c < duration) + [duration]
    # De-duplicate near-identical cut points.
    deduped: list[float] = []
    for p in points:
        if not deduped or p - deduped[-1] > 0.04:
            deduped.append(p)
    if deduped[-1] != duration:
        deduped.append(duration)
    return [(round(a, 3), round(b, 3))
            for a, b in zip(deduped, deduped[1:]) if b > a]


def _detect_scenes_pyscenedetect(path: str, threshold: float,
                                 duration: float) -> list[tuple[float, float]]:
    from scenedetect import ContentDetector, detect  # lazy, optional

    scene_list = detect(str(path), ContentDetector(threshold=float(threshold)))
    ranges = []
    for start_tc, end_tc in scene_list:
        ranges.append((round(start_tc.get_seconds(), 3),
                       round(end_tc.get_seconds(), 3)))
    if not ranges:
        return [(0.0, duration)] if duration else []
    return ranges


def _detect_scenes_ffmpeg(path: str, threshold: float,
                          duration: float) -> list[tuple[float, float]]:
    # PySceneDetect thresholds are ~0-255 (default 27); ffmpeg scene
    # scores are 0-1, so scale values above 1 down by 100 (27 -> 0.27).
    thr = float(threshold)
    if thr > 1:
        thr = thr / 100.0
    thr = min(max(thr, 0.01), 0.99)
    proc = subprocess.run(
        ["ffmpeg", "-v", "info", "-i", str(path), "-an",
         "-filter:v", "select='gt(scene,%s)',showinfo" % thr,
         "-f", "null", "-"],
        capture_output=True, text=True, timeout=3600)
    cuts = [float(m.group(1)) for m in _SHOWINFO_PTS.finditer(proc.stderr or "")]
    if not duration:
        duration = max(cuts) if cuts else 0.0
    if not duration:
        return []
    return _cuts_to_ranges(cuts, duration)


def detect_scenes_with_method(path: str, threshold: float = 27
                              ) -> tuple[list[tuple[float, float]], str]:
    """Detect scenes; returns (ranges, method) where method is
    'pyscenedetect' or 'ffmpeg'."""
    global LAST_SCENE_METHOD
    duration = _duration(path)
    try:
        ranges = _detect_scenes_pyscenedetect(path, threshold, duration)
        LAST_SCENE_METHOD = "pyscenedetect"
        return ranges, LAST_SCENE_METHOD
    except Exception:
        pass  # not installed or failed: fall through to ffmpeg
    ranges = _detect_scenes_ffmpeg(path, threshold, duration)
    LAST_SCENE_METHOD = "ffmpeg"
    return ranges, LAST_SCENE_METHOD


def detect_scenes(path: str, threshold: float = 27) -> list[tuple[float, float]]:
    """Detect scene ranges. Method used is in LAST_SCENE_METHOD."""
    ranges, _method = detect_scenes_with_method(path, threshold)
    return ranges


# ------------------------------------------------------------ classification
def classify_segments(duration: float, scenes, silences,
                      min_keep: float = 1.0, media_id: str = "") -> list[dict]:
    """Classify elementary intervals as KEEP / REMOVE / REVIEW.

    Rules: silence-covered -> REMOVE, very short -> REVIEW, else KEEP.
    Reasons are zh-TW. Returns Segment-like dicts.
    """
    duration = float(duration or 0)
    if duration <= 0:
        return []
    scene_ranges = [(max(0.0, float(s)), min(duration, float(e)))
                    for s, e in (scenes or []) if float(e) > float(s)]
    if not scene_ranges:
        scene_ranges = [(0.0, duration)]
    silence_ranges = [(max(0.0, float(s)), min(duration, float(e)))
                      for s, e in (silences or []) if float(e) > float(s)]

    boundaries = {0.0, duration}
    scene_cuts = set()
    for s, e in scene_ranges:
        boundaries.update((s, e))
        scene_cuts.update((s, e))
    for s, e in silence_ranges:
        boundaries.update((s, e))
    points = sorted(p for p in boundaries if 0.0 <= p <= duration)

    def in_silence(a: float, b: float) -> bool:
        mid = (a + b) / 2.0
        return any(s <= mid < e or (mid == e == duration)
                   for s, e in silence_ranges)

    segments: list[dict] = []
    for a, b in zip(points, points[1:]):
        if b - a <= 1e-6:
            continue
        if in_silence(a, b):
            kind, decision, reason = "silence", "REMOVE", "靜音區段建議移除"
            confidence = 0.95 if b - a >= 2.0 else 0.8
        elif b - a < min_keep:
            kind, decision, reason = "scene", "REVIEW", "區段過短請確認是否保留"
            confidence = 0.4
        else:
            kind, decision, reason = "scene", "KEEP", "內容完整建議保留"
            confidence = 0.9 if b - a >= 3.0 else 0.7
        prev = segments[-1] if segments else None
        if prev and prev["decision"] == decision and prev["kind"] == kind \
                and abs(prev["end"] - a) < 1e-6 and a not in scene_cuts:
            prev["end"] = round(b, 3)
            prev["confidence"] = max(prev["confidence"], confidence)
            continue
        segments.append({
            "id": uuid.uuid4().hex,
            "media_id": media_id,
            "start": round(a, 3),
            "end": round(b, 3),
            "kind": kind,
            "decision": decision,
            "reason": reason,
            "manual": False,
            "confidence": confidence,
        })
    return segments


def apply_decisions(segments, manual_overrides):
    """Apply decision overrides; manual decisions are never overwritten.

    manual_overrides may be a dict {segment_id: decision} or
    {(start, end): decision}, or a list of Segment/dict overrides.
    Applied overrides are marked manual so later analysis protects them.
    Returns a new list of the same element type as the input.
    """
    overrides: dict = {}
    if isinstance(manual_overrides, dict):
        overrides = dict(manual_overrides)
    else:
        for item in manual_overrides or []:
            d = item if isinstance(item, dict) else item.to_dict()
            if d.get("id"):
                overrides[d["id"]] = d.get("decision")
            overrides[(round(float(d.get("start", 0)), 3),
                       round(float(d.get("end", 0)), 3))] = d.get("decision")

    out = []
    for seg in segments or []:
        is_dict = isinstance(seg, dict)
        d = dict(seg) if is_dict else seg.to_dict()
        if not d.get("manual"):
            decision = overrides.get(d.get("id"))
            if decision is None:
                decision = overrides.get(
                    (round(float(d.get("start", 0)), 3),
                     round(float(d.get("end", 0)), 3)))
            if decision in ("KEEP", "REMOVE", "REVIEW"):
                d["decision"] = decision
                d["manual"] = True
                d["reason"] = "手動調整"
        out.append(d if is_dict else Segment.from_dict(copy.deepcopy(d)))
    return out

"""AI 自動粗剪 pipeline: batch scene+silence analysis for all media.

Given a media list and settings, analyze every video, classify segments
KEEP / REMOVE / REVIEW with a confidence score, protect manual decisions,
and auto-build the timeline from KEEP (+ REVIEW, flagged) segments.

Detectors are injectable for tests:
    scene_detector(media) -> [(start, end), ...]
    silence_detector(media) -> [(start, end), ...]
Defaults call analysis.detect_scenes / detect_silence on media.path.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import analysis
from .models import Segment, TimelineClip

REVIEW_PARTIAL_SILENCE = 0.4   # scene silence ratio that makes KEEP ambiguous
REVIEW_SHORT_FACTOR = 1.5      # KEEP shorter than min_keep*this -> REVIEW


@dataclass
class AutopilotResult:
    segments: list = field(default_factory=list)      # list[Segment]
    clips: list = field(default_factory=list)         # list[TimelineClip]
    summary: dict = field(default_factory=dict)
    errors: list = field(default_factory=list)        # [(media_id, message)]
    cancelled: bool = False


def _setting(settings, key, default):
    if settings is None:
        return default
    if isinstance(settings, dict):
        return settings.get(key, default)
    return getattr(settings, key, default)


def refine_segments(segments, scenes, silences, min_keep: float = 1.0):
    """Flag ambiguous KEEP segments as REVIEW (low confidence).

    Ambiguous means: barely above the minimum keep length (short scene),
    or its parent scene is partly silent so the cut point is uncertain.
    Manual segments are never touched. Input dicts are not mutated.
    """
    scene_ranges = [(float(s), float(e)) for s, e in (scenes or [])
                    if float(e) > float(s)]
    silence_ranges = [(float(s), float(e)) for s, e in (silences or [])
                      if float(e) > float(s)]

    def silence_ratio(start, end):
        if end <= start:
            return 0.0
        covered = sum(max(0.0, min(end, se) - max(start, ss))
                      for ss, se in silence_ranges)
        return covered / (end - start)

    out = []
    for entry in segments or []:
        seg = dict(entry) if isinstance(entry, dict) else entry.to_dict()
        if seg.get("decision") == "KEEP" and not seg.get("manual"):
            length = float(seg["end"]) - float(seg["start"])
            parent = next(((s, e) for s, e in scene_ranges
                           if s - 1e-6 <= seg["start"] and seg["end"] <= e + 1e-6),
                          None)
            ratio = silence_ratio(*parent) if parent else 0.0
            if length < min_keep * REVIEW_SHORT_FACTOR:
                seg.update(decision="REVIEW", confidence=0.45,
                           reason="場景偏短請確認是否保留")
            elif ratio >= REVIEW_PARTIAL_SILENCE:
                seg.update(decision="REVIEW", confidence=0.5,
                           reason="場景部分靜音請確認剪輯點")
        out.append(seg)
    return out


def summarize_segments(segments) -> dict:
    summary = {"keep": 0, "remove": 0, "review": 0,
               "keep_duration": 0.0, "remove_duration": 0.0,
               "review_duration": 0.0, "total_duration": 0.0}
    for seg in segments or []:
        d = seg if isinstance(seg, dict) else seg.to_dict()
        decision = str(d.get("decision", "REVIEW")).lower()
        if decision not in ("keep", "remove", "review"):
            decision = "review"
        length = max(0.0, float(d.get("end", 0)) - float(d.get("start", 0)))
        summary[decision] += 1
        summary[decision + "_duration"] += length
    for key in ("keep_duration", "remove_duration", "review_duration"):
        summary[key] = round(summary[key], 3)
    summary["total_duration"] = round(
        summary["keep_duration"] + summary["review_duration"], 3)
    return summary


def build_timeline_clips(segments, media_order=None,
                         include_review: bool = True) -> list[TimelineClip]:
    """KEEP (+REVIEW) segments -> ordered clips, overlaps merged.

    Media follow `media_order` (ids); segments inside a media follow
    source time. Overlapping/adjacent kept ranges on one media merge so
    manual overrides cannot duplicate footage.
    """
    wanted = {"KEEP", "REVIEW"} if include_review else {"KEEP"}
    order_of = {media_id: i for i, media_id in enumerate(media_order or [])}
    kept = []
    for seg in segments or []:
        d = seg if isinstance(seg, dict) else seg.to_dict()
        if d.get("decision") in wanted and float(d["end"]) > float(d["start"]):
            kept.append(d)
    kept.sort(key=lambda d: (order_of.get(d.get("media_id"), 9999),
                             float(d["start"])))
    clips: list[TimelineClip] = []
    for d in kept:
        start, end = float(d["start"]), float(d["end"])
        prev = clips[-1] if clips else None
        if prev and prev.media_id == d.get("media_id") \
                and start <= prev.source_out + 0.05:
            prev.source_out = max(prev.source_out, end)
            continue
        clips.append(TimelineClip(media_id=d.get("media_id", ""),
                                  source_in=start, source_out=end,
                                  order=len(clips)))
    return clips


def run_autopilot(media_list, settings=None, scene_detector=None,
                  silence_detector=None, existing_segments=None,
                  include_review: bool = True, min_keep: float = 1.0,
                  progress_callback=None, cancel_event=None
                  ) -> AutopilotResult:
    """Analyze all media and auto-build a rough-cut timeline.

    Manual segments in `existing_segments` are protected: matching ranges
    keep their manual decision, unmatched manual ranges are carried over.
    A detector failure marks that video REVIEW (whole) instead of dying.
    Cancellation between steps returns the partial result.
    """
    media_list = list(media_list or [])
    threshold = float(_setting(settings, "scene_threshold", 27) or 27)
    silence_db = float(_setting(settings, "silence_db", -35) or -35)
    silence_min = float(_setting(settings, "silence_min", 1.5) or 1.5)
    silence_buffer = float(_setting(settings, "silence_buffer", 0.2) or 0.0)
    if scene_detector is None:
        scene_detector = lambda m: analysis.detect_scenes(  # noqa: E731
            m.path, threshold=threshold)
    if silence_detector is None:
        silence_detector = lambda m: analysis.detect_silence(  # noqa: E731
            m.path, db=silence_db, min_dur=silence_min, buffer=silence_buffer)

    manual_by_media: dict[str, list] = {}
    for seg in existing_segments or []:
        d = seg if isinstance(seg, dict) else seg.to_dict()
        if d.get("manual"):
            manual_by_media.setdefault(d.get("media_id", ""), []).append(d)

    result = AutopilotResult()
    all_segments: list[Segment] = []
    total = max(1, len(media_list))
    for i, media in enumerate(media_list):
        if cancel_event is not None and cancel_event.is_set():
            result.cancelled = True
            break
        duration = float(getattr(media, "duration", 0) or 0)
        name = getattr(media, "filename", "") or media.id
        if progress_callback:
            progress_callback(int(i * 100 / total), f"AI 分析場景 {name}")
        try:
            scenes = scene_detector(media) or []
            if cancel_event is not None and cancel_event.is_set():
                result.cancelled = True
                break
            if progress_callback:
                progress_callback(int((i + 0.5) * 100 / total),
                                  f"AI 分析靜音 {name}")
            silences = silence_detector(media) or []
            classified = analysis.classify_segments(
                duration, scenes, silences, min_keep=min_keep,
                media_id=media.id)
            classified = refine_segments(classified, scenes, silences,
                                         min_keep=min_keep)
        except Exception as exc:  # one bad file must not kill the batch
            result.errors.append((media.id, str(exc)))
            classified = [{
                "media_id": media.id, "start": 0.0, "end": duration,
                "kind": "manual", "decision": "REVIEW",
                "reason": "分析失敗請手動確認", "manual": False,
                "confidence": 0.2}] if duration > 0 else []
        manual_here = manual_by_media.get(media.id, [])
        if manual_here:
            classified = analysis.apply_decisions(classified, manual_here)
            seen = {(round(float(c["start"]), 3), round(float(c["end"]), 3))
                    for c in classified}
            for manual in manual_here:
                key = (round(float(manual["start"]), 3),
                       round(float(manual["end"]), 3))
                if key not in seen:
                    classified.append(dict(manual))
        classified.sort(key=lambda c: float(c["start"]))
        all_segments.extend(Segment.from_dict(c) for c in classified)
        if progress_callback:
            progress_callback(int((i + 1) * 100 / total), f"完成 {name}")

    result.segments = all_segments
    result.clips = build_timeline_clips(
        all_segments, media_order=[m.id for m in media_list],
        include_review=include_review)
    result.summary = summarize_segments(all_segments)
    result.summary["timeline_duration"] = round(
        sum(c.duration for c in result.clips), 3)
    result.summary["timeline_clips"] = len(result.clips)
    return result

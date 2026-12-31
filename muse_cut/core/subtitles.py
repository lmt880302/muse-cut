"""Subtitle transcription (lazy faster-whisper), SRT/CSV IO and retiming."""
from __future__ import annotations

import csv
import io
import re
import uuid

from .models import SubtitleCue

_SRT_TIME = re.compile(
    r"(\d+):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*"
    r"(\d+):(\d{2}):(\d{2})[,.](\d{1,3})")


def transcribe(path: str, lang: str = "auto", model: str = "small",
               media_id: str = "") -> list[SubtitleCue]:
    """Transcribe with faster-whisper (lazy import).

    Raises RuntimeError with a zh-TW message when faster-whisper is missing.
    """
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise RuntimeError(
            "尚未安裝 faster-whisper 無法產生字幕 請先安裝後再試") from exc
    whisper = WhisperModel(model, device="cpu", compute_type="int8")
    language = None if (not lang or lang == "auto") else lang
    segments, _info = whisper.transcribe(str(path), language=language)
    cues: list[SubtitleCue] = []
    for seg in segments:
        text = (seg.text or "").strip()
        if text:
            cues.append(SubtitleCue(media_id=media_id,
                                    start=float(seg.start),
                                    end=float(seg.end), text=text))
    return cues


def _srt_timestamp(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    total_ms = int(round(seconds * 1000))
    h, rem = divmod(total_ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return "%02d:%02d:%02d,%03d" % (h, m, s, ms)


def _as_cue(obj) -> SubtitleCue:
    return obj if isinstance(obj, SubtitleCue) else SubtitleCue.from_dict(obj)


def cues_to_srt(cues) -> str:
    ordered = sorted((_as_cue(c) for c in cues or []),
                     key=lambda c: (c.start, c.end))
    blocks = []
    for i, cue in enumerate(ordered, 1):
        blocks.append("%d\n%s --> %s\n%s" % (
            i, _srt_timestamp(cue.start), _srt_timestamp(cue.end), cue.text))
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def parse_srt(text: str, media_id: str = "") -> list[SubtitleCue]:
    cues: list[SubtitleCue] = []
    body = (text or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    for block in re.split(r"\n\s*\n", body):
        lines = [ln for ln in block.split("\n")]
        time_idx = next((i for i, ln in enumerate(lines)
                         if _SRT_TIME.search(ln)), None)
        if time_idx is None:
            continue
        m = _SRT_TIME.search(lines[time_idx])
        g = [int(x) for x in m.groups()]
        start = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000.0
        end = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000.0
        cue_text = "\n".join(lines[time_idx + 1:]).strip()
        if cue_text and end > start:
            cues.append(SubtitleCue(media_id=media_id, start=start,
                                    end=end, text=cue_text))
    return cues


def cues_to_csv(cues, media_map=None) -> str:
    """CSV with columns media_id,filename,start,end,text."""
    media_map = media_map or {}
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["media_id", "filename", "start", "end", "text"])
    for cue in sorted((_as_cue(c) for c in cues or []),
                      key=lambda c: (c.media_id, c.start)):
        entry = media_map.get(cue.media_id, "")
        if isinstance(entry, dict):
            filename = entry.get("filename", "")
        elif isinstance(entry, str):
            filename = entry
        else:
            filename = getattr(entry, "filename", "") or ""
        writer.writerow([cue.media_id, filename,
                         "%.3f" % cue.start, "%.3f" % cue.end, cue.text])
    return buf.getvalue()


def retime_cues_to_timeline(cues, clips) -> list[SubtitleCue]:
    """Map source-time cues onto the timeline.

    Cues (or parts of cues) in removed ranges are dropped; cues crossing a
    clip boundary are clipped to the kept portion. A cue kept by several
    clips yields one timeline cue per clip.
    """
    if hasattr(clips, "clips"):
        clips = clips.clips
    ordered = sorted(
        (c if not isinstance(c, dict) else _clip_from_dict(c) for c in clips or []),
        key=lambda c: c.order)
    offsets: list[tuple[object, float]] = []
    offset = 0.0
    for clip in ordered:
        offsets.append((clip, offset))
        offset += max(0.0, clip.source_out - clip.source_in)

    out: list[SubtitleCue] = []
    for raw in cues or []:
        cue = _as_cue(raw)
        made = 0
        for clip, clip_offset in offsets:
            if clip.media_id != cue.media_id:
                continue
            start = max(cue.start, clip.source_in)
            end = min(cue.end, clip.source_out)
            if end <= start:
                continue
            made += 1
            out.append(SubtitleCue(
                id=cue.id if made == 1 else "%s-%d" % (cue.id, made),
                media_id=cue.media_id,
                start=round(clip_offset + (start - clip.source_in), 3),
                end=round(clip_offset + (end - clip.source_in), 3),
                text=cue.text))
    return sorted(out, key=lambda c: (c.start, c.end))


def _clip_from_dict(d):
    from .models import TimelineClip
    return TimelineClip.from_dict(d)


def merge_cues(cues, ids) -> list[SubtitleCue]:
    """Merge the cues named by ids into one; returns the full cue list."""
    cue_list = [_as_cue(c) for c in cues or []]
    wanted = set(ids or [])
    selected = [c for c in cue_list if c.id in wanted]
    if len(selected) < 2:
        return cue_list
    selected.sort(key=lambda c: c.start)
    merged = SubtitleCue(
        id=selected[0].id,
        media_id=selected[0].media_id,
        start=min(c.start for c in selected),
        end=max(c.end for c in selected),
        text="\n".join(c.text for c in selected if c.text))
    out: list[SubtitleCue] = []
    inserted = False
    for cue in cue_list:
        if cue.id in wanted:
            if not inserted:
                out.append(merged)
                inserted = True
            continue
        out.append(cue)
    return out


def split_cue(cue, at: float) -> list[SubtitleCue]:
    """Split a cue at absolute source time `at` into two cues."""
    cue = _as_cue(cue)
    if not (cue.start < at < cue.end):
        raise ValueError("切分時間必須在字幕區間內")
    ratio = (at - cue.start) / (cue.end - cue.start)
    text = cue.text
    cut = int(round(len(text) * ratio))
    # Prefer splitting at a nearby space when one exists.
    if 0 < cut < len(text):
        spaces = [i for i, ch in enumerate(text) if ch in " \t\n"]
        if spaces:
            nearest = min(spaces, key=lambda i: abs(i - cut))
            if abs(nearest - cut) <= max(4, len(text) // 4):
                cut = nearest
    first_text = text[:cut].strip()
    second_text = text[cut:].strip()
    return [
        SubtitleCue(id=cue.id, media_id=cue.media_id,
                    start=cue.start, end=float(at), text=first_text),
        SubtitleCue(id=uuid.uuid4().hex, media_id=cue.media_id,
                    start=float(at), end=cue.end, text=second_text),
    ]

"""快速初剪: automatically pick short clips from every imported video.

Rules (defaults from the product spec):
- Videos are assembled chronologically: capture date, then filename.
- Each pick is 3.0-3.5s; a long video contributes several picks spaced
  across it (one per `spacing` seconds), skipping ~0.5s handles at the
  head/tail. Picks never overlap.
- A video no longer than max_len contributes one whole clip (so a <3s
  video is used whole); a slightly longer one contributes one trimmed
  clip inside the handles when possible.
- Strategy "scene" snaps each pick to a nearby scene start when scene
  data is available; "even" always spaces picks evenly.
Pure logic: media items only need id/filename/duration/capture_date.
"""
from __future__ import annotations

from dataclasses import dataclass

from .selection import SelectionRange, SelectionSet

STRATEGIES = ("scene", "even")


@dataclass
class QuickCutSettings:
    min_len: float = 3.0
    max_len: float = 3.5
    strategy: str = "scene"        # scene|even
    max_per_video: int = 0         # 0 = unlimited
    spacing: float = 15.0          # one pick per this many seconds
    handle: float = 0.5            # seconds skipped at head/tail

    def normalized(self) -> "QuickCutSettings":
        min_len = max(0.5, float(self.min_len or 3.0))
        max_len = max(min_len, float(self.max_len or min_len))
        return QuickCutSettings(
            min_len=min_len, max_len=max_len,
            strategy=self.strategy if self.strategy in STRATEGIES else "scene",
            max_per_video=max(0, int(self.max_per_video or 0)),
            spacing=max(max_len, float(self.spacing or 15.0)),
            handle=max(0.0, float(self.handle or 0.0)))

    @classmethod
    def from_project_settings(cls, settings) -> "QuickCutSettings":
        if settings is None:
            return cls()
        get = (lambda k, d: settings.get(k, d)) if isinstance(settings, dict) \
            else (lambda k, d: getattr(settings, k, d))
        return cls(min_len=get("quick_min_len", 3.0),
                   max_len=get("quick_max_len", 3.5),
                   strategy=get("quick_strategy", "scene"),
                   max_per_video=get("quick_max_per_video", 0),
                   spacing=get("quick_spacing", 15.0)).normalized()


def chronological(media_list) -> list:
    """Capture date first (unknown dates last), then filename."""
    def key(item):
        date = str(getattr(item, "capture_date", "") or "")
        name = str(getattr(item, "filename", "") or "").lower()
        return (0 if date else 1, date, name,
                int(getattr(item, "sort_order", 0) or 0))
    return sorted(media_list or [], key=key)


def clip_count(duration: float, settings: QuickCutSettings) -> int:
    """How many picks a video of `duration` contributes."""
    s = settings.normalized()
    duration = float(duration or 0)
    if duration <= 0:
        return 0
    if duration <= s.max_len:
        return 1
    usable = duration - 2 * s.handle
    if usable <= s.max_len:
        return 1
    target = (s.min_len + s.max_len) / 2.0
    count = max(1, round(usable / s.spacing))
    count = min(count, max(1, int(usable // target)))  # never overlap
    if s.max_per_video:
        count = min(count, s.max_per_video)
    return count


def _scene_starts(scenes, min_len: float) -> list[float]:
    """Candidate starts from scene ranges, preferring scenes long enough
    to hold a pick without crossing the next cut."""
    ranges = []
    for scene in scenes or []:
        if isinstance(scene, dict):
            start, end = scene.get("start", 0), scene.get("end", 0)
        elif isinstance(scene, (list, tuple)):
            start, end = scene[0], scene[1]
        else:
            start, end = getattr(scene, "start", 0), getattr(scene, "end", 0)
        if float(end) > float(start):
            ranges.append((float(start), float(end)))
    long_enough = [s for s, e in ranges if e - s >= min_len]
    return sorted(long_enough or [s for s, _ in ranges])


def pick_ranges_for(duration: float, settings: QuickCutSettings,
                    scenes=None) -> list[tuple[float, float]]:
    """(start, end) picks inside one video, in time order."""
    s = settings.normalized()
    duration = float(duration or 0)
    count = clip_count(duration, s)
    if count == 0:
        return []
    if duration <= s.max_len:
        return [(0.0, round(duration, 3))]          # whole clip
    target = (s.min_len + s.max_len) / 2.0
    usable_start, usable_end = s.handle, duration - s.handle
    if count == 1:
        usable = usable_end - usable_start
        length = target if usable >= target else \
            min(s.max_len, max(s.min_len, usable))
        length = min(length, duration)
        start = (duration - length) / 2.0 if usable_end - usable_start < s.min_len \
            else usable_start + (usable_end - usable_start - length) / 2.0
        start = max(0.0, min(start, duration - length))
        return [(round(start, 3), round(start + length, 3))]

    slot = (usable_end - usable_start) / count
    starts = _scene_starts(scenes, s.min_len) if s.strategy == "scene" else []
    used: set[float] = set()
    picks: list[tuple[float, float]] = []
    prev_end = usable_start
    for i in range(count):
        ideal = usable_start + slot * i + (slot - target) / 2.0
        low = max(usable_start + slot * i, prev_end)
        high = min(usable_start + slot * (i + 1) - target,
                   usable_end - target)
        start = ideal
        candidates = [c for c in starts
                      if c not in used and low - 0.001 <= c <= high + 0.001]
        if candidates:
            start = min(candidates, key=lambda c: abs(c - ideal))
            used.add(start)
        start = max(low, min(start, max(low, high)))
        picks.append((round(start, 3), round(start + target, 3)))
        prev_end = start + target
    return picks


def quick_cut(media_list, settings: QuickCutSettings | None = None,
              scenes_by_media: dict | None = None) -> SelectionSet:
    """Pick clips from all videos in chronological order."""
    s = (settings or QuickCutSettings()).normalized()
    scenes_by_media = scenes_by_media or {}
    selection = SelectionSet(min_length=min(0.1, s.min_len))
    for media in chronological(media_list):
        duration = float(getattr(media, "duration", 0) or 0)
        for start, end in pick_ranges_for(
                duration, s, scenes_by_media.get(media.id)):
            # Bypass merge-on-add: picks are already non-overlapping and
            # a whole short clip must survive even below min_length.
            selection.append_range(SelectionRange(
                media_id=media.id, start=start, end=end))
    return selection


def summarize(selection: SelectionSet, media_list=None) -> dict:
    per_media: dict[str, int] = {}
    for rng in selection:
        per_media[rng.media_id] = per_media.get(rng.media_id, 0) + 1
    return {"clips": len(selection), "videos": len(per_media),
            "total_duration": selection.total_duration(),
            "per_media": per_media}

"""Selection ranges: ordered (media, start, end) picks for rough cutting.

Pure logic, no Qt / ffmpeg. A SelectionSet keeps ranges in the order the
user (or quick-cut) chose them; overlapping or adjacent ranges on the same
media are merged so the timeline never contains duplicated footage.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from .models import TimelineClip

MIN_LENGTH = 0.1
MERGE_GAP = 0.05


@dataclass
class SelectionRange:
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    media_id: str = ""
    start: float = 0.0
    end: float = 0.0
    order: int = 0

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)

    def to_dict(self) -> dict:
        return {"id": self.id, "media_id": self.media_id,
                "start": round(float(self.start), 3),
                "end": round(float(self.end), 3), "order": int(self.order)}

    @classmethod
    def from_dict(cls, data: dict | None) -> "SelectionRange":
        data = dict(data or {})
        return cls(id=str(data.get("id") or uuid.uuid4().hex),
                   media_id=str(data.get("media_id") or ""),
                   start=float(data.get("start") or 0),
                   end=float(data.get("end") or 0),
                   order=int(data.get("order") or 0))


class SelectionSet:
    """Ordered selection ranges with merge / clamp / reorder semantics."""

    def __init__(self, ranges=None, min_length: float = MIN_LENGTH,
                 merge_gap: float = MERGE_GAP):
        self.min_length = max(0.01, float(min_length))
        self.merge_gap = max(0.0, float(merge_gap))
        self._ranges: list[SelectionRange] = []
        for item in ranges or []:
            rng = item if isinstance(item, SelectionRange) \
                else SelectionRange.from_dict(item)
            if rng.end > rng.start:
                self._ranges.append(rng)
        self._ranges.sort(key=lambda r: r.order)
        self._renumber()

    # -- helpers --------------------------------------------------------
    def _renumber(self) -> None:
        for i, rng in enumerate(self._ranges):
            rng.order = i

    @property
    def ranges(self) -> list[SelectionRange]:
        return list(self._ranges)

    def __len__(self) -> int:
        return len(self._ranges)

    def __iter__(self):
        return iter(self.ranges)

    def get(self, range_id: str) -> SelectionRange | None:
        return next((r for r in self._ranges if r.id == range_id), None)

    def ranges_for(self, media_id: str) -> list[SelectionRange]:
        return [r for r in self._ranges if r.media_id == media_id]

    def total_duration(self, media_id: str | None = None) -> float:
        return round(sum(r.duration for r in self._ranges
                         if media_id is None or r.media_id == media_id), 3)

    def _clamp(self, start, end, duration):
        start, end = float(start), float(end)
        if end < start:
            start, end = end, start
        start = max(0.0, start)
        if duration:
            duration = float(duration)
            start = min(start, duration)
            end = min(end, duration)
        return round(start, 3), round(max(start, end), 3)

    # -- mutations ------------------------------------------------------
    def add(self, media_id: str, start: float, end: float,
            duration: float | None = None) -> SelectionRange | None:
        """Add a range; returns the (possibly merged) range or None when
        the clamped range is shorter than min_length.

        Merging: ranges on the same media that overlap or sit within
        merge_gap are absorbed; the merged range takes the earliest
        position among the absorbed ranges so chosen order is stable.
        A brand-new range is appended at the end.
        """
        start, end = self._clamp(start, end, duration)
        if end - start < self.min_length:
            return None
        absorbed = [r for r in self._ranges if r.media_id == media_id
                    and start <= r.end + self.merge_gap
                    and r.start <= end + self.merge_gap]
        if not absorbed:
            rng = SelectionRange(media_id=media_id, start=start, end=end,
                                 order=len(self._ranges))
            self._ranges.append(rng)
            self._renumber()
            return rng
        merged = SelectionRange(
            id=absorbed[0].id, media_id=media_id,
            start=min([start] + [r.start for r in absorbed]),
            end=max([end] + [r.end for r in absorbed]))
        insert_at = min(self._ranges.index(r) for r in absorbed)
        self._ranges = [r for r in self._ranges if r not in absorbed]
        self._ranges.insert(insert_at, merged)
        self._renumber()
        return merged

    def append_range(self, rng: SelectionRange) -> SelectionRange:
        """Append without merging (caller guarantees no overlap)."""
        rng.order = len(self._ranges)
        self._ranges.append(rng)
        return rng

    def update(self, range_id: str, start: float, end: float,
               duration: float | None = None) -> SelectionRange | None:
        """Move/resize a range in place (then merge overlaps it creates).

        Invalid (too short) updates keep the old range and return None.
        """
        rng = self.get(range_id)
        if rng is None:
            return None
        start, end = self._clamp(start, end, duration)
        if end - start < self.min_length:
            return None
        index = self._ranges.index(rng)
        media_id = rng.media_id
        self._ranges.remove(rng)
        absorbed = [r for r in self._ranges if r.media_id == media_id
                    and start <= r.end + self.merge_gap
                    and r.start <= end + self.merge_gap]
        merged = SelectionRange(
            id=range_id, media_id=media_id,
            start=min([start] + [r.start for r in absorbed]),
            end=max([end] + [r.end for r in absorbed]))
        insert_at = min([index] + [self._ranges.index(r) for r in absorbed])
        self._ranges = [r for r in self._ranges if r not in absorbed]
        self._ranges.insert(min(insert_at, len(self._ranges)), merged)
        self._renumber()
        return merged

    def remove(self, range_id: str) -> bool:
        rng = self.get(range_id)
        if rng is None:
            return False
        self._ranges.remove(rng)
        self._renumber()
        return True

    def clear(self, media_id: str | None = None) -> None:
        if media_id is None:
            self._ranges = []
        else:
            self._ranges = [r for r in self._ranges if r.media_id != media_id]
        self._renumber()

    def move(self, range_id: str, new_index: int) -> bool:
        rng = self.get(range_id)
        if rng is None:
            return False
        self._ranges.remove(rng)
        new_index = max(0, min(int(new_index), len(self._ranges)))
        self._ranges.insert(new_index, rng)
        self._renumber()
        return True

    def move_up(self, range_id: str) -> bool:
        rng = self.get(range_id)
        if rng is None or rng.order == 0:
            return False
        return self.move(range_id, rng.order - 1)

    def move_down(self, range_id: str) -> bool:
        rng = self.get(range_id)
        if rng is None or rng.order >= len(self._ranges) - 1:
            return False
        return self.move(range_id, rng.order + 1)

    # -- conversion / persistence --------------------------------------
    def to_timeline_clips(self, start_order: int = 0) -> list[TimelineClip]:
        """Timeline clips in chosen order (export-ready)."""
        return [TimelineClip(media_id=r.media_id, source_in=r.start,
                             source_out=r.end, order=start_order + i)
                for i, r in enumerate(self._ranges)]

    def to_dict(self) -> dict:
        return {"ranges": [r.to_dict() for r in self._ranges]}

    @classmethod
    def from_dict(cls, data) -> "SelectionSet":
        if not data:
            return cls()
        ranges = data.get("ranges", []) if isinstance(data, dict) else data
        return cls(ranges)

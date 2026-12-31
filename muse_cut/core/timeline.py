"""Timeline clip list with undo/redo and timecode formatting."""
from __future__ import annotations

import copy

from .models import TimelineClip


def format_timecode(seconds: float, fps: float = 30) -> str:
    """Format seconds as HH:MM:SS:FF."""
    seconds = max(0.0, float(seconds or 0))
    fps = float(fps or 30)
    total_frames = int(round(seconds * fps))
    frames = int(total_frames % round(fps)) if fps >= 1 else 0
    total_seconds = int(total_frames // round(fps)) if fps >= 1 else int(seconds)
    h, rem = divmod(total_seconds, 3600)
    m, s = divmod(rem, 60)
    return "%02d:%02d:%02d:%02d" % (h, m, s, frames)


def format_clock(seconds: float) -> str:
    """Format seconds as MM:SS.s (minutes may exceed 59)."""
    seconds = max(0.0, float(seconds or 0))
    minutes = int(seconds // 60)
    rest = seconds - minutes * 60
    return "%02d:%04.1f" % (minutes, rest)


class Timeline:
    """Ordered clips with snapshot undo/redo.

    Mutations (add/remove/move/trim) push an undo snapshot and clear redo.
    """

    def __init__(self, clips=None):
        self.clips: list[TimelineClip] = []
        for clip in clips or []:
            self.clips.append(self._coerce(clip))
        self.clips.sort(key=lambda c: c.order)
        self._renumber()
        self._undo_stack: list[list[dict]] = []
        self._redo_stack: list[list[dict]] = []

    # -- helpers --------------------------------------------------------
    @staticmethod
    def _coerce(clip) -> TimelineClip:
        if isinstance(clip, TimelineClip):
            return copy.deepcopy(clip)
        return TimelineClip.from_dict(dict(clip))

    def _renumber(self) -> None:
        # List position is authoritative; only __init__ sorts by order.
        for i, clip in enumerate(self.clips):
            clip.order = i

    def _snapshot(self) -> list[dict]:
        return [c.to_dict() for c in self.clips]

    def _restore(self, snapshot: list[dict]) -> None:
        self.clips = [TimelineClip.from_dict(copy.deepcopy(d)) for d in snapshot]
        self._renumber()

    def _push_undo(self) -> None:
        self._undo_stack.append(self._snapshot())
        self._redo_stack.clear()

    def _find(self, clip_id: str) -> TimelineClip | None:
        return next((c for c in self.clips if c.id == clip_id), None)

    def __len__(self) -> int:
        return len(self.clips)

    def __iter__(self):
        return iter(self.clips)

    # -- mutations ------------------------------------------------------
    def add(self, clip, source_in: float | None = None,
            source_out: float | None = None) -> TimelineClip:
        """Add a TimelineClip, or add(media_id, source_in, source_out)."""
        if isinstance(clip, str):
            new = TimelineClip(media_id=clip,
                               source_in=float(source_in or 0),
                               source_out=float(source_out or 0))
        else:
            new = self._coerce(clip)
        if new.source_out <= new.source_in:
            raise ValueError("片段結束時間必須大於開始時間")
        self._push_undo()
        new.order = len(self.clips)
        self.clips.append(new)
        self._renumber()
        return new

    def remove(self, clip_id: str) -> bool:
        clip = self._find(clip_id)
        if clip is None:
            return False
        self._push_undo()
        self.clips.remove(clip)
        self._renumber()
        return True

    def move(self, clip_id: str, new_index: int) -> bool:
        clip = self._find(clip_id)
        if clip is None:
            return False
        new_index = max(0, min(int(new_index), len(self.clips) - 1))
        self._push_undo()
        self.clips.remove(clip)
        self.clips.insert(new_index, clip)
        self._renumber()
        return True

    def trim(self, clip_id: str, source_in: float, source_out: float) -> bool:
        clip = self._find(clip_id)
        if clip is None:
            return False
        source_in = max(0.0, float(source_in))
        source_out = float(source_out)
        if source_out <= source_in:
            raise ValueError("片段結束時間必須大於開始時間")
        self._push_undo()
        clip.source_in = source_in
        clip.source_out = source_out
        return True

    # -- queries --------------------------------------------------------
    def total_duration(self) -> float:
        return round(sum(c.duration for c in self.clips), 3)

    def timeline_offset(self, clip_id: str) -> float:
        offset = 0.0
        for clip in self.clips:
            if clip.id == clip_id:
                return round(offset, 3)
            offset += clip.duration
        raise KeyError("找不到片段 %s" % clip_id)

    def source_to_timeline(self, media_id: str, t: float) -> float | None:
        """Map a source time to timeline time, or None if removed/absent."""
        offset = 0.0
        for clip in self.clips:
            if clip.media_id == media_id \
                    and clip.source_in <= t <= clip.source_out:
                return round(offset + (t - clip.source_in), 3)
            offset += clip.duration
        return None

    # -- undo/redo ------------------------------------------------------
    def undo(self) -> bool:
        if not self._undo_stack:
            return False
        self._redo_stack.append(self._snapshot())
        self._restore(self._undo_stack.pop())
        return True

    def redo(self) -> bool:
        if not self._redo_stack:
            return False
        self._undo_stack.append(self._snapshot())
        self._restore(self._redo_stack.pop())
        return True

    @property
    def can_undo(self) -> bool:
        return bool(self._undo_stack)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo_stack)

    # -- serialization --------------------------------------------------
    def to_dict(self) -> dict:
        return {"clips": [c.to_dict() for c in self.clips]}

    @classmethod
    def from_dict(cls, data: dict | None) -> "Timeline":
        if not data:
            return cls()
        clips = data.get("clips", []) if isinstance(data, dict) else data
        return cls(clips)

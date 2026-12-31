"""Data models for Muse Cut (dataclasses with to_dict/from_dict)."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field, fields
from typing import Any


def _new_id() -> str:
    return uuid.uuid4().hex


def _from_dict(cls, data: dict | None):
    if data is None:
        return cls()
    if isinstance(data, cls):
        return data
    known = {f.name for f in fields(cls)}
    kwargs = {k: v for k, v in dict(data).items() if k in known}
    obj = cls(**kwargs)
    # Coerce numeric / bool fields that may arrive as strings from JSON/SQLite.
    for f in fields(cls):
        val = getattr(obj, f.name)
        ann = str(f.type)
        try:
            if val is None:
                continue
            if "float" in ann and not isinstance(val, float):
                setattr(obj, f.name, float(val))
            elif ann == "int" and not isinstance(val, int):
                setattr(obj, f.name, int(float(val)))
            elif ann == "bool" and not isinstance(val, bool):
                setattr(obj, f.name, val in (1, "1", True, "true", "True"))
        except (TypeError, ValueError):
            pass
    return obj


@dataclass
class MediaItem:
    id: str = field(default_factory=_new_id)
    path: str = ""
    filename: str = ""
    duration: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    capture_date: str | None = None
    capture_source: str = "unknown"  # metadata|quicktime|file|manual|unknown
    subtitle_enabled: bool = False
    subtitle_lang: str = "auto"
    sort_order: int = 0
    missing: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}

    @classmethod
    def from_dict(cls, data: dict | None) -> "MediaItem":
        return _from_dict(cls, data)


@dataclass
class Segment:
    id: str = field(default_factory=_new_id)
    media_id: str = ""
    start: float = 0.0
    end: float = 0.0
    kind: str = "scene"  # scene|silence|manual
    decision: str = "REVIEW"  # KEEP|REMOVE|REVIEW
    reason: str = ""
    manual: bool = False
    confidence: float = 0.0  # 0..1 AI confidence; 0 = unknown/manual

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)

    def to_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}

    @classmethod
    def from_dict(cls, data: dict | None) -> "Segment":
        return _from_dict(cls, data)


@dataclass
class SubtitleCue:
    id: str = field(default_factory=_new_id)
    media_id: str = ""
    start: float = 0.0
    end: float = 0.0
    text: str = ""

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)

    def to_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}

    @classmethod
    def from_dict(cls, data: dict | None) -> "SubtitleCue":
        return _from_dict(cls, data)


@dataclass
class TimelineClip:
    id: str = field(default_factory=_new_id)
    media_id: str = ""
    source_in: float = 0.0
    source_out: float = 0.0
    order: int = 0

    @property
    def duration(self) -> float:
        return max(0.0, self.source_out - self.source_in)

    def to_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}

    @classmethod
    def from_dict(cls, data: dict | None) -> "TimelineClip":
        return _from_dict(cls, data)


@dataclass
class ProjectSettings:
    silence_db: float = -35.0
    silence_min: float = 1.5
    silence_buffer: float = 0.2
    scene_threshold: float = 27.0
    whisper_model: str = "small"
    export_dir: str = ""
    edit_mode: str = "ai"  # ai|quick
    quick_min_len: float = 3.0
    quick_max_len: float = 3.5
    quick_strategy: str = "scene"  # scene|even
    quick_max_per_video: int = 0  # 0 = unlimited
    quick_spacing: float = 15.0

    def to_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}

    @classmethod
    def from_dict(cls, data: dict | None) -> "ProjectSettings":
        return _from_dict(cls, data)

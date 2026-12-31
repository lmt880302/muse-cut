"""SQLite project storage for Muse Cut."""
from __future__ import annotations

import json
import os
import sqlite3
import time

from .models import MediaItem, ProjectSettings, Segment, SubtitleCue, TimelineClip

_SCHEMA = """
CREATE TABLE IF NOT EXISTS media (
    id TEXT PRIMARY KEY, path TEXT, filename TEXT, duration REAL,
    width INTEGER, height INTEGER, fps REAL, capture_date TEXT,
    capture_source TEXT, subtitle_enabled INTEGER, subtitle_lang TEXT,
    sort_order INTEGER, missing INTEGER
);
CREATE TABLE IF NOT EXISTS segments (
    id TEXT PRIMARY KEY, media_id TEXT, start REAL, end REAL, kind TEXT,
    decision TEXT, reason TEXT, manual INTEGER
);
CREATE TABLE IF NOT EXISTS cues (
    id TEXT PRIMARY KEY, media_id TEXT, start REAL, end REAL, text TEXT
);
CREATE TABLE IF NOT EXISTS timeline (
    id TEXT PRIMARY KEY, media_id TEXT, source_in REAL, source_out REAL,
    sort_order INTEGER
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS selections (
    id TEXT PRIMARY KEY, media_id TEXT, start REAL, end REAL,
    sort_order INTEGER
);
CREATE TABLE IF NOT EXISTS error_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, message TEXT
);
"""


def _as_dict(obj):
    if isinstance(obj, dict):
        return obj
    return obj.to_dict()


class ProjectDB:
    """Create or open a Muse Cut project database.

    save_* methods replace the full contents of their table, which matches
    how the GUI keeps the whole project state in memory.
    """

    def __init__(self, path: str):
        self.path = str(path)
        parent = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(parent, exist_ok=True)
        self._conn = sqlite3.connect(self.path)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        # Backward-compatible migration: older projects lack confidence.
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(segments)")}
        if "confidence" not in cols:
            self._conn.execute(
                "ALTER TABLE segments ADD COLUMN confidence REAL DEFAULT 0")
        self._conn.commit()

    # -- lifecycle ------------------------------------------------------
    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> "ProjectDB":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- media ----------------------------------------------------------
    def save_media(self, items) -> None:
        rows = []
        for i, item in enumerate(items or []):
            d = _as_dict(item)
            rows.append((
                d.get("id"), d.get("path", ""), d.get("filename", ""),
                float(d.get("duration") or 0), int(d.get("width") or 0),
                int(d.get("height") or 0), float(d.get("fps") or 0),
                d.get("capture_date"), d.get("capture_source", "unknown"),
                1 if d.get("subtitle_enabled") else 0,
                d.get("subtitle_lang", "auto"),
                int(d.get("sort_order", i) or 0),
                1 if d.get("missing") else 0,
            ))
        with self._conn:
            self._conn.execute("DELETE FROM media")
            self._conn.executemany(
                "INSERT OR REPLACE INTO media VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)

    def load_media(self) -> list[MediaItem]:
        cur = self._conn.execute("SELECT * FROM media ORDER BY sort_order, filename")
        out = []
        for r in cur.fetchall():
            d = dict(r)
            d["subtitle_enabled"] = bool(d["subtitle_enabled"])
            d["missing"] = bool(d["missing"])
            out.append(MediaItem.from_dict(d))
        return out

    # -- segments -------------------------------------------------------
    def save_segments(self, segments) -> None:
        rows = []
        for seg in segments or []:
            d = _as_dict(seg)
            rows.append((d.get("id"), d.get("media_id", ""),
                         float(d.get("start") or 0), float(d.get("end") or 0),
                         d.get("kind", "scene"), d.get("decision", "REVIEW"),
                         d.get("reason", ""), 1 if d.get("manual") else 0,
                         float(d.get("confidence") or 0)))
        with self._conn:
            self._conn.execute("DELETE FROM segments")
            self._conn.executemany(
                "INSERT OR REPLACE INTO segments VALUES (?,?,?,?,?,?,?,?,?)", rows)

    def load_segments(self) -> list[Segment]:
        cur = self._conn.execute("SELECT * FROM segments ORDER BY media_id, start")
        out = []
        for r in cur.fetchall():
            d = dict(r)
            d["manual"] = bool(d["manual"])
            out.append(Segment.from_dict(d))
        return out

    # -- selections (quick-cut / manual picks) --------------------------
    def save_selections(self, selection) -> None:
        ranges = selection.ranges if hasattr(selection, "ranges") else selection
        rows = []
        for i, rng in enumerate(ranges or []):
            d = _as_dict(rng)
            rows.append((d.get("id"), d.get("media_id", ""),
                         float(d.get("start") or 0), float(d.get("end") or 0),
                         int(d.get("order", i) if d.get("order") is not None else i)))
        with self._conn:
            self._conn.execute("DELETE FROM selections")
            self._conn.executemany(
                "INSERT OR REPLACE INTO selections VALUES (?,?,?,?,?)", rows)

    def load_selections(self):
        from .selection import SelectionRange, SelectionSet
        cur = self._conn.execute(
            'SELECT id, media_id, start, end, sort_order AS "order" '
            "FROM selections ORDER BY sort_order")
        return SelectionSet([SelectionRange.from_dict(dict(r))
                             for r in cur.fetchall()])

    # -- cues -----------------------------------------------------------
    def save_cues(self, cues) -> None:
        rows = []
        for cue in cues or []:
            d = _as_dict(cue)
            rows.append((d.get("id"), d.get("media_id", ""),
                         float(d.get("start") or 0), float(d.get("end") or 0),
                         d.get("text", "")))
        with self._conn:
            self._conn.execute("DELETE FROM cues")
            self._conn.executemany(
                "INSERT OR REPLACE INTO cues VALUES (?,?,?,?,?)", rows)

    def load_cues(self) -> list[SubtitleCue]:
        cur = self._conn.execute("SELECT * FROM cues ORDER BY media_id, start")
        return [SubtitleCue.from_dict(dict(r)) for r in cur.fetchall()]

    # -- timeline -------------------------------------------------------
    def save_timeline(self, clips) -> None:
        # Accept a Timeline object as well as a plain clip list.
        if hasattr(clips, "clips"):
            clips = clips.clips
        rows = []
        for i, clip in enumerate(clips or []):
            d = _as_dict(clip)
            rows.append((d.get("id"), d.get("media_id", ""),
                         float(d.get("source_in") or 0),
                         float(d.get("source_out") or 0),
                         int(d.get("order", i) if d.get("order") is not None else i)))
        with self._conn:
            self._conn.execute("DELETE FROM timeline")
            self._conn.executemany(
                "INSERT OR REPLACE INTO timeline VALUES (?,?,?,?,?)", rows)

    def load_timeline(self) -> list[TimelineClip]:
        cur = self._conn.execute(
            "SELECT id, media_id, source_in, source_out, sort_order AS \"order\" "
            "FROM timeline ORDER BY sort_order")
        return [TimelineClip.from_dict(dict(r)) for r in cur.fetchall()]

    # -- settings -------------------------------------------------------
    def save_settings(self, settings) -> None:
        d = _as_dict(settings) if settings is not None else {}
        with self._conn:
            self._conn.execute("DELETE FROM settings")
            self._conn.executemany(
                "INSERT INTO settings VALUES (?,?)",
                [(k, json.dumps(v, ensure_ascii=False)) for k, v in d.items()])

    def load_settings(self) -> ProjectSettings:
        cur = self._conn.execute("SELECT key, value FROM settings")
        d = {}
        for r in cur.fetchall():
            try:
                d[r["key"]] = json.loads(r["value"])
            except (TypeError, ValueError):
                d[r["key"]] = r["value"]
        return ProjectSettings.from_dict(d)

    # -- error log ------------------------------------------------------
    def log_error(self, msg: str) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO error_log (ts, message) VALUES (?,?)",
                (time.time(), str(msg)))

    def errors(self) -> list[str]:
        cur = self._conn.execute("SELECT message FROM error_log ORDER BY id")
        return [r["message"] for r in cur.fetchall()]

"""Media probing, capture dates, thumbnails and folder scanning.

Uses ffprobe/ffmpeg via subprocess. If exiftool is on PATH it is consulted
for capture-date tags; otherwise ffprobe tags are used. Original files are
only ever read, never modified.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone

from .models import MediaItem

VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".mkv", ".avi"}

# Generic container/stream creation tags, highest priority.
_METADATA_KEYS = (
    "creation_time", "creationtime", "create_date", "createdate",
    "datetimeoriginal", "date_time_original", "date", "recorded_date",
)
# QuickTime / Apple specific keys, second priority.
_QUICKTIME_MARKERS = ("quicktime", "com.apple")


def _parse_date_value(value) -> str | None:
    """Parse assorted date strings into an ISO string, or None."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.startswith("0000"):
        return None
    # EXIF style "2024:01:02 03:04:05" (optionally with tz offset)
    m = re.match(r"^(\d{4}):(\d{2}):(\d{2})[ T](\d{2}):(\d{2}):(\d{2})(.*)$", text)
    if m:
        text = "%s-%s-%sT%s:%s:%s%s" % m.groups()
    text = text.replace(" ", "T", 1) if "T" not in text and " " in text else text
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    # "+0800" -> "+08:00"
    m = re.search(r"([+-]\d{2})(\d{2})$", text)
    if m and ":" not in text[m.start():]:
        text = text[:m.start()] + m.group(1) + ":" + m.group(2)
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        for fmt in ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S",
                    "%Y-%m-%d", "%Y/%m/%dT%H:%M:%S"):
            try:
                dt = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    if dt.year < 1970:
        return None
    return dt.isoformat()


def parse_capture_date(tags: dict, file_ctime: float | None = None,
                       manual: str | None = None) -> tuple[str | None, str]:
    """Resolve capture date with priority metadata > QuickTime > file > manual.

    Returns (iso_string_or_None, source) where source is one of
    metadata|quicktime|file|manual|unknown.
    """
    norm: dict[str, object] = {}
    for key, value in (tags or {}).items():
        norm[str(key).strip().lower()] = value

    # 1. Generic metadata tags (exact key match, not QuickTime keys).
    for key in _METADATA_KEYS:
        if key in norm:
            iso = _parse_date_value(norm[key])
            if iso:
                return iso, "metadata"
    # Any other non-QuickTime key that looks like a creation date.
    for key, value in norm.items():
        if any(marker in key for marker in _QUICKTIME_MARKERS):
            continue
        if "creation" in key or "created" in key or "datetimeoriginal" in key:
            iso = _parse_date_value(value)
            if iso:
                return iso, "metadata"

    # 2. QuickTime / Apple tags.
    for key, value in norm.items():
        if any(marker in key for marker in _QUICKTIME_MARKERS):
            if "creation" in key or "date" in key or "time" in key:
                iso = _parse_date_value(value)
                if iso:
                    return iso, "quicktime"

    # 3. File creation/change time.
    if file_ctime:
        try:
            dt = datetime.fromtimestamp(float(file_ctime)).astimezone()
            return dt.isoformat(), "file"
        except (OverflowError, OSError, ValueError):
            pass

    # 4. Manually supplied date.
    if manual:
        iso = _parse_date_value(manual)
        if iso:
            return iso, "manual"

    return None, "unknown"


# Alias reflecting the full priority chain including the manual fallback.
resolve_capture_date = parse_capture_date


def _exiftool_tags(path: str) -> dict:
    exe = shutil.which("exiftool")
    if not exe:
        return {}
    try:
        proc = subprocess.run(
            [exe, "-json", "-time:all", "-s3", path],
            capture_output=True, text=True, timeout=30)
        # -s3 with -json is not combinable everywhere; fall back to plain json.
        data = None
        try:
            data = json.loads(proc.stdout)
        except ValueError:
            proc = subprocess.run([exe, "-json", path],
                                  capture_output=True, text=True, timeout=30)
            data = json.loads(proc.stdout)
        if isinstance(data, list) and data:
            return {str(k): v for k, v in data[0].items()}
    except Exception:
        return {}
    return {}


def _ffprobe(path: str) -> dict:
    proc = subprocess.run(
        ["ffprobe", "-v", "quiet", "-print_format", "json",
         "-show_format", "-show_streams", path],
        capture_output=True, text=True, timeout=60)
    if proc.returncode != 0 or not proc.stdout.strip():
        raise RuntimeError("無法讀取影片資訊 %s" % os.path.basename(path))
    return json.loads(proc.stdout)


def _fps(stream: dict) -> float:
    for key in ("avg_frame_rate", "r_frame_rate"):
        raw = stream.get(key) or ""
        if "/" in raw:
            num, _, den = raw.partition("/")
            try:
                if float(den):
                    return round(float(num) / float(den), 3)
            except ValueError:
                pass
        elif raw:
            try:
                return float(raw)
            except ValueError:
                pass
    return 0.0


def probe(path: str) -> MediaItem:
    """Probe a video file with ffprobe and return a MediaItem.

    Capture date priority: metadata > QuickTime > file time > manual.
    exiftool tags are merged in when exiftool is available.
    """
    path = str(path)
    info = _ffprobe(path)
    fmt = info.get("format") or {}
    streams = info.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    tags: dict = {}
    tags.update(fmt.get("tags") or {})
    for stream in streams:
        for k, v in (stream.get("tags") or {}).items():
            tags.setdefault(k, v)
    # exiftool, when present, may expose QuickTime dates ffprobe hides.
    for k, v in _exiftool_tags(path).items():
        tags.setdefault(k, v)

    try:
        duration = float(fmt.get("duration") or video.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    ctime = None
    try:
        st = os.stat(path)
        ctime = getattr(st, "st_birthtime", None) or st.st_ctime
    except OSError:
        pass
    capture_date, capture_source = parse_capture_date(tags, ctime)
    return MediaItem(
        path=path,
        filename=os.path.basename(path),
        duration=duration,
        width=int(video.get("width") or 0),
        height=int(video.get("height") or 0),
        fps=_fps(video),
        capture_date=capture_date,
        capture_source=capture_source,
        missing=not os.path.exists(path),
    )


def make_thumbnail(path: str, out_path: str, at: float = 1.0,
                   width: int = 320) -> str | None:
    """Extract a JPEG thumbnail with ffmpeg. Returns out_path or None."""
    out_path = str(out_path)
    parent = os.path.dirname(os.path.abspath(out_path))
    os.makedirs(parent, exist_ok=True)
    for seek in (max(0.0, float(at)), 0.0):
        proc = subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", str(seek), "-i", str(path),
             "-frames:v", "1", "-vf", "scale=%d:-2" % int(width),
             "-y", out_path],
            capture_output=True, text=True, timeout=60)
        if proc.returncode == 0 and os.path.isfile(out_path) \
                and os.path.getsize(out_path) > 0:
            return out_path
    return None


def scan_folder(folder: str, recursive: bool = True) -> list[str]:
    """Return sorted video file paths in a folder (mp4 mov m4v mkv avi)."""
    folder = str(folder)
    found: list[str] = []
    if recursive:
        for root, dirs, files in os.walk(folder):
            dirs.sort()
            for name in sorted(files):
                if os.path.splitext(name)[1].lower() in VIDEO_EXTS:
                    found.append(os.path.join(root, name))
    else:
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            return []
        for name in names:
            full = os.path.join(folder, name)
            if os.path.isfile(full) \
                    and os.path.splitext(name)[1].lower() in VIDEO_EXTS:
                found.append(full)
    return sorted(found)

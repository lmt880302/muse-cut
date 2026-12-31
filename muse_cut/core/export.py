"""Export module for Muse Cut.

Writes a best-effort CapCut Desktop / JianYing draft plus interchange
files (SRT / CSV / FCP7 XML / CMX3600 EDL / JSON).

IMPORTANT - honesty about verification:
    The CapCut draft written here is *unverified*.  It is built from
    public reverse-engineering references (see docs/CAPCUT_FORMAT.md),
    not from an official CapCut specification, and it has NOT been
    opened in a real CapCut Desktop 6.0.1 on Windows by this project.
    Treat ``CapCut_Project/`` as an experiment and always keep the
    SRT / XML / EDL / CSV fallbacks, which use documented formats.

Original media files are only referenced by absolute path.  They are
never copied, moved or modified by this module.
"""
from __future__ import annotations

import csv
import io
import json
import math
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import quote
from xml.etree import ElementTree as ET
from xml.dom import minidom

try:  # SPEC contract: models live in muse_cut.core.models
    from muse_cut.core.models import (  # noqa: F401  (re-exported for callers)
        MediaItem,
        ProjectSettings,
        Segment,
        SubtitleCue,
        TimelineClip,
    )
except Exception:  # pragma: no cover - models not present yet / partial tree
    MediaItem = ProjectSettings = Segment = SubtitleCue = TimelineClip = None  # type: ignore

US = 1_000_000  # microseconds per second; CapCut/JianYing time unit

# Version markers written into the draft.  These are best-effort values
# aimed at CapCut Desktop 6.0.1 (app_source "cc"); public references
# report CapCut 6.x-9.x local drafts as plain JSON with this shape, but
# the exact 6.0.1 values of version/new_version are unverified here.
# See docs/CAPCUT_FORMAT.md for how to copy them from a native draft.
CAPCUT_APP_VERSION = "6.0.1"
DRAFT_VERSION = 360000
DRAFT_NEW_VERSION = "75.0.0"  # matches real Jianying sample template.tmp


# --------------------------------------------------------------------------
# Small helpers tolerant of dataclasses, dicts and stub objects
# --------------------------------------------------------------------------

def _get(obj: Any, name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _to_dict(obj: Any) -> dict:
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return dict(obj)
    to_dict = getattr(obj, "to_dict", None)
    if callable(to_dict):
        try:
            return dict(to_dict())
        except Exception:
            pass
    return {k: v for k, v in vars(obj).items() if not k.startswith("_")}


def _f(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _i(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _us(seconds: float) -> int:
    """Seconds -> integer microseconds (round half away from zero-ish)."""
    return int(round(max(0.0, _f(seconds)) * US))


def _uuid_upper() -> str:
    return str(uuid.uuid4()).upper()


def _local_material_id(media: Any) -> str:
    """Deterministic id linking a video material to draft_meta_info.

    Public references report that newer CapCut builds resolve local
    media through ``materials.videos[].local_material_id`` pointing at
    a ``draft_materials`` type-0 entry in draft_meta_info.json, so both
    files must agree.  Deriving it with uuid5 from the media id + path
    keeps build_capcut_draft() and the meta builder in sync without
    shared state.
    """
    key = f"{_get(media, 'id', '')}|{_get(media, 'path', '')}"
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "muse-cut:" + key))


_WINDOWS_PATH = re.compile(r"^[A-Za-z]:[\\/]")


def _abs_path(path: Any) -> str:
    """Absolute path string; Windows paths pass through untouched.

    Export may run on Linux while the draft will be opened on Windows,
    so ``C:\\...`` / ``D:/...`` must not be mangled by pathlib.
    """
    p = str(path or "")
    if not p:
        return ""
    if _WINDOWS_PATH.match(p) or p.startswith("\\\\"):
        return p
    return os.path.abspath(os.path.expanduser(p))


def _filename(media: Any) -> str:
    name = str(_get(media, "filename", "") or "")
    if name:
        return name
    p = str(_get(media, "path", "") or "")
    return re.split(r"[\\/]", p)[-1] if p else ""


def _sorted_clips(clips: Iterable[Any] | None) -> list:
    return sorted(list(clips or []), key=lambda c: (_i(_get(c, "order", 0)), str(_get(c, "id", ""))))


def _clip_duration(clip: Any) -> float:
    return max(0.0, _f(_get(clip, "source_out")) - _f(_get(clip, "source_in")))


def _media_map(media: Iterable[Any] | None) -> dict:
    return {str(_get(m, "id", "")): m for m in (media or [])}


def _ratio(width: int, height: int) -> str:
    if width <= 0 or height <= 0:
        return "16:9"
    g = math.gcd(width, height)
    return f"{width // g}:{height // g}"


def _canvas(media_map: dict, clips: list) -> tuple[int, int, float]:
    """Canvas from the first timeline clip, else first media, else 1080p30."""
    candidates = []
    for clip in clips:
        m = media_map.get(str(_get(clip, "media_id", "")))
        if m is not None:
            candidates.append(m)
            break
    candidates.extend(media_map.values())
    for m in candidates:
        w, h = _i(_get(m, "width")), _i(_get(m, "height"))
        if w > 0 and h > 0:
            fps = _f(_get(m, "fps"), 30.0) or 30.0
            return w, h, fps
    return 1920, 1080, 30.0


def _draft_fps(fps: float) -> float:
    # Real sample template.tmp stores fps as a float (30.0).
    return round(float(fps or 30.0), 3)


# --------------------------------------------------------------------------
# Subtitle retiming (source time -> timeline time)
# --------------------------------------------------------------------------

def retime_cues_local(cues: Iterable[Any] | None, clips: Iterable[Any] | None) -> list[dict]:
    """Map cues from source time onto the timeline via clips.

    Cues (or parts of cues) that fall in removed ranges are dropped;
    cue boundaries are clipped to clip boundaries.  A cue spanning two
    kept ranges of the same media is split.  Returns plain dicts with
    timeline start/end plus original_start/original_end preserved.
    """
    ordered = _sorted_clips(clips)
    # (media_id, source_in, source_out, timeline_offset)
    spans = []
    offset = 0.0
    for clip in ordered:
        dur = _clip_duration(clip)
        if dur <= 0:
            continue
        spans.append((str(_get(clip, "media_id", "")), _f(_get(clip, "source_in")),
                      _f(_get(clip, "source_out")), offset))
        offset += dur

    out: list[dict] = []
    for cue in cues or []:
        media_id = str(_get(cue, "media_id", ""))
        start, end = _f(_get(cue, "start")), _f(_get(cue, "end"))
        if end <= start:
            continue
        pieces = []
        for m_id, s_in, s_out, t_off in spans:
            if m_id != media_id:
                continue
            lo, hi = max(start, s_in), min(end, s_out)
            if hi > lo:
                pieces.append((lo, hi, t_off, s_in))
        for idx, (lo, hi, t_off, s_in) in enumerate(pieces):
            d = _to_dict(cue)
            d.update({
                "id": str(_get(cue, "id", "")) + (f"#{idx + 1}" if len(pieces) > 1 else ""),
                "media_id": media_id,
                "start": round(t_off + (lo - s_in), 6),
                "end": round(t_off + (hi - s_in), 6),
                "original_start": lo,
                "original_end": hi,
                "text": str(_get(cue, "text", "") or ""),
            })
            out.append(d)
    out.sort(key=lambda d: (d["start"], d["end"], d["media_id"]))
    return out



def retime_cues(cues, clips) -> list[dict]:
    """Prefer core.subtitles.retime_cues_to_timeline, fall back locally."""
    try:
        from muse_cut.core.subtitles import retime_cues_to_timeline  # type: ignore

        result = retime_cues_to_timeline(list(cues or []), _sorted_clips(clips))
        dicts = []
        for cue in result or []:
            d = _to_dict(cue)
            d.setdefault("original_start", d.get("start"))
            d.setdefault("original_end", d.get("end"))
            dicts.append(d)
        dicts.sort(key=lambda d: (_f(d.get("start")), _f(d.get("end"))))
        # core.subtitles drops original source timing; recover it from
        # the local mapper (same clipping rules) for the CSV export.
        local = retime_cues_local(cues, clips)
        if len(local) == len(dicts):
            for d, loc in zip(dicts, local):
                d["original_start"] = loc["original_start"]
                d["original_end"] = loc["original_end"]
        return dicts
    except Exception:
        return retime_cues_local(cues, clips)


# --------------------------------------------------------------------------
# CapCut / JianYing draft construction
# --------------------------------------------------------------------------

_MATERIAL_CATEGORIES = [
    "ai_translates", "audio_balances", "audio_effects", "audio_fades", "audio_track_indexes", "audios", "beats", "canvases", "chromas", "color_curves", "digital_humans", "drafts", "effects", "flowers", "green_screens", "handwrites", "hsl", "images", "log_color_wheels", "loudnesses", "manual_deformations", "masks", "material_animations", "material_colors", "multi_language_refs", "placeholders", "plugin_effects", "primary_color_wheels", "realtime_denoises", "shapes", "smart_crops", "smart_relights", "sound_channel_mappings", "speeds", "stickers", "tail_leaders", "text_templates", "texts", "time_marks", "transitions", "video_effects", "video_trackings", "videos", "vocal_beautifys", "vocal_separations",
]


def _clip_transform(transform_y: float = 0.0) -> dict:
    return {
        "alpha": 1.0,
        "flip": {"horizontal": False, "vertical": False},
        "rotation": 0.0,
        "scale": {"x": 1.0, "y": 1.0},
        "transform": {"x": 0.0, "y": transform_y},
    }


def _base_segment(material_id: str, source_start: float, duration: float,
                  target_start: float, extra_refs: list, transform_y: float = 0.0) -> dict:
    return {
        "id": _uuid_upper(),
        "material_id": material_id,
        "target_timerange": {"start": _us(target_start), "duration": _us(duration)},
        "source_timerange": {"start": _us(source_start), "duration": _us(duration)},
        "render_timerange": {"start": 0, "duration": 0},
        "desc": "",
        "state": 0,
        "speed": 1.0,
        "is_loop": False,
        "is_tone_modify": False,
        "reverse": False,
        "intensifies_audio": False,
        "cartoon": False,
        "volume": 1.0,
        "last_nonzero_volume": 1.0,
        "clip": _clip_transform(transform_y),
        "uniform_scale": {"on": True, "value": 1.0},
        "hdr_settings": {"intensity": 1.0, "mode": 1, "nits": 1000},
        "enable_adjust": True,
        "enable_color_correct_adjust": False,
        "enable_color_curves": True,
        "enable_color_match_adjust": False,
        "enable_color_wheels": True,
        "enable_lut": True,
        "enable_smart_color_adjust": False,
        "visible": True,
        "group_id": "",
        "enable_color_adjust_pro": False,
        "track_attribute": 0,
        "track_render_index": 0,
        "render_index": 0,
        "template_id": "",
        "template_scene": "default",
        "common_keyframes": [],
        "keyframe_refs": [],
        "is_placeholder": False,
        "extra_material_refs": list(extra_refs),
        "is_ai_generate_content": False,
        "is_text_edit_overdub": False,
    }


def _video_material(media: Any, width: int, height: int) -> dict:
    return {
        "id": _uuid_upper(),
        "type": "video",
        "path": _abs_path(_get(media, "path", "")),
        "media_path": "",
        "local_id": "",
        "local_material_id": _local_material_id(media),
        "material_id": "",
        "material_name": _filename(media),
        "material_url": "",
        "duration": _us(_f(_get(media, "duration"))),
        "width": _i(_get(media, "width")) or width,
        "height": _i(_get(media, "height")) or height,
        "category_id": "",
        "category_name": "local",
        "check_flag": 63487,
        "crop": {"upper_left_x": 0.0, "upper_left_y": 0.0,
                 "upper_right_x": 1.0, "upper_right_y": 0.0,
                 "lower_left_x": 0.0, "lower_left_y": 1.0,
                 "lower_right_x": 1.0, "lower_right_y": 1.0},
        "crop_ratio": "free",
        "crop_scale": 1.0,
        "extra_type_option": 0,
        "formula_id": "",
        "freeze": None,
        "has_audio": True,
        "intensifies_audio_path": "",
        "intensifies_path": "",
        "is_ai_generate_content": False,
        "is_copyright": False,
        "is_text_edit_overdub": False,
        "matting": {"flag": 0, "has_use_quick_brush": False,
                    "has_use_quick_eraser": False, "interactiveTime": [],
                    "path": "", "strokes": []},
        "object_locked": None,
        "origin_material_id": "",
        "picture_from": "none",
        "picture_set_category_id": "",
        "picture_set_category_name": "",
        "request_id": "",
        "reverse_intensifies_path": "",
        "reverse_path": "",
        "smart_motion": None,
        "source": 0,
        "source_platform": 0,
        "stable": None,
        "team_id": "",
        "video_algorithm": {"algorithms": [], "deflicker": None,
                            "motion_blur_config": None, "noise_reduction": None,
                            "path": "", "quality_enhance": None,
                            "time_range": None},
    }


def _text_material(text: str) -> dict:
    # materials.texts[].content is JSON-in-JSON; style range offsets are
    # UTF-16 little-endian byte offsets (per public references), so a
    # CJK character counts 2 and an astral emoji counts 4.
    utf16_len = len(text.encode("utf-16-le"))
    content = {
        "text": text,
        "styles": [{
            "fill": {"alpha": 1.0,
                     "content": {"render_type": "solid",
                                 "solid": {"alpha": 1.0, "color": [1.0, 1.0, 1.0]}}},
            "font": {"path": "", "id": ""},
            "range": [0, utf16_len],
            "size": 5.0,
            "bold": False,
            "italic": False,
            "underline": False,
            "strokes": [{"content": {"render_type": "solid",
                                     "solid": {"alpha": 1.0, "color": [0.0, 0.0, 0.0]}},
                         "width": 0.08}],
        }],
    }
    return {
        "id": _uuid_upper(),
        "type": "text",
        "name": "",
        "content": json.dumps(content, ensure_ascii=False),
        "base_content": "",
        "add_type": 0,
        "alignment": 1,
        "background_alpha": 0.0,
        "background_color": "",
        "background_height": 0.14,
        "background_horizontal_offset": 0.0,
        "background_round_radius": 0.0,
        "background_style": 0,
        "background_vertical_offset": 0.0,
        "background_width": 0.14,
        "border_alpha": 1.0,
        "border_color": "",
        "border_width": 0.08,
        "caption_template_info": None,
        "check_flag": 7,
        "combo_info": {"text_templates": []},
        "current_words": {"end_time": [], "start_time": [], "text": []},
        "enable_path_typesetting": False,
        "fixed_height": -1.0,
        "fixed_width": -1.0,
        "font_category_id": "",
        "font_category_name": "",
        "font_id": "",
        "font_name": "",
        "font_path": "",
        "font_resource_id": "",
        "font_size": 5.0,
        "font_source_platform": 0,
        "font_team_id": "",
        "font_title": "none",
        "font_url": "",
        "fonts": [],
        "force_apply_line_max_width": False,
        "global_alpha": 1.0,
        "group_id": "",
        "has_shadow": False,
        "initial_scale": 1.0,
        "inner_padding": -1.0,
        "is_rich_text": False,
        "italic_degree": 0,
        "ktv_color": "",
        "language": "",
        "layer_weight": 1,
        "letter_spacing": 0.0,
        "line_feed": 1,
        "line_max_width": 0.82,
        "line_spacing": 0.02,
        "multi_language_current": "none",
        "original_size": [],
        "preset_category": "",
        "preset_category_id": "",
        "preset_id": "",
        "preset_index": 0,
        "preset_name": "",
        "recognize_task_id": "",
        "recognize_type": 0,
        "relevance_segment": [],
        "shadow_alpha": 0.9,
        "shadow_angle": -45.0,
        "shadow_color": "",
        "shadow_distance": 5.0,
        "shadow_point": {"x": 0.6363961030678928, "y": -0.6363961030678928},
        "shadow_smoothing": 0.45,
        "shape_clip_x": False,
        "shape_clip_y": False,
        "source_from": "",
        "style_name": "",
        "sub_type": 0,
        "subtitle_keywords": None,
        "text_alpha": 1.0,
        "text_color": "#FFFFFF",
        "text_curve": None,
        "text_exceeds_path_max_length": False,
        "text_loop_anim": None,
        "text_preset_resource_id": "",
        "text_size": 30,
        "text_to_audio_ids": [],
        "tts_auto_update": False,
        "typesetting": 0,
        "underline": False,
        "underline_offset": 0.22,
        "underline_width": 0.05,
        "use_effect_default_color": True,
        "words": {"end_time": [], "start_time": [], "text": []},
    }


def _platform() -> dict:
    return {
        "app_id": 3704,
        "app_source": "cc",
        "app_version": CAPCUT_APP_VERSION,
        "device_id": "",
        "hard_disk_id": "",
        "mac_address": "",
        "os": "windows",
        "os_version": "",
    }


def build_capcut_draft(media, clips, cues_timeline, project_name: str = "Muse Cut") -> dict:
    """Build a draft_content.json dict (best-effort, unverified).

    ``cues_timeline`` must already be retimed onto the timeline
    (see retime_cues).  Clips are placed back-to-back in ``order``;
    source_timerange is the kept source range, target_timerange the
    timeline placement, both in microseconds at speed 1.0.
    """
    media = list(media or [])
    ordered = _sorted_clips(clips)
    media_map = _media_map(media)
    width, height, fps = _canvas(media_map, ordered)
    now = int(time.time())

    materials: dict[str, list] = {name: [] for name in _MATERIAL_CATEGORIES}

    # One video material per distinct media used on the timeline
    # (fall back to all media when the timeline is empty).
    used_ids: list[str] = []
    for clip in ordered:
        mid = str(_get(clip, "media_id", ""))
        if mid in media_map and mid not in used_ids:
            used_ids.append(mid)
    if not used_ids:
        used_ids = [str(_get(m, "id", "")) for m in media]
    video_material_by_media: dict[str, dict] = {}
    for mid in used_ids:
        mat = _video_material(media_map[mid], width, height)
        video_material_by_media[mid] = mat
        materials["videos"].append(mat)

    video_segments = []
    target = 0.0
    for clip in ordered:
        mid = str(_get(clip, "media_id", ""))
        mat = video_material_by_media.get(mid)
        dur = _clip_duration(clip)
        if mat is None or dur <= 0:
            continue
        # Companion materials referenced via extra_material_refs.
        speed = {"id": _uuid_upper(), "curve_speed": None, "mode": 0,
                 "speed": 1.0, "type": "speed"}
        canvas = {"id": _uuid_upper(), "album_image": "", "blur": 0.0,
                  "color": "", "image": "", "image_id": "", "image_name": "",
                  "source_platform": 0, "team_id": "", "type": "canvas_color"}
        sound = {"id": _uuid_upper(), "audio_channel_mapping": 0,
                 "is_config_open": False, "type": "none"}
        materials["speeds"].append(speed)
        materials["canvases"].append(canvas)
        materials["sound_channel_mappings"].append(sound)
        seg = _base_segment(mat["id"], _f(_get(clip, "source_in")), dur, target,
                            [speed["id"], canvas["id"], sound["id"]])
        video_segments.append(seg)
        target += dur
    total_duration = target

    tracks = [{
        "id": _uuid_upper(), "type": "video", "name": "",
        "attribute": 0, "flag": 0, "is_default_name": True,
        "segments": video_segments,
    }]

    text_segments = []
    for cue in cues_timeline or []:
        start, end = _f(_get(cue, "start")), _f(_get(cue, "end"))
        text = str(_get(cue, "text", "") or "").strip()
        if end <= start or not text:
            continue
        mat = _text_material(text)
        materials["texts"].append(mat)
        # Subtitles sit low on the canvas: transform.y is up-positive,
        # 1.0 = half frame height (per public references).
        text_segments.append(_base_segment(mat["id"], 0.0, end - start, start,
                                           [], transform_y=-0.8))
    if text_segments:
        tracks.append({
            "id": _uuid_upper(), "type": "text", "name": "subtitle",
            "attribute": 0, "flag": 0, "is_default_name": False,
            "segments": text_segments,
        })

    return {
        "id": _uuid_upper(),
        "name": str(project_name or "Muse Cut"),
        "duration": _us(total_duration),
        "fps": _draft_fps(fps),
        "canvas_config": {"background": None, "height": height,
                          "ratio": "original", "width": width},
        "color_space": -1,
        "config": {
            "adjust_max_index": 1, "attachment_info": [],
            "combination_max_index": 1, "export_range": None,
            "extract_audio_last_index": 1, "lyrics_recognition_id": "",
            "lyrics_sync": True, "lyrics_taskinfo": [],
            "maintrack_adsorb": True, "material_save_mode": 0,
            "multi_language_current": "none", "multi_language_list": [],
            "multi_language_main": "none", "multi_language_mode": "none",
            "original_sound_last_index": 1, "record_audio_last_index": 1,
            "sticker_max_index": 1, "subtitle_keywords_config": None,
            "subtitle_recognition_id": "", "subtitle_sync": True,
            "subtitle_taskinfo": [], "system_font_list": [],
            "video_mute": False, "zoom_info_params": None,
        },
        "cover": None,
        "create_time": now,
        "update_time": now,
        "extra_info": None,
        "free_render_index_mode_on": False,
        "group_container": None,
        "keyframe_graph_list": [],
        "keyframes": {"adjusts": [], "audios": [], "effects": [],
                      "filters": [], "handwrites": [], "stickers": [],
                      "texts": [], "videos": []},
        "last_modified_platform": _platform(),
        "materials": materials,
        "mutable_config": None,
        "new_version": DRAFT_NEW_VERSION,
        "platform": _platform(),
        "relationships": [],
        "render_index_track_mode_on": False,
        "retouch_cover": None,
        "source": "default",
        "static_cover_image_path": "",
        "time_marks": None,
        "tracks": tracks,
        "version": DRAFT_VERSION,
    }


def build_draft_meta_info(media, clips, project_name: str, draft_id: str,
                          duration_us: int, draft_fold_path: str = "") -> dict:
    """Build draft_meta_info.json dict (best-effort, unverified).

    draft_materials group type 0 registers imported local media;
    entries are matched to timeline materials by local_material_id.
    """
    media = list(media or [])
    media_map = _media_map(media)
    used_ids: list[str] = []
    for clip in _sorted_clips(clips):
        mid = str(_get(clip, "media_id", ""))
        if mid in media_map and mid not in used_ids:
            used_ids.append(mid)
    if not used_ids:
        used_ids = [str(_get(m, "id", "")) for m in media]

    entries = []
    for mid in used_ids:
        m = media_map[mid]
        dur_us = _us(_f(_get(m, "duration")))
        entries.append({
            "create_time": -1,
            "duration": dur_us,
            "extra_info": _filename(m),
            "file_Path": _abs_path(_get(m, "path", "")),
            "height": _i(_get(m, "height")),
            "id": _local_material_id(m),
            "import_time": -1,
            "import_time_ms": -1,
            "item_source": 1,
            "md5": "",
            "metetype": "video",
            "roughcut_time_range": {"duration": dur_us, "start": 0},
            "sub_time_range": {"duration": -1, "start": -1},
            "type": 0,
            "width": _i(_get(m, "width")),
        })

    now_us = int(time.time() * US)
    return {
        "cloud_draft_cover": False,
        "cloud_draft_sync": False,
        "cloud_package_completed_time": -1,
        "draft_cloud_last_action_download": False,
        "draft_cloud_materials": [],
        "draft_cloud_purchase_info": "",
        "draft_cloud_template_id": "",
        "draft_cloud_tutorial_info": "",
        "draft_cloud_videocut_purchase_info": "",
        "draft_cover": "",
        "draft_deeplink_url": "",
        "draft_enterprise_info": {"draft_enterprise_extra": "",
                                  "draft_enterprise_id": "",
                                  "draft_enterprise_name": "",
                                  "enterprise_material": []},
        "draft_fold_path": draft_fold_path,
        "draft_id": draft_id,
        "draft_is_ai_packaging_used": False,
        "draft_is_ai_shorts": False,
        "draft_is_ai_translate": False,
        "draft_is_article_video_draft": False,
        "draft_is_cloud_temp_draft": False,
        "draft_is_from_deeplink": "local",
        "draft_is_invisible": False,
        "draft_is_pippit_draft": False,
        "draft_json_file": "",
        "draft_last_edited_platform": _platform(),
        "draft_materials": [{"type": 0, "value": entries},
                            {"type": 1, "value": []},
                            {"type": 2, "value": []}],
        "draft_materials_copied_info": [],
        "draft_name": str(project_name or "Muse Cut"),
        "draft_new_version": "",
        "draft_removable_storage_device": "",
        "draft_root_path": "",
        "draft_segment_extra_info": [],
        "draft_timeline_materials_size_": 0,
        "draft_type": "",
        "draft_videocut_purchase_info": "",
        "tm_draft_cloud_completed": -1,
        "tm_draft_cloud_entry_id": -1,
        "tm_draft_cloud_modified": 0,
        "tm_draft_cloud_parent_entry_id": -1,
        "tm_draft_cloud_space_id": -1,
        "tm_draft_cloud_user_id": -1,
        "tm_draft_create": now_us,
        "tm_draft_modified": now_us,
        "tm_draft_removed": 0,
        "tm_duration": int(duration_us),
    }


# --------------------------------------------------------------------------
# Interchange formats: SRT / CSV / XML / EDL
# --------------------------------------------------------------------------

def _srt_time(seconds: float) -> str:
    ms = int(round(max(0.0, _f(seconds)) * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def cues_to_srt_text(cues: Iterable[Any] | None) -> str:
    lines = []
    ordered = sorted((c for c in (cues or []) if _f(_get(c, "end")) > _f(_get(c, "start"))),
                     key=lambda c: (_f(_get(c, "start")), _f(_get(c, "end"))))
    for n, cue in enumerate(ordered, 1):
        lines.append(str(n))
        lines.append(f"{_srt_time(_f(_get(cue, 'start')))} --> {_srt_time(_f(_get(cue, 'end')))}")
        lines.append(str(_get(cue, "text", "") or "").strip())
        lines.append("")
    return "\n".join(lines)


def _timecode(seconds: float, fps: float) -> str:
    rate = max(1, int(round(fps or 30)))
    frames = int(round(max(0.0, _f(seconds)) * (fps or 30)))
    f = frames % rate
    total_s = frames // rate
    return f"{total_s // 3600:02d}:{(total_s // 60) % 60:02d}:{total_s % 60:02d}:{f:02d}"


def _frames(seconds: float, fps: float) -> int:
    return int(round(max(0.0, _f(seconds)) * (fps or 30)))


def _file_url(path: str) -> str:
    p = _abs_path(path)
    if _WINDOWS_PATH.match(p):
        return "file://localhost/" + quote(p.replace("\\", "/"), safe="/:")
    return "file://localhost" + quote(p, safe="/")


def build_timeline_xml(media, clips, project_name: str) -> str:
    """FCP7 xmeml v5 sequence (Premiere / Resolve interchange)."""
    media_map = _media_map(media)
    ordered = _sorted_clips(clips)
    width, height, fps = _canvas(media_map, ordered)
    timebase = max(1, int(round(fps)))
    ntsc = "TRUE" if abs(fps - round(fps)) > 0.01 else "FALSE"
    total = sum(_clip_duration(c) for c in ordered)

    def rate(parent):
        r = ET.SubElement(parent, "rate")
        ET.SubElement(r, "timebase").text = str(timebase)
        ET.SubElement(r, "ntsc").text = ntsc

    xmeml = ET.Element("xmeml", {"version": "5"})
    seq = ET.SubElement(xmeml, "sequence", {"id": "sequence-1"})
    ET.SubElement(seq, "name").text = str(project_name or "Muse Cut")
    ET.SubElement(seq, "duration").text = str(_frames(total, fps))
    rate(seq)
    media_el = ET.SubElement(seq, "media")

    for kind in ("video", "audio"):
        kind_el = ET.SubElement(media_el, kind)
        if kind == "video":
            fmt = ET.SubElement(kind_el, "format")
            sample = ET.SubElement(fmt, "samplecharacteristics")
            rate(sample)
            ET.SubElement(sample, "width").text = str(width)
            ET.SubElement(sample, "height").text = str(height)
        track = ET.SubElement(kind_el, "track")
        target = 0.0
        for n, clip in enumerate(ordered, 1):
            m = media_map.get(str(_get(clip, "media_id", "")))
            dur = _clip_duration(clip)
            if m is None or dur <= 0:
                continue
            item = ET.SubElement(track, "clipitem", {"id": f"{kind}-clip-{n}"})
            ET.SubElement(item, "name").text = _filename(m)
            ET.SubElement(item, "duration").text = str(_frames(_f(_get(m, "duration")), fps))
            rate(item)
            ET.SubElement(item, "start").text = str(_frames(target, fps))
            ET.SubElement(item, "end").text = str(_frames(target + dur, fps))
            ET.SubElement(item, "in").text = str(_frames(_f(_get(clip, "source_in")), fps))
            ET.SubElement(item, "out").text = str(_frames(_f(_get(clip, "source_out")), fps))
            file_el = ET.SubElement(item, "file", {"id": f"file-{_get(m, 'id', n)}"})
            ET.SubElement(file_el, "name").text = _filename(m)
            ET.SubElement(file_el, "pathurl").text = _file_url(str(_get(m, "path", "")))
            rate(file_el)
            ET.SubElement(file_el, "duration").text = str(_frames(_f(_get(m, "duration")), fps))
            target += dur

    rough = ET.tostring(xmeml, encoding="unicode")
    pretty = minidom.parseString(rough).toprettyxml(indent="  ", encoding="UTF-8")
    return pretty.decode("utf-8")


def build_timeline_edl(media, clips, project_name: str) -> str:
    """CMX3600 EDL, one V event per timeline clip."""
    media_map = _media_map(media)
    ordered = _sorted_clips(clips)
    _, _, fps = _canvas(media_map, ordered)
    lines = [f"TITLE: {project_name or 'Muse Cut'}", "FCM: NON-DROP FRAME", ""]
    target = 0.0
    event = 0
    for clip in ordered:
        m = media_map.get(str(_get(clip, "media_id", "")))
        dur = _clip_duration(clip)
        if m is None or dur <= 0:
            continue
        event += 1
        reel = re.sub(r"[^A-Za-z0-9]", "", Path(_filename(m)).stem)[:8].upper() or "AX"
        src_in, src_out = _f(_get(clip, "source_in")), _f(_get(clip, "source_out"))
        lines.append(
            f"{event:03d}  {reel:<8} V     C        "
            f"{_timecode(src_in, fps)} {_timecode(src_out, fps)} "
            f"{_timecode(target, fps)} {_timecode(target + dur, fps)}")
        lines.append(f"* FROM CLIP NAME: {_filename(m)}")
        lines.append(f"* SOURCE FILE: {_abs_path(_get(m, 'path', ''))}")
        if _get(m, "capture_date"):
            lines.append(f"* CAPTURE DATE: {_get(m, 'capture_date')}")
        lines.append("")
        target += dur
    return "\n".join(lines)


def _csv_text(rows: list[dict], fieldnames: list[str]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: row.get(k, "") for k in fieldnames})
    return buf.getvalue()


# --------------------------------------------------------------------------
# Full project export
# --------------------------------------------------------------------------

_INVALID_FOLDER = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _safe_folder_name(name: str) -> str:
    cleaned = _INVALID_FOLDER.sub("_", str(name or "Muse Cut")).strip().strip(".")
    return cleaned or "Muse Cut"


_README = """Muse Cut 匯出說明
================

重要 未經驗證
--------------
CapCut_Project 資料夾內的 draft_content.json 與 draft_meta_info.json
是依公開逆向工程資料產生的 best-effort 草稿
尚未在 Windows 的 CapCut Desktop 6.0.1 實機驗證
不保證 CapCut 能開啟 也不保證開啟後內容正確
請勿只依賴這份草稿 請同時保留 SRT XML EDL CSV 等備援檔案

原始影片只以絕對路徑引用 沒有複製 沒有修改
若影片搬移位置 草稿會找不到素材 需要在 CapCut 內重新連結

手動驗證步驟摘要
----------------
1 關閉 CapCut
2 備份 %LOCALAPPDATA%\\CapCut\\User Data\\Projects\\com.lveditor.draft
3 將 CapCut_Project 整個資料夾複製到上述 draft 資料夾 並改名為專案名稱
4 開啟 CapCut 檢查專案是否出現在列表 並能開啟
5 檢查片段順序 入出點 總長度 字幕位置與時間
6 若無法開啟或內容錯誤 保留錯誤截圖與 CapCut 版本
   並改用 timeline.xml 或 timeline.edl 匯入其他剪輯軟體
   字幕使用 Subtitles/subtitles_timeline.srt

完整步驟見 Muse Cut 的 docs/CAPCUT_FORMAT.md
"""


def _write_capcut_aux_files(paths: dict, draft: dict, media, clips) -> None:
    """Write sidecar files observed in a real Jianying draft folder.

    Structure derived from a user-supplied sample project (2026-12-31).
    In that sample draft_content.json/draft_meta_info.json were
    encrypted (Jianying 6.0+), but these sidecars were plain.  We emit
    minimal valid versions; unknown/binary files (draft.extra,
    draft_cover.jpg, .locked, .backup/) are intentionally not faked.
    """
    now = int(time.time())
    paths["draft_settings"].write_text(
        "[General]\r\n"
        "cloud_last_modify_platform=windows\r\n"
        f"draft_create_time={now}\r\n"
        f"draft_last_edit_time={now}\r\n"
        "real_edit_seconds=0\r\n"
        "real_edit_keys=1\r\n",
        encoding="utf-8")
    def _wj(path, data):
        Path(path).write_text(json.dumps(data, ensure_ascii=False),
                              encoding="utf-8")
    _wj(paths["attachment_pc_common"], {
        "ai_packaging_infos": [],
        "ai_packaging_report_info": {"caption_id_list": [], "task_id": "",
                                     "text_style": "", "tos_id": "",
                                     "video_category": ""},
        "commercial_music_category_ids": [],
        "pc_feature_flag": 0,
        "recognize_tasks": [],
        "template_item_infos": [],
        "unlock_template_ids": [],
    })
    canvas_h = int(draft.get("canvas_config", {}).get("height") or 720)
    _wj(paths["draft_agency_config"], {
        "marterials": None, "use_converter": True,
        "video_resolution": canvas_h,
    })
    media_map = _media_map(media)
    child_ids = []
    for clip in _sorted_clips(clips):
        m = media_map.get(str(_get(clip, "media_id", "")))
        if m is not None:
            lid = _local_material_id(m)
            if lid not in child_ids:
                child_ids.append(lid)
    _wj(paths["draft_virtual_store"], {
        "draft_materials": [],
        "draft_virtual_store": [
            {"type": 0, "value": [{"creation_time": 0, "display_name": "",
                                   "filter_type": 0, "id": "",
                                   "import_time": 0, "import_time_us": 0,
                                   "sort_sub_type": 0, "sort_type": 0}]},
            {"type": 1, "value": [{"child_id": cid, "parent_id": ""}
                                  for cid in child_ids]},
            {"type": 2, "value": []},
        ],
    })
    _wj(paths["key_value"], {})
    Path(paths["draft_biz_config"]).write_bytes(b"")



def export_project(out_dir, project_name, media, clips, cues, segments, settings) -> dict:
    """Export everything under ``out_dir/<Project_Name>/``.

    Returns a dict of string paths.  Originals are referenced by
    absolute path only; nothing is copied or modified.
    """
    media = list(media or [])
    ordered = _sorted_clips(clips)
    cues = list(cues or [])
    segments = list(segments or [])
    media_map = _media_map(media)
    cues_timeline = retime_cues(cues, ordered)

    root = Path(out_dir).expanduser() / _safe_folder_name(project_name)
    capcut_dir = root / "CapCut_Project"
    subs_dir = root / "Subtitles"
    capcut_dir.mkdir(parents=True, exist_ok=True)
    subs_dir.mkdir(parents=True, exist_ok=True)

    draft = build_capcut_draft(media, ordered, cues_timeline, project_name)
    meta = build_draft_meta_info(media, ordered, project_name, draft["id"],
                                 draft["duration"], draft_fold_path=str(capcut_dir))

    paths = {
        "root": root,
        "project_dir": root,
        "capcut_dir": capcut_dir,
        "draft_content": capcut_dir / "draft_content.json",
        "draft_meta_info": capcut_dir / "draft_meta_info.json",
        "readme_unverified": capcut_dir / "README_UNVERIFIED.txt",
        "draft_settings": capcut_dir / "draft_settings",
        "attachment_pc_common": capcut_dir / "attachment_pc_common.json",
        "draft_agency_config": capcut_dir / "draft_agency_config.json",
        "draft_virtual_store": capcut_dir / "draft_virtual_store.json",
        "key_value": capcut_dir / "key_value.json",
        "draft_biz_config": capcut_dir / "draft_biz_config.json",
        "subtitles_dir": subs_dir,
        "subtitles_timeline_srt": subs_dir / "subtitles_timeline.srt",
        "subtitles_original_srt": subs_dir / "subtitles_original.srt",
        "subtitles_csv": subs_dir / "subtitles.csv",
        "clips_timeline_csv": root / "clips_timeline.csv",
        "project_json": root / "project.json",
        "edit_decisions_json": root / "edit_decisions.json",
        "timeline_xml": root / "timeline.xml",
        "timeline_edl": root / "timeline.edl",
    }

    def write_json(path: Path, data: Any) -> None:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    write_json(paths["draft_content"], draft)
    write_json(paths["draft_meta_info"], meta)
    _write_capcut_aux_files(paths, draft, media, ordered)
    paths["readme_unverified"].write_text(_README, encoding="utf-8")

    # Subtitles: timeline timing (retimed) and original source timing.
    paths["subtitles_timeline_srt"].write_text(cues_to_srt_text(cues_timeline), encoding="utf-8")
    paths["subtitles_original_srt"].write_text(cues_to_srt_text(cues), encoding="utf-8")
    sub_rows = []
    for n, cue in enumerate(cues_timeline, 1):
        m = media_map.get(str(cue.get("media_id", "")))
        sub_rows.append({
            "index": n,
            "media_id": cue.get("media_id", ""),
            "filename": _filename(m) if m is not None else "",
            "timeline_start": f"{_f(cue.get('start')):.3f}",
            "timeline_end": f"{_f(cue.get('end')):.3f}",
            "original_start": f"{_f(cue.get('original_start', cue.get('start'))):.3f}",
            "original_end": f"{_f(cue.get('original_end', cue.get('end'))):.3f}",
            "text": cue.get("text", ""),
        })
    paths["subtitles_csv"].write_text(_csv_text(sub_rows, [
        "index", "media_id", "filename", "timeline_start", "timeline_end",
        "original_start", "original_end", "text"]), encoding="utf-8")

    clip_rows = []
    target = 0.0
    for n, clip in enumerate(ordered, 1):
        m = media_map.get(str(_get(clip, "media_id", "")))
        dur = _clip_duration(clip)
        clip_rows.append({
            "order": _i(_get(clip, "order", n - 1)),
            "clip_id": _get(clip, "id", ""),
            "media_id": _get(clip, "media_id", ""),
            "filename": _filename(m) if m is not None else "",
            "path": _abs_path(_get(m, "path", "")) if m is not None else "",
            "capture_date": _get(m, "capture_date", "") or "" if m is not None else "",
            "source_in": f"{_f(_get(clip, 'source_in')):.3f}",
            "source_out": f"{_f(_get(clip, 'source_out')):.3f}",
            "duration": f"{dur:.3f}",
            "timeline_start": f"{target:.3f}",
            "timeline_end": f"{target + dur:.3f}",
            "width": _i(_get(m, "width")) if m is not None else "",
            "height": _i(_get(m, "height")) if m is not None else "",
            "fps": _f(_get(m, "fps")) if m is not None else "",
        })
        target += dur
    paths["clips_timeline_csv"].write_text(_csv_text(clip_rows, [
        "order", "clip_id", "media_id", "filename", "path", "capture_date",
        "source_in", "source_out", "duration", "timeline_start",
        "timeline_end", "width", "height", "fps"]), encoding="utf-8")

    total_duration = target
    write_json(paths["project_json"], {
        "project_name": str(project_name or "Muse Cut"),
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "capcut_draft_verified": False,
        "capcut_draft_note": "Best-effort unverified draft; see CapCut_Project/README_UNVERIFIED.txt",
        "timeline_duration": total_duration,
        "media": [_to_dict(m) for m in media],
        "clips": [_to_dict(c) for c in ordered],
        "cues": [_to_dict(c) for c in cues],
        "cues_timeline": cues_timeline,
        "segments": [_to_dict(s) for s in segments],
        "settings": _to_dict(settings),
    })

    summary: dict[str, int] = {}
    for seg in segments:
        decision = str(_get(seg, "decision", "REVIEW") or "REVIEW")
        summary[decision] = summary.get(decision, 0) + 1
    write_json(paths["edit_decisions_json"], {
        "project_name": str(project_name or "Muse Cut"),
        "summary": summary,
        "segments": [_to_dict(s) for s in segments],
    })

    paths["timeline_xml"].write_text(
        build_timeline_xml(media, ordered, project_name), encoding="utf-8")
    paths["timeline_edl"].write_text(
        build_timeline_edl(media, ordered, project_name), encoding="utf-8")

    return {key: str(value) for key, value in paths.items()}


# --------------------------------------------------------------------------
# Minimal test project generator (also used by tools/)
# --------------------------------------------------------------------------

def _probe_basic(path: str) -> dict | None:
    """ffprobe duration/size/fps if the file exists and ffprobe is present."""
    import shutil
    import subprocess

    if not os.path.isfile(path) or not shutil.which("ffprobe"):
        return None
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json",
             "-show_format", "-show_streams", path],
            capture_output=True, text=True, timeout=30, check=True).stdout
        data = json.loads(out)
        stream = next((s for s in data.get("streams", [])
                       if s.get("codec_type") == "video"), {})
        fps = 30.0
        rate = stream.get("avg_frame_rate") or stream.get("r_frame_rate") or ""
        if "/" in str(rate):
            num, den = str(rate).split("/", 1)
            if float(den):
                fps = float(num) / float(den)
        return {
            "duration": float(data.get("format", {}).get("duration") or 0),
            "width": int(stream.get("width") or 1920),
            "height": int(stream.get("height") or 1080),
            "fps": fps,
        }
    except Exception:
        return None


def make_minimal_test_project(out_dir, video_paths=None,
                              project_name: str = "CapCut_Test_Project") -> dict:
    """Generate a minimal 2-clip test export for manual CapCut checks.

    The two clips deliberately differ in source in/out, length and
    capture date so a human can verify trimming, ordering and dates.
    Missing files become placeholder entries (still referenced by the
    given absolute path); existing files are probed with ffprobe when
    available and never modified.
    """
    paths_in = list(video_paths or [])
    while len(paths_in) < 2:
        paths_in.append(f"C:\\MuseCutTest\\placeholder_{len(paths_in) + 1}.mp4")
    specs = [
        # duration fallback, capture_date, source_in, source_out, cue text
        (12.5, "2026-01-02T09:30:00+08:00", 2.0, 7.5, "第一段字幕 測試"),
        (9.0, "2026-01-03T15:45:00+08:00", 1.0, 4.0, "第二段字幕 測試"),
    ]
    media, clips, cues, segments = [], [], [], []
    for idx, (path, (dur_fb, cap_date, s_in, s_out, cue_text)) in enumerate(
            zip(paths_in[:2], specs)):
        abs_path = _abs_path(path)
        probed = _probe_basic(abs_path) or {}
        duration = probed.get("duration") or dur_fb
        # Keep the trim inside the real duration when probed.
        s_out = min(s_out, duration) if duration > s_in else duration
        media_id = f"test-media-{idx + 1}"
        media.append({
            "id": media_id, "path": abs_path,
            "filename": re.split(r"[\\/]", abs_path)[-1],
            "duration": duration,
            "width": probed.get("width", 1920), "height": probed.get("height", 1080),
            "fps": probed.get("fps", 30.0),
            "capture_date": cap_date, "capture_source": "manual",
            "subtitle_enabled": True, "subtitle_lang": "auto",
            "sort_order": idx, "missing": not os.path.isfile(abs_path),
        })
        clips.append({"id": f"test-clip-{idx + 1}", "media_id": media_id,
                      "source_in": s_in, "source_out": s_out, "order": idx})
        cues.append({"id": f"test-cue-{idx + 1}", "media_id": media_id,
                     "start": s_in + 0.5, "end": s_in + 2.5, "text": cue_text})
        segments.append({"id": f"test-seg-{idx + 1}", "media_id": media_id,
                         "start": s_in, "end": s_out, "kind": "manual",
                         "decision": "KEEP", "reason": "測試專案", "manual": True})
    settings = {"silence_db": -35.0, "silence_min": 1.5, "silence_buffer": 0.2,
                "scene_threshold": 27.0, "whisper_model": "small", "export_dir": str(out_dir)}
    return export_project(out_dir, project_name, media, clips, cues, segments, settings)

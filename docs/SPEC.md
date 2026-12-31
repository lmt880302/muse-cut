# Muse Cut module contract (internal)
Package: muse_cut/  Entry: python -m muse_cut  (app.py main())
UI zh-TW, simple titles, minimal punctuation, dark professional theme.

## core/models.py (dataclasses, to_dict/from_dict)
MediaItem: id:str, path:str, filename:str, duration:float, width:int, height:int,
 fps:float, capture_date:str|None (ISO), capture_source:str (metadata|quicktime|file|manual|unknown),
 subtitle_enabled:bool=False, subtitle_lang:str="auto", sort_order:int=0, missing:bool=False
Segment: id:str, media_id:str, start:float, end:float, kind:str (scene|silence|manual),
 decision:str (KEEP|REMOVE|REVIEW), reason:str, manual:bool=False
SubtitleCue: id:str, media_id:str, start:float, end:float, text:str
TimelineClip: id:str, media_id:str, source_in:float, source_out:float, order:int
ProjectSettings: silence_db:float=-35, silence_min:float=1.5, silence_buffer:float=0.2,
 scene_threshold:float=27, whisper_model:str="small", export_dir:str=""

## core/db.py
class ProjectDB(path): create/open sqlite; save_media(list), load_media()->list,
 save_segments, load_segments, save_cues, load_cues, save_timeline, load_timeline,
 save_settings, load_settings, log_error(msg), errors()->list
Tables: media, segments, cues, timeline, settings(kv), error_log. JSON columns ok for simplicity but typed columns preferred for media.

## core/media.py
probe(path)->MediaItem (ffprobe json; capture date priority: creation_time tags variants > QuickTime > file ctime; exiftool if shutil.which)
make_thumbnail(path, out_path, at=1.0, width=320)->str|None (ffmpeg, cache by caller)
scan_folder(folder, recursive=True)->list[str] (mp4 mov m4v mkv avi)
parse_capture_date(tags:dict, file_ctime:float|None)->(iso|None, source)

## core/analysis.py
detect_silence(path, db=-35, min_dur=1.5, buffer=0.2)->list[(start,end)] via ffmpeg silencedetect stderr parse; parse_silencedetect(text)->list pure
detect_scenes(path, threshold=27)->list[(start,end)] PySceneDetect if importable else ffmpeg select scene fallback; note method
classify_segments(duration, scenes, silences, min_keep=1.0)->list[Segment-like dicts] rules: silence-covered -> REMOVE, very short -> REVIEW, else KEEP; reasons zh-TW
apply_decisions(segments, manual_overrides) manual never overwritten

## core/subtitles.py
transcribe(path, lang="auto", model="small")->list[SubtitleCue] lazy faster_whisper, raise RuntimeError zh-TW if missing
cues_to_srt(cues)->str; cues_to_csv(cues, media_map)->str; parse_srt(text, media_id)->list
retime_cues_to_timeline(cues, clips)->list[SubtitleCue] map source time to timeline, drop cues in removed ranges, clip boundaries
merge_cues(cues, ids), split_cue(cue, at)

## core/timeline.py
class Timeline: clips list; add/remove/move/trim(clip_id,in,out); total_duration();
 timeline_offset(clip_id)->float; source_to_timeline(media_id, t)->float|None;
 undo()/redo() snapshot stacks; to_dict/from_dict
format_timecode(seconds, fps=30)->"HH:MM:SS:FF"; format_clock(seconds)->"MM:SS.s"

## core/export.py (CapCut child owns)
export_project(out_dir, project_name, media, clips, cues, segments, settings)->dict of paths
Writes: CapCut_Project/ (draft), Subtitles/*.srt+csv, clips_timeline.csv, project.json,
 edit_decisions.json, timeline.xml (xmeml), timeline.edl
build_capcut_draft(media, clips, cues_timeline)->dict draft_content structure
make_minimal_test_project(out_dir) generator script/docs

## gui/ (GUI child owns)
gui/main_window.py MainWindow(db_path=None): left media list (import files/folder, drag-drop,
 search, sort, select all/invert, thumbnails, subtitle toggle per item), center QMediaPlayer
 preview + transport, right AI analysis panel (scene/silence params, run analysis background,
 segment list KEEP/REMOVE/REVIEW accept/reject/edit in-out, subtitle settings + cue editor),
 bottom timeline widget (clips drag reorder, trim handles, zoom, playhead, source vs timeline TC),
 menus: project new/open/save, export; undo/redo; progress + cancel; error log view.
gui/timeline_widget.py, gui/workers.py (QRunnable workers with signals), gui/theme.py dark stylesheet
Graceful: if core function missing/fails show zh-TW message, never crash; originals never modified.

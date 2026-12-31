"""Generate a minimal CapCut test export for manual verification.

Usage (Windows, with two real short videos):
    python tools\\make_capcut_test_project.py C:\\Videos\\a.mp4 C:\\Videos\\b.mp4
    python tools\\make_capcut_test_project.py a.mp4 b.mp4 --out D:\\Export --name CapCut_Test

The two clips deliberately differ in source in/out (2.0-7.5s vs
1.0-4.0s), length and capture date, each with one subtitle cue, so a
human can verify trimming, order and subtitle timing in CapCut.
Existing files are probed with ffprobe when available; missing files
become placeholder entries still referenced by the given path.
Originals are never copied or modified.

The generated CapCut draft is UNVERIFIED - see docs/CAPCUT_FORMAT.md.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from muse_cut.core.export import make_minimal_test_project  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("videos", nargs=2, metavar="VIDEO",
                        help="two video paths (real files preferred)")
    parser.add_argument("--out", default=".",
                        help="output directory (default: current directory)")
    parser.add_argument("--name", default="CapCut_Test_Project",
                        help="project / folder name")
    args = parser.parse_args(argv)

    for video in args.videos:
        if not os.path.isfile(video):
            print(f"警告 找不到檔案 將以 placeholder 寫入路徑 {video}")
    paths = make_minimal_test_project(args.out, args.videos, args.name)
    print("已產生測試專案 未經驗證")
    for key in ("project_dir", "draft_content", "draft_meta_info",
                "readme_unverified", "subtitles_timeline_srt",
                "timeline_xml", "timeline_edl"):
        print(f"  {key}: {paths[key]}")
    print("驗證步驟見 docs/CAPCUT_FORMAT.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

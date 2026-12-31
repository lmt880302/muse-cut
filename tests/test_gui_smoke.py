"""GUI 煙霧測試 無 PySide6 時自動略過 有則以 offscreen 建構主視窗"""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6", reason="未安裝 PySide6 略過 GUI 測試")


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication

    from muse_cut.gui.theme import apply_theme

    application = QApplication.instance() or QApplication([])
    apply_theme(application)
    return application


def test_main_window_constructs(app, tmp_path):
    from muse_cut.gui.main_window import MainWindow

    window = MainWindow(db_path=str(tmp_path / "project.db"))
    try:
        assert window.windowTitle() == "Muse Cut"
        assert window.media_tree is not None
        assert window.segment_table is not None
        assert window.cue_table is not None
        assert window.timeline is not None
        assert window.timeline.total_duration() == 0
        # 預設參數符合規格
        assert window.silence_db_spin.value() == -35
        assert window.silence_min_spin.value() == 1.5
        assert window.silence_buffer_spin.value() == 0.2
    finally:
        window.close()


def test_timeline_undo_redo_and_trim(app, tmp_path):
    from types import SimpleNamespace

    from muse_cut.gui.timeline_widget import TimelineWidget

    widget = TimelineWidget()
    clip_a = SimpleNamespace(id="a", media_id="m1", source_in=0.0, source_out=10.0, order=0)
    clip_b = SimpleNamespace(id="b", media_id="m2", source_in=2.0, source_out=7.0, order=1)
    widget.set_clips([clip_a, clip_b])
    assert widget.total_duration() == 15.0
    widget.select_clip("b")
    assert widget.delete_selected()
    assert widget.total_duration() == 10.0
    widget.undo()
    assert widget.total_duration() == 15.0
    widget.redo()
    assert widget.total_duration() == 10.0
    widget.set_zoom(48)
    assert widget.zoom() == 48
    widget.set_playhead(5)
    assert widget.playhead() == 5


def test_project_persistence_roundtrip(app, tmp_path):
    from muse_cut.gui.main_window import MainWindow, MediaItem

    db_path = str(tmp_path / "roundtrip.db")
    window = MainWindow(db_path=db_path)
    try:
        window.media.append(MediaItem(
            id="m1", path=str(tmp_path / "不存在.mp4"), filename="不存在.mp4",
            duration=12.0, width=1920, height=1080, fps=30.0,
            capture_date="2026-12-31T10:00:00", capture_source="metadata",
            subtitle_enabled=False, missing=True))
        assert window.media[0].subtitle_enabled is False
        assert window.save_project()
    finally:
        window.close()

    reopened = MainWindow(db_path=db_path)
    try:
        assert len(reopened.media) == 1
        assert reopened.media[0].filename == "不存在.mp4"
        assert reopened.media[0].missing is True
    finally:
        reopened.close()

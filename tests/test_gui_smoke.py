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


def _fake_media(window, tmp_path):
    from muse_cut.gui.main_window import MediaItem

    window.media = [
        MediaItem(id="long", path=str(tmp_path / "long.mp4"),
                  filename="long.mp4", duration=60.0, width=1920,
                  height=1080, fps=30.0,
                  capture_date="2026-01-01T10:00:00",
                  capture_source="metadata", missing=False),
        MediaItem(id="short", path=str(tmp_path / "short.mp4"),
                  filename="short.mp4", duration=2.0, width=1920,
                  height=1080, fps=30.0,
                  capture_date="2026-01-02T10:00:00",
                  capture_source="metadata", missing=False),
    ]
    window.current_media_id = "long"
    window._refresh_all()


def test_two_modes_quick_cut_and_persistence(app, tmp_path):
    from muse_cut.gui.main_window import MainWindow

    db_path = str(tmp_path / "modes.db")
    window = MainWindow(db_path=db_path)
    try:
        assert window.edit_mode == "ai"
        assert window.btn_mode_ai.isChecked()
        _fake_media(window, tmp_path)

        window.set_edit_mode("quick")
        assert window.btn_mode_quick.isChecked()
        assert window.mode_stack.currentIndex() == 1
        assert window.right_tabs.tabText(0) == "快速初剪"

        window.generate_quick_cut()
        clips = window.timeline.clips()
        # 60s -> 4 picks of 3.25s, 2s -> whole; chronological order.
        assert len(clips) == 5
        assert [c.media_id for c in clips] == ["long"] * 4 + ["short"]
        assert all(3.0 <= c.duration <= 3.5 for c in clips[:4])
        assert clips[4].duration == 2.0
        assert window.quick_list.count() == 5
        assert len(window.selections) == 5

        # Regenerate replaces instead of appending.
        window.generate_quick_cut()
        assert len(window.timeline.clips()) == 5

        # Delete + reorder in the list, then apply to timeline.
        window.quick_list.setCurrentRow(0)
        window.delete_selected_range()
        assert len(window.selections) == 4
        window.quick_list.setCurrentRow(0)
        window.move_selected_range(1)
        window.apply_selections_to_timeline()
        assert len(window.timeline.clips()) == 4

        # Manual drag-add through the selection widget signal path.
        window._on_selection_range_added(55.0, 58.0)
        assert len(window.selections) == 5
        assert window.save_project()
    finally:
        window.close()

    reopened = MainWindow(db_path=db_path)
    try:
        assert reopened.edit_mode == "quick"          # mode persisted
        assert len(reopened.selections) == 5          # selections persisted
        assert reopened.quick_list.count() == 5
        reopened.set_edit_mode("ai")
        assert reopened.mode_stack.currentIndex() == 0
    finally:
        reopened.close()


def test_ai_mode_summary_review_list_and_override(app, tmp_path):
    from muse_cut.gui.main_window import MainWindow, Segment

    window = MainWindow(db_path=str(tmp_path / "ai.db"))
    try:
        _fake_media(window, tmp_path)
        window.segments = [
            Segment(id="s1", media_id="long", start=0, end=10,
                    kind="scene", decision="KEEP", reason="內容完整",
                    confidence=0.9),
            Segment(id="s2", media_id="long", start=10, end=12,
                    kind="silence", decision="REMOVE", reason="靜音",
                    confidence=0.95),
            Segment(id="s3", media_id="long", start=12, end=13,
                    kind="scene", decision="REVIEW", reason="場景偏短",
                    confidence=0.45),
        ]
        window._refresh_segments()
        window._refresh_ai_summary()
        assert "保留 1" in window.ai_summary_label.text()
        assert "待確認 1" in window.ai_summary_label.text()
        assert window.review_list.count() == 1
        assert window.segment_table.columnCount() == 6
        assert window.segment_table.item(0, 4).text() == "90%"

        # Manual override of the REVIEW segment clears the review list.
        window.segment_table.selectRow(2)
        window._set_segment_decision("KEEP")
        assert window.segments[2].manual is True
        assert window.review_list.count() == 0
    finally:
        window.close()


def test_selection_widget_drag_and_io_keys(app):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QKeyEvent, QMouseEvent

    from muse_cut.core.selection import SelectionSet
    from muse_cut.gui.selection_widget import SelectionWidget

    widget = SelectionWidget()
    widget.resize(600, 100)
    widget.set_media("m1", 60.0)
    sel = SelectionSet()
    sel.add("m1", 10, 13)
    widget.set_ranges(sel.ranges_for("m1"))

    added = []
    widget.range_added.connect(lambda a, b: added.append((a, b)))

    def mouse(kind, x, y=50):
        return QMouseEvent(kind, QPoint(x, y), Qt.MouseButton.LeftButton,
                           Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier)

    # Drag on empty area (30s -> 40s at 10px/s) creates a range.
    widget.mousePressEvent(mouse(QMouseEvent.Type.MouseButtonPress, 300))
    widget.mouseMoveEvent(mouse(QMouseEvent.Type.MouseMove, 400))
    widget.mouseReleaseEvent(mouse(QMouseEvent.Type.MouseButtonRelease, 400))
    assert added and abs(added[0][0] - 30) < 0.5 and abs(added[0][1] - 40) < 0.5

    # Click existing range selects it.
    widget.mousePressEvent(mouse(QMouseEvent.Type.MouseButtonPress, 110))
    assert widget.selected_id() == sel.ranges[0].id

    # I/O keys at playhead create a range.
    widget.set_playhead(20)
    widget.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_I,
                                   Qt.KeyboardModifier.NoModifier))
    widget.set_playhead(23.5)
    widget.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_O,
                                   Qt.KeyboardModifier.NoModifier))
    assert added[-1] == (20.0, 23.5)
    widget.close()

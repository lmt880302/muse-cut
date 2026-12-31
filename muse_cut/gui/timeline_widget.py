"""時間軸元件

片段區塊 拖曳排序 拖邊緣修剪 播放頭 縮放 吸附剪輯點 復原重做
片段物件只需具備 id media_id source_in source_out order 屬性
"""
from __future__ import annotations

import copy

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QMenu, QWidget

from .theme import COLORS

RULER_H = 24
TRACK_Y = 32
TRACK_H = 72
EDGE_PX = 8
SNAP_PX = 9
MIN_CLIP = 0.1


def format_clock(seconds: float) -> str:
    seconds = max(0.0, float(seconds or 0))
    m = int(seconds // 60)
    s = seconds - m * 60
    return f"{m:02d}:{s:04.1f}"


def format_timecode(seconds: float, fps: float = 30) -> str:
    seconds = max(0.0, float(seconds or 0))
    fps = fps if fps and fps > 0 else 30
    total_frames = int(round(seconds * fps))
    f = total_frames % int(round(fps))
    total_s = total_frames // int(round(fps))
    return f"{total_s // 3600:02d}:{(total_s // 60) % 60:02d}:{total_s % 60:02d}:{f:02d}"


class TimelineWidget(QWidget):
    clips_changed = Signal()
    clip_selected = Signal(object)  # clip id 或 None
    playhead_moved = Signal(float)  # 時間軸秒數
    clip_activated = Signal(object)  # 雙擊片段

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(TRACK_Y + TRACK_H + 18)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self._clips: list = []
        self._media_map: dict = {}
        self._px_per_sec = 24.0
        self._playhead = 0.0
        self._selected_id = None
        self._undo_stack: list = []
        self._redo_stack: list = []
        self._drag = None  # dict mode clip start_x orig snapshot moved
        self._scroll_x = 0.0

    # ---------- 資料 ----------
    def set_media_map(self, media_map: dict) -> None:
        self._media_map = dict(media_map or {})
        self.update()

    def set_clips(self, clips, keep_history=False) -> None:
        self._clips = sorted(list(clips or []), key=lambda c: getattr(c, "order", 0))
        self._renumber()
        if not keep_history:
            self._undo_stack.clear()
            self._redo_stack.clear()
        if self._selected_id not in {c.id for c in self._clips}:
            self._selected_id = self._clips[0].id if self._clips else None
        self._playhead = min(self._playhead, self.total_duration())
        self.update()

    def clips(self) -> list:
        self._renumber()
        return list(self._clips)

    def selected_clip(self):
        for c in self._clips:
            if c.id == self._selected_id:
                return c
        return None

    def select_clip(self, clip_id) -> None:
        self._selected_id = clip_id
        self.clip_selected.emit(clip_id)
        self.update()

    def total_duration(self) -> float:
        return sum(max(0.0, c.source_out - c.source_in) for c in self._clips)

    def clip_offset(self, clip_id) -> float:
        offset = 0.0
        for c in self._clips:
            if c.id == clip_id:
                return offset
            offset += max(0.0, c.source_out - c.source_in)
        return offset

    def _renumber(self) -> None:
        for i, c in enumerate(self._clips):
            try:
                c.order = i
            except Exception:
                pass

    def _snapshot(self):
        return copy.deepcopy(self._clips)

    def _push_undo(self, snapshot=None) -> None:
        self._undo_stack.append(snapshot if snapshot is not None else self._snapshot())
        if len(self._undo_stack) > 100:
            self._undo_stack.pop(0)
        self._redo_stack.clear()

    def can_undo(self) -> bool:
        return bool(self._undo_stack)

    def can_redo(self) -> bool:
        return bool(self._redo_stack)

    def undo(self) -> None:
        if not self._undo_stack:
            return
        self._redo_stack.append(self._snapshot())
        self._clips = self._undo_stack.pop()
        self._after_history()

    def redo(self) -> None:
        if not self._redo_stack:
            return
        self._undo_stack.append(self._snapshot())
        self._clips = self._redo_stack.pop()
        self._after_history()

    def _after_history(self) -> None:
        self._renumber()
        if self._selected_id not in {c.id for c in self._clips}:
            self._selected_id = self._clips[0].id if self._clips else None
        self._playhead = min(self._playhead, self.total_duration())
        self.clips_changed.emit()
        self.clip_selected.emit(self._selected_id)
        self.update()

    def add_clip(self, clip) -> None:
        self._push_undo()
        self._clips.append(clip)
        self._renumber()
        self._selected_id = clip.id
        self.clips_changed.emit()
        self.clip_selected.emit(clip.id)
        self.update()

    def delete_selected(self) -> bool:
        clip = self.selected_clip()
        if clip is None:
            return False
        self._push_undo()
        self._clips = [c for c in self._clips if c.id != clip.id]
        self._renumber()
        self._selected_id = self._clips[0].id if self._clips else None
        self._playhead = min(self._playhead, self.total_duration())
        self.clips_changed.emit()
        self.clip_selected.emit(self._selected_id)
        self.update()
        return True

    # ---------- 縮放與播放頭 ----------
    def set_zoom(self, px_per_sec: float) -> None:
        self._px_per_sec = max(2.0, min(240.0, float(px_per_sec)))
        self.update()

    def zoom(self) -> float:
        return self._px_per_sec

    def set_playhead(self, seconds: float, emit=False) -> None:
        self._playhead = max(0.0, min(float(seconds or 0), max(self.total_duration(), 0.0)))
        if emit:
            self.playhead_moved.emit(self._playhead)
        self.update()

    def playhead(self) -> float:
        return self._playhead

    def _x(self, seconds: float) -> float:
        return seconds * self._px_per_sec - self._scroll_x

    def _seconds_at(self, x: float) -> float:
        return max(0.0, (x + self._scroll_x) / self._px_per_sec)

    def _cut_points(self) -> list:
        points, offset = [0.0], 0.0
        for c in self._clips:
            offset += max(0.0, c.source_out - c.source_in)
            points.append(offset)
        return points

    def _snap(self, seconds: float) -> float:
        threshold = SNAP_PX / self._px_per_sec
        best = min(self._cut_points(), key=lambda p: abs(p - seconds), default=seconds)
        return best if abs(best - seconds) <= threshold else seconds

    def _layout(self):
        """回傳 [(clip, x, width, offset)]"""
        result, offset = [], 0.0
        for c in self._clips:
            dur = max(0.0, c.source_out - c.source_in)
            result.append((c, self._x(offset), max(6.0, dur * self._px_per_sec), offset))
            offset += dur
        return result

    def _media_duration(self, clip) -> float:
        media = self._media_map.get(clip.media_id)
        dur = getattr(media, "duration", 0) if media is not None else 0
        return float(dur or 0)

    def _filename(self, clip) -> str:
        media = self._media_map.get(clip.media_id)
        return getattr(media, "filename", None) or str(clip.media_id)[:8]

    # ---------- 繪製 ----------
    def paintEvent(self, event):  # noqa: N802 Qt 命名
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        painter.fillRect(0, 0, w, h, QColor("#1a1c20"))

        # 尺規
        painter.fillRect(0, 0, w, RULER_H, QColor(COLORS["panel"]))
        painter.setPen(QPen(QColor(COLORS["border_soft"])))
        painter.drawLine(0, RULER_H, w, RULER_H)
        step = self._tick_step()
        painter.setFont(QFont("Consolas", 8))
        t = 0.0
        total = max(self.total_duration(), self._seconds_at(w))
        while t <= total + step:
            x = self._x(t)
            if -60 <= x <= w + 10:
                painter.setPen(QPen(QColor(COLORS["faint"])))
                painter.drawLine(int(x), RULER_H - 7, int(x), RULER_H)
                painter.setPen(QPen(QColor(COLORS["muted"])))
                painter.drawText(int(x) + 3, RULER_H - 8, format_clock(t))
            t += step

        # 軌道底
        painter.fillRect(0, TRACK_Y, w, TRACK_H, QColor("#1e2025"))

        if not self._clips:
            painter.setPen(QPen(QColor(COLORS["faint"])))
            painter.setFont(QFont("Microsoft JhengHei UI", 11))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                             "尚無片段 從左側加入影片或依 AI 分析建立")
            painter.end()
            return

        for index, (clip, x, width, offset) in enumerate(self._layout()):
            if x + width < 0 or x > w:
                continue
            selected = clip.id == self._selected_id
            base = QColor(COLORS["clip"] if index % 2 == 0 else COLORS["clip_alt"])
            if self._drag and self._drag.get("clip_id") == clip.id and self._drag["mode"] == "move":
                x += self._drag.get("dx", 0)
                base = base.lighter(125)
            painter.setBrush(base)
            painter.setPen(QPen(QColor(COLORS["accent"]) if selected else QColor("#16181c"),
                                2 if selected else 1))
            painter.drawRoundedRect(int(x) + 1, TRACK_Y + 2, int(width) - 2, TRACK_H - 4, 3, 3)
            # 修剪把手
            painter.setBrush(QColor(255, 255, 255, 46))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRect(int(x) + 1, TRACK_Y + 2, 5, TRACK_H - 4)
            painter.drawRect(int(x + width) - 6, TRACK_Y + 2, 5, TRACK_H - 4)
            # 文字
            painter.save()
            painter.setClipRect(int(x) + 7, TRACK_Y, max(0, int(width) - 14), TRACK_H)
            painter.setPen(QPen(QColor("#ffffff")))
            painter.setFont(QFont("Microsoft JhengHei UI", 10, QFont.Weight.Bold))
            name = painter.fontMetrics().elidedText(
                self._filename(clip), Qt.TextElideMode.ElideMiddle, max(10, int(width) - 16))
            painter.drawText(int(x) + 9, TRACK_Y + 20, name)
            painter.setFont(QFont("Consolas", 8))
            painter.setPen(QPen(QColor(255, 255, 255, 190)))
            painter.drawText(int(x) + 9, TRACK_Y + 38,
                             f"{format_clock(clip.source_in)} - {format_clock(clip.source_out)}")
            painter.drawText(int(x) + 9, TRACK_Y + 54,
                             f"長度 {format_clock(clip.source_out - clip.source_in)}")
            painter.restore()

        # 播放頭
        px = int(self._x(self._playhead))
        painter.setPen(QPen(QColor(COLORS["playhead"]), 2))
        painter.drawLine(px, 0, px, h)
        painter.setBrush(QColor(COLORS["playhead"]))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPolygon([
            self._pt(px - 6, 0), self._pt(px + 6, 0), self._pt(px, 10),
        ])
        painter.end()

    @staticmethod
    def _pt(x, y):
        from PySide6.QtCore import QPoint
        return QPoint(int(x), int(y))

    def _tick_step(self) -> float:
        for step in (0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600):
            if step * self._px_per_sec >= 70:
                return step
        return 900.0

    # ---------- 滑鼠 ----------
    def _hit(self, pos):
        """回傳 (mode, clip) mode 為 ruler trim_l trim_r move None"""
        x, y = pos.x(), pos.y()
        if y < RULER_H:
            return "ruler", None
        if TRACK_Y <= y <= TRACK_Y + TRACK_H:
            for clip, cx, width, _ in self._layout():
                if cx - 2 <= x <= cx + width + 2:
                    if x - cx <= EDGE_PX:
                        return "trim_l", clip
                    if cx + width - x <= EDGE_PX:
                        return "trim_r", clip
                    return "move", clip
        return None, None

    def mousePressEvent(self, event):  # noqa: N802
        self.setFocus()
        if event.button() != Qt.MouseButton.LeftButton:
            return
        mode, clip = self._hit(event.position())
        if mode == "ruler":
            self._drag = {"mode": "playhead"}
            self.set_playhead(self._snap(self._seconds_at(event.position().x())), emit=True)
        elif clip is not None:
            self.select_clip(clip.id)
            self._drag = {
                "mode": mode, "clip_id": clip.id,
                "start_x": event.position().x(), "dx": 0.0,
                "orig_in": clip.source_in, "orig_out": clip.source_out,
                "orig_index": self._clips.index(clip),
                "snapshot": self._snapshot(), "moved": False,
            }
            cursor = (Qt.CursorShape.SizeHorCursor if mode.startswith("trim")
                      else Qt.CursorShape.ClosedHandCursor)
            self.setCursor(cursor)
        else:
            self.select_clip(None)

    def mouseMoveEvent(self, event):  # noqa: N802
        x = event.position().x()
        if not self._drag:
            mode, _ = self._hit(event.position())
            if mode and mode.startswith("trim"):
                self.setCursor(Qt.CursorShape.SizeHorCursor)
            elif mode == "move":
                self.setCursor(Qt.CursorShape.OpenHandCursor)
            else:
                self.setCursor(Qt.CursorShape.ArrowCursor)
            return
        drag = self._drag
        if drag["mode"] == "playhead":
            self.set_playhead(self._snap(self._seconds_at(x)), emit=True)
            return
        clip = next((c for c in self._clips if c.id == drag["clip_id"]), None)
        if clip is None:
            return
        dx = x - drag["start_x"]
        drag["dx"] = dx
        if abs(dx) > 2:
            drag["moved"] = True
        delta = dx / self._px_per_sec
        if drag["mode"] == "trim_l":
            media_dur = self._media_duration(clip)
            new_in = drag["orig_in"] + delta
            # 吸附 換算到時間軸位置再吸附剪輯點
            offset = self.clip_offset(clip.id)
            snapped = self._snap(offset + (new_in - drag["orig_in"]))
            new_in = drag["orig_in"] + (snapped - offset)
            clip.source_in = max(0.0, min(new_in, clip.source_out - MIN_CLIP))
            if media_dur:
                clip.source_in = min(clip.source_in, media_dur)
        elif drag["mode"] == "trim_r":
            media_dur = self._media_duration(clip)
            new_out = drag["orig_out"] + delta
            offset = self.clip_offset(clip.id)
            snapped = self._snap(offset + (new_out - drag["orig_in"]))
            new_out = drag["orig_in"] + (snapped - offset)
            clip.source_out = max(clip.source_in + MIN_CLIP, new_out)
            if media_dur:
                clip.source_out = min(clip.source_out, media_dur)
        self.update()

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton or not self._drag:
            return
        drag, self._drag = self._drag, None
        self.setCursor(Qt.CursorShape.ArrowCursor)
        if drag["mode"] == "playhead":
            return
        clip = next((c for c in self._clips if c.id == drag["clip_id"]), None)
        if clip is None or not drag.get("moved"):
            self.update()
            return
        if drag["mode"] == "move":
            # 依拖曳後中心位置決定新順序
            layout = {c.id: (cx, w) for c, cx, w, _ in self._layout()}
            cx, width = layout[clip.id]
            center = cx + width / 2 + drag.get("dx", 0)
            others = [c for c in self._clips if c.id != clip.id]
            insert_at = len(others)
            offset = 0.0
            for i, other in enumerate(others):
                dur = max(0.0, other.source_out - other.source_in)
                if center < self._x(offset + dur / 2):
                    insert_at = i
                    break
                offset += dur
            others.insert(insert_at, clip)
            self._clips = others
        self._renumber()
        self._push_undo(drag["snapshot"])
        self.clips_changed.emit()
        self.update()

    def mouseDoubleClickEvent(self, event):  # noqa: N802
        mode, clip = self._hit(event.position())
        if clip is not None:
            self.select_clip(clip.id)
            self.clip_activated.emit(clip.id)

    def wheelEvent(self, event):  # noqa: N802
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
            self.set_zoom(self._px_per_sec * factor)
            event.accept()
        else:
            self._scroll_x = max(0.0, self._scroll_x - event.angleDelta().y() / 2)
            self.update()
            event.accept()

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_selected()
        else:
            super().keyPressEvent(event)

    def contextMenuEvent(self, event):  # noqa: N802
        mode, clip = self._hit(event.pos())
        menu = QMenu(self)
        if clip is not None:
            self.select_clip(clip.id)
            act_preview = menu.addAction("預覽此片段")
            act_delete = menu.addAction("刪除片段")
            chosen = menu.exec(event.globalPos())
            if chosen is act_preview:
                self.clip_activated.emit(clip.id)
            elif chosen is act_delete:
                self.delete_selected()
        else:
            act_undo = menu.addAction("復原")
            act_redo = menu.addAction("重做")
            act_undo.setEnabled(self.can_undo())
            act_redo.setEnabled(self.can_redo())
            chosen = menu.exec(event.globalPos())
            if chosen is act_undo:
                self.undo()
            elif chosen is act_redo:
                self.redo()

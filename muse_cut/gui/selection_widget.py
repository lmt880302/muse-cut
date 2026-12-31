"""單支影片挑選尺規 手動加選片段的輔助元件

顯示目前影片的時間尺規 快取縮圖膠片條與 ffmpeg 波形 已挑選範圍以色塊呈現
拖曳空白處新增範圍 點選範圍選取 Delete 刪除 I O 鍵以播放頭設入出點
波形與膠片條由背景工作產生 失敗時只顯示尺規 不影響挑選
"""
from __future__ import annotations

import subprocess

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from .theme import COLORS
from .timeline_widget import format_clock

RULER_H = 20
STRIP_H = 34
WAVE_H = 30
RANGE_COLORS = ["#4c9aff", "#3d9970", "#c9a227", "#9b6dd6", "#d66d8a",
                "#4db6c9", "#c97b4d"]


def compute_waveform_peaks(path: str, bucket_sec: float = 0.1,
                           sample_rate: int = 8000) -> list[float]:
    """ffmpeg 解出單聲道 PCM 計算每 bucket 的峰值 0..1 失敗回空清單"""
    try:
        proc = subprocess.Popen(
            ["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1",
             "-ar", str(sample_rate), "-f", "s16le", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except Exception:
        return []
    peaks: list[float] = []
    bucket_bytes = max(2, int(sample_rate * bucket_sec) * 2)
    try:
        while True:
            chunk = proc.stdout.read(bucket_bytes)
            if not chunk:
                break
            peak = 0
            for i in range(0, len(chunk) - 1, 2):
                value = int.from_bytes(chunk[i:i + 2], "little", signed=True)
                peak = max(peak, abs(value))
            peaks.append(round(peak / 32768.0, 3))
    except Exception:
        pass
    finally:
        try:
            proc.stdout.close()
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
    return peaks


def make_filmstrip(path: str, out_path: str, duration: float,
                   frames: int = 12, height: int = 54) -> str | None:
    """ffmpeg tile 濾鏡產生一列膠片條圖 失敗回 None"""
    if not duration or duration <= 0:
        return None
    interval = max(0.1, float(duration) / frames)
    try:
        proc = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(path), "-an",
             "-vf", f"fps=1/{interval:.3f},scale=-2:{height},tile={frames}x1",
             "-frames:v", "1", str(out_path)],
            capture_output=True, timeout=120)
        if proc.returncode == 0:
            from pathlib import Path
            if Path(out_path).exists():
                return str(out_path)
    except Exception:
        pass
    return None


class SelectionWidget(QWidget):
    range_added = Signal(float, float)     # start, end 秒
    range_selected = Signal(object)        # range id 或 None
    range_deleted = Signal(object)         # range id
    seek_requested = Signal(float)         # 秒

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(RULER_H + STRIP_H + WAVE_H + 6)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self._media_id = None
        self._duration = 0.0
        self._ranges: list = []            # SelectionRange 清單 目前影片
        self._selected_id = None
        self._playhead = 0.0
        self._peaks: list[float] = []
        self._bucket_sec = 0.1
        self._strip: QPixmap | None = None
        self._drag_start = None            # 秒
        self._drag_now = None
        self._pending_in = None
        self._pending_out = None

    # ---------- 資料 ----------
    def set_media(self, media_id, duration: float) -> None:
        if media_id != self._media_id:
            self._peaks = []
            self._strip = None
            self._pending_in = self._pending_out = None
            self._selected_id = None
        self._media_id = media_id
        self._duration = max(0.0, float(duration or 0))
        self._playhead = min(self._playhead, self._duration)
        self.update()

    def media_id(self):
        return self._media_id

    def set_ranges(self, ranges) -> None:
        self._ranges = list(ranges or [])
        if self._selected_id not in {r.id for r in self._ranges}:
            self._selected_id = None
        self.update()

    def ranges(self) -> list:
        return list(self._ranges)

    def select_range(self, range_id) -> None:
        self._selected_id = range_id
        self.range_selected.emit(range_id)
        self.update()

    def selected_id(self):
        return self._selected_id

    def set_playhead(self, seconds: float) -> None:
        self._playhead = max(0.0, min(float(seconds or 0),
                                       self._duration or float(seconds or 0)))
        self.update()

    def playhead(self) -> float:
        return self._playhead

    def set_waveform(self, peaks, bucket_sec: float = 0.1) -> None:
        self._peaks = list(peaks or [])
        self._bucket_sec = float(bucket_sec or 0.1)
        self.update()

    def set_filmstrip(self, path) -> None:
        pixmap = QPixmap(str(path)) if path else QPixmap()
        self._strip = pixmap if not pixmap.isNull() else None
        self.update()

    # ---------- 座標 ----------
    def _x(self, seconds: float) -> float:
        if self._duration <= 0:
            return 0.0
        return seconds / self._duration * self.width()

    def _seconds_at(self, x: float) -> float:
        if self.width() <= 0 or self._duration <= 0:
            return 0.0
        return max(0.0, min(self._duration, x / self.width() * self._duration))

    def _range_at(self, x: float):
        seconds = self._seconds_at(x)
        for rng in self._ranges:
            if rng.start <= seconds <= rng.end:
                return rng
        return None

    # ---------- 繪製 ----------
    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        painter.fillRect(0, 0, w, h, QColor("#1a1c20"))
        if self._duration <= 0:
            painter.setPen(QPen(QColor(COLORS["faint"])))
            painter.setFont(QFont("Microsoft JhengHei UI", 10))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                             "選擇影片後在此拖曳挑選片段")
            painter.end()
            return
        # 尺規
        painter.fillRect(0, 0, w, RULER_H, QColor(COLORS["panel"]))
        painter.setFont(QFont("Consolas", 8))
        step = next((s for s in (1, 2, 5, 10, 15, 30, 60, 120, 300)
                     if self._x(s) >= 64), 600)
        t = 0.0
        while t <= self._duration:
            x = int(self._x(t))
            painter.setPen(QPen(QColor(COLORS["faint"])))
            painter.drawLine(x, RULER_H - 6, x, RULER_H)
            painter.setPen(QPen(QColor(COLORS["muted"])))
            painter.drawText(x + 3, RULER_H - 7, format_clock(t))
            t += step
        # 膠片條
        strip_y = RULER_H
        painter.fillRect(0, strip_y, w, STRIP_H, QColor("#141518"))
        if self._strip is not None:
            painter.drawPixmap(0, strip_y, w, STRIP_H, self._strip)
        # 波形
        wave_y = strip_y + STRIP_H
        painter.fillRect(0, wave_y, w, WAVE_H, QColor("#1e2025"))
        if self._peaks:
            painter.setPen(QPen(QColor(COLORS["accent_dark"])))
            mid = wave_y + WAVE_H / 2
            for i, peak in enumerate(self._peaks):
                x = self._x(i * self._bucket_sec)
                half = max(1.0, peak * (WAVE_H / 2 - 2))
                painter.drawLine(int(x), int(mid - half), int(x), int(mid + half))
        # 已挑選範圍
        for index, rng in enumerate(self._ranges):
            x1, x2 = self._x(rng.start), self._x(rng.end)
            color = QColor(RANGE_COLORS[index % len(RANGE_COLORS)])
            fill = QColor(color)
            fill.setAlpha(90 if rng.id != self._selected_id else 140)
            painter.fillRect(int(x1), strip_y, max(2, int(x2 - x1)),
                             STRIP_H + WAVE_H, fill)
            painter.setPen(QPen(color, 2 if rng.id == self._selected_id else 1))
            painter.drawRect(int(x1), strip_y, max(2, int(x2 - x1)),
                             STRIP_H + WAVE_H - 1)
        # 拖曳中預覽與 I O 待定點
        if self._drag_start is not None and self._drag_now is not None:
            x1 = self._x(min(self._drag_start, self._drag_now))
            x2 = self._x(max(self._drag_start, self._drag_now))
            fill = QColor(COLORS["accent"])
            fill.setAlpha(70)
            painter.fillRect(int(x1), strip_y, max(1, int(x2 - x1)),
                             STRIP_H + WAVE_H, fill)
        for pending in (self._pending_in, self._pending_out):
            if pending is not None:
                x = int(self._x(pending))
                painter.setPen(QPen(QColor(COLORS["review"]), 2))
                painter.drawLine(x, strip_y, x, strip_y + STRIP_H + WAVE_H)
        # 播放頭
        px = int(self._x(self._playhead))
        painter.setPen(QPen(QColor(COLORS["playhead"]), 2))
        painter.drawLine(px, 0, px, h)
        painter.end()

    # ---------- 滑鼠與鍵盤 ----------
    def mousePressEvent(self, event):  # noqa: N802
        self.setFocus()
        if event.button() != Qt.MouseButton.LeftButton or self._duration <= 0:
            return
        x, y = event.position().x(), event.position().y()
        if y < RULER_H:
            seconds = self._seconds_at(x)
            self.set_playhead(seconds)
            self.seek_requested.emit(seconds)
            return
        hit = self._range_at(x)
        if hit is not None:
            self.select_range(hit.id)
            self.set_playhead(hit.start)
            self.seek_requested.emit(hit.start)
            return
        self.select_range(None)
        self._drag_start = self._drag_now = self._seconds_at(x)

    def mouseMoveEvent(self, event):  # noqa: N802
        if self._drag_start is not None:
            self._drag_now = self._seconds_at(event.position().x())
            self.update()

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton \
                or self._drag_start is None:
            return
        start, end = sorted((self._drag_start,
                             self._seconds_at(event.position().x())))
        self._drag_start = self._drag_now = None
        self.update()
        if end - start >= 0.1:
            self.range_added.emit(round(start, 3), round(end, 3))
        else:  # 單擊空白處 移動播放頭
            self.set_playhead(start)
            self.seek_requested.emit(start)

    def keyPressEvent(self, event):  # noqa: N802
        key = event.key()
        if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            if self._selected_id:
                self.range_deleted.emit(self._selected_id)
        elif key == Qt.Key.Key_I:
            self.set_in_at_playhead()
        elif key == Qt.Key.Key_O:
            self.set_out_at_playhead()
        elif key == Qt.Key.Key_Escape:
            self._pending_in = self._pending_out = None
            self.update()
        else:
            super().keyPressEvent(event)

    def set_in_at_playhead(self) -> None:
        self._pending_in = self._playhead
        self._maybe_emit_io()
        self.update()

    def set_out_at_playhead(self) -> None:
        self._pending_out = self._playhead
        self._maybe_emit_io()
        self.update()

    def _maybe_emit_io(self):
        if self._pending_in is None or self._pending_out is None:
            return
        start, end = sorted((self._pending_in, self._pending_out))
        self._pending_in = self._pending_out = None
        if end - start >= 0.1:
            self.range_added.emit(round(start, 3), round(end, 3))

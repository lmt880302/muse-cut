"""Muse Cut 主視窗

左 專案與媒體 中 預覽 右 AI 分析 字幕 設定 底 時間軸
core 模組以防禦式匯入對接 SPEC API 任一核心功能失敗只顯示中文訊息不崩潰
原始影片永不修改 所有寫入只發生在專案資料庫 縮圖快取與匯出目錄
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QStandardPaths, Qt, QThreadPool, QTimer, QUrl
from PySide6.QtGui import QAction, QColor, QIcon, QKeySequence, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDoubleSpinBox,
    QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar,
    QPushButton, QSlider, QSpinBox, QSplitter, QTableWidget, QTableWidgetItem,
    QTabWidget, QToolBar, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PySide6.QtMultimediaWidgets import QVideoWidget
except Exception:  # 缺少多媒體後端時仍可開啟介面
    QAudioOutput = QMediaPlayer = QVideoWidget = None

from .theme import COLORS
from .timeline_widget import TimelineWidget, format_clock, format_timecode
from .workers import FunctionWorker

VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".mkv", ".avi"}
DECISION_LABEL = {"KEEP": "保留", "REMOVE": "移除", "REVIEW": "待確認"}
DECISION_COLOR = {"KEEP": COLORS["keep"], "REMOVE": COLORS["remove"], "REVIEW": COLORS["review"]}


# ---------- 備援資料模型 core 缺失時使用 欄位與 SPEC 完全一致 ----------
@dataclass
class _MediaItem:
    id: str
    path: str
    filename: str
    duration: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    capture_date: str | None = None
    capture_source: str = "unknown"
    subtitle_enabled: bool = False
    subtitle_lang: str = "auto"
    sort_order: int = 0
    missing: bool = False

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        return cls(**{k: v for k, v in dict(d).items() if k in cls.__dataclass_fields__})


@dataclass
class _Segment:
    id: str
    media_id: str
    start: float
    end: float
    kind: str = "manual"
    decision: str = "REVIEW"
    reason: str = ""
    manual: bool = False

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        return cls(**{k: v for k, v in dict(d).items() if k in cls.__dataclass_fields__})


@dataclass
class _SubtitleCue:
    id: str
    media_id: str
    start: float
    end: float
    text: str = ""

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        return cls(**{k: v for k, v in dict(d).items() if k in cls.__dataclass_fields__})


@dataclass
class _TimelineClip:
    id: str
    media_id: str
    source_in: float
    source_out: float
    order: int = 0

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        return cls(**{k: v for k, v in dict(d).items() if k in cls.__dataclass_fields__})


@dataclass
class _ProjectSettings:
    silence_db: float = -35
    silence_min: float = 1.5
    silence_buffer: float = 0.2
    scene_threshold: float = 27
    whisper_model: str = "small"
    export_dir: str = ""

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        return cls(**{k: v for k, v in dict(d).items() if k in cls.__dataclass_fields__})


try:
    from ..core.models import MediaItem, ProjectSettings, Segment, SubtitleCue, TimelineClip
except Exception:
    MediaItem, Segment, SubtitleCue = _MediaItem, _Segment, _SubtitleCue
    TimelineClip, ProjectSettings = _TimelineClip, _ProjectSettings

try:
    from ..core.db import ProjectDB
except Exception:
    ProjectDB = None

try:
    from ..core import media as core_media
except Exception:
    core_media = None
try:
    from ..core import analysis as core_analysis
except Exception:
    core_analysis = None
try:
    from ..core import subtitles as core_subtitles
except Exception:
    core_subtitles = None
try:
    from ..core import export as core_export
except Exception:
    core_export = None


class _FallbackDB:
    """core.db 缺失時的備援 SQLite JSON 儲存 表名與 SPEC 一致"""

    def __init__(self, path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        for table in ("media", "segments", "cues", "timeline"):
            self.conn.execute(f"CREATE TABLE IF NOT EXISTS {table} (id TEXT PRIMARY KEY, data TEXT)")
        self.conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS error_log (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, message TEXT)")
        self.conn.commit()

    def _save(self, table, items):
        self.conn.execute(f"DELETE FROM {table}")
        for item in items or []:
            data = item.to_dict() if hasattr(item, "to_dict") else dict(item)
            self.conn.execute(f"INSERT OR REPLACE INTO {table} VALUES (?, ?)",
                              (str(data.get("id", uuid.uuid4().hex)), json.dumps(data, ensure_ascii=False)))
        self.conn.commit()

    def _load(self, table, cls):
        rows = self.conn.execute(f"SELECT data FROM {table}").fetchall()
        return [cls.from_dict(json.loads(r[0])) for r in rows]

    def save_media(self, items): self._save("media", items)
    def load_media(self): return self._load("media", MediaItem)
    def save_segments(self, items): self._save("segments", items)
    def load_segments(self): return self._load("segments", Segment)
    def save_cues(self, items): self._save("cues", items)
    def load_cues(self): return self._load("cues", SubtitleCue)
    def save_timeline(self, items): self._save("timeline", items)
    def load_timeline(self): return self._load("timeline", TimelineClip)

    def save_settings(self, settings):
        data = settings.to_dict() if hasattr(settings, "to_dict") else dict(settings)
        self.conn.execute("INSERT OR REPLACE INTO settings VALUES ('project', ?)",
                          (json.dumps(data, ensure_ascii=False),))
        self.conn.commit()

    def load_settings(self):
        row = self.conn.execute("SELECT value FROM settings WHERE key='project'").fetchone()
        return ProjectSettings.from_dict(json.loads(row[0])) if row else ProjectSettings()

    def log_error(self, msg):
        self.conn.execute("INSERT INTO error_log (ts, message) VALUES (?, ?)",
                          (datetime.now().isoformat(timespec="seconds"), str(msg)))
        self.conn.commit()

    def errors(self):
        return [f"{ts} {msg}" for ts, msg in
                self.conn.execute("SELECT ts, message FROM error_log ORDER BY id DESC LIMIT 200")]


def _uid() -> str:
    return uuid.uuid4().hex[:16]


def _probe_fallback(path: str):
    """core.media 缺失時以 ffprobe 基本探測 只讀不改原始檔"""
    p = Path(path)
    duration, width, height, fps, capture = 0.0, 0, 0, 0.0, None
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json",
             "-show_format", "-show_streams", str(p)],
            capture_output=True, text=True, timeout=30)
        info = json.loads(out.stdout or "{}")
        fmt = info.get("format", {})
        duration = float(fmt.get("duration") or 0)
        capture = (fmt.get("tags") or {}).get("creation_time")
        for stream in info.get("streams", []):
            if stream.get("codec_type") == "video":
                width, height = int(stream.get("width") or 0), int(stream.get("height") or 0)
                rate = str(stream.get("avg_frame_rate") or "0/1")
                num, _, den = rate.partition("/")
                fps = float(num) / float(den or 1) if float(den or 1) else 0.0
                break
    except Exception:
        pass
    source = "metadata" if capture else "file"
    if not capture and p.exists():
        capture = datetime.fromtimestamp(p.stat().st_ctime).isoformat(timespec="seconds")
    return MediaItem(id=_uid(), path=str(p), filename=p.name, duration=duration,
                     width=width, height=height, fps=fps, capture_date=capture,
                     capture_source=source, missing=not p.exists())


def _thumbnail_fallback(path: str, out_path: str, at: float = 1.0, width: int = 320):
    try:
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["ffmpeg", "-y", "-ss", str(at), "-i", path, "-frames:v", "1",
             "-vf", f"scale={width}:-2", out_path],
            capture_output=True, timeout=30)
        return out_path if Path(out_path).exists() else None
    except Exception:
        return None


class MediaTree(QTreeWidget):
    """支援拖放影片檔的媒體樹"""

    files_dropped = None  # 由主視窗以回呼指派

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.on_files_dropped = None

    def dragEnterEvent(self, event):  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event):  # noqa: N802
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths and self.on_files_dropped:
            self.on_files_dropped(paths)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)


class MainWindow(QMainWindow):
    def __init__(self, db_path=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Muse Cut")
        self.resize(1440, 900)
        self.setAcceptDrops(True)

        self.media: list = []
        self.segments: list = []
        self.cues: list = []
        self.settings = ProjectSettings()
        self.db = None
        self.db_path = str(db_path) if db_path else self._default_db_path()
        self.project_name = Path(self.db_path).stem or "未命名專案"
        self.current_media_id = None
        self._checked_ids: set = set()
        self._thumb_paths: dict = {}
        self._workers: set = set()
        self._current_worker = None
        self._preview_end = None
        self._rebuilding = False
        self._error_lines: list = []
        self._pool = QThreadPool.globalInstance()

        self._build_ui()
        self._open_db(self.db_path, quiet=True)
        self._load_project()
        self._refresh_all()
        current = self._media_by_id(self.current_media_id)
        if current is not None and not getattr(current, "missing", False):
            self._load_preview(current)
        self._set_status("就緒 匯入影片開始")

    # ================= 版面 =================
    def _default_db_path(self) -> str:
        base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
        folder = Path(base) if base else Path.home() / ".muse-cut"
        folder.mkdir(parents=True, exist_ok=True)
        return str(folder / "project.db")

    def _build_ui(self):
        self._build_menus()
        self._build_toolbar()

        outer = QSplitter(Qt.Orientation.Vertical)
        top = QSplitter(Qt.Orientation.Horizontal)
        top.addWidget(self._build_media_panel())
        top.addWidget(self._build_preview_panel())
        top.addWidget(self._build_right_panel())
        top.setSizes([370, 610, 420])
        top.setStretchFactor(1, 1)
        outer.addWidget(top)
        outer.addWidget(self._build_timeline_panel())
        outer.setSizes([640, 230])
        outer.setStretchFactor(0, 1)
        self.setCentralWidget(outer)
        self._build_statusbar()

    def _build_menus(self):
        menu_file = self.menuBar().addMenu("檔案")
        self.act_new = QAction("新專案", self, shortcut=QKeySequence.StandardKey.New)
        self.act_open = QAction("開啟專案", self, shortcut=QKeySequence.StandardKey.Open)
        self.act_save = QAction("儲存專案", self, shortcut=QKeySequence.StandardKey.Save)
        self.act_export = QAction("匯出專案", self, shortcut="Ctrl+E")
        self.act_new.triggered.connect(self.new_project)
        self.act_open.triggered.connect(self.open_project)
        self.act_save.triggered.connect(lambda: self.save_project(show_message=True))
        self.act_export.triggered.connect(self.export_project)
        for act in (self.act_new, self.act_open, self.act_save):
            menu_file.addAction(act)
        menu_file.addSeparator()
        menu_file.addAction(self.act_export)
        menu_file.addSeparator()
        act_quit = QAction("結束", self, shortcut=QKeySequence.StandardKey.Quit)
        act_quit.triggered.connect(self.close)
        menu_file.addAction(act_quit)

        menu_edit = self.menuBar().addMenu("編輯")
        self.act_undo = QAction("復原", self, shortcut=QKeySequence.StandardKey.Undo)
        self.act_redo = QAction("重做", self, shortcut=QKeySequence.StandardKey.Redo)
        self.act_undo.triggered.connect(lambda: self.timeline.undo())
        self.act_redo.triggered.connect(lambda: self.timeline.redo())
        menu_edit.addAction(self.act_undo)
        menu_edit.addAction(self.act_redo)
        menu_edit.addSeparator()
        act_delete = QAction("刪除時間軸片段", self, shortcut=QKeySequence.StandardKey.Delete)
        act_delete.triggered.connect(lambda: self.timeline.delete_selected())
        menu_edit.addAction(act_delete)

        menu_help = self.menuBar().addMenu("說明")
        act_about = QAction("關於 Muse Cut", self)
        act_about.triggered.connect(lambda: QMessageBox.information(
            self, "關於 Muse Cut",
            "Muse Cut 影片粗剪工具\n原始影片永不修改\nCapCut 匯出格式尚未驗證 匯出前會再次提醒"))
        menu_help.addAction(act_about)

    def _build_toolbar(self):
        bar = QToolBar("主工具列", self)
        bar.setMovable(False)
        self.addToolBar(bar)
        for act in (self.act_new, self.act_open, self.act_save):
            bar.addAction(act)
        bar.addSeparator()
        act_import = QAction("匯入檔案", self)
        act_import.triggered.connect(self.import_files)
        act_folder = QAction("匯入資料夾", self)
        act_folder.triggered.connect(self.import_folder)
        bar.addAction(act_import)
        bar.addAction(act_folder)
        bar.addSeparator()
        bar.addAction(self.act_undo)
        bar.addAction(self.act_redo)
        bar.addSeparator()
        bar.addAction(self.act_export)

    def _build_media_panel(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(8, 8, 8, 8)
        title = QLabel("專案媒體")
        title.setObjectName("title")
        layout.addWidget(title)

        row = QHBoxLayout()
        btn_files = QPushButton("匯入檔案")
        btn_files.clicked.connect(self.import_files)
        btn_folder = QPushButton("匯入資料夾")
        btn_folder.clicked.connect(self.import_folder)
        row.addWidget(btn_files)
        row.addWidget(btn_folder)
        layout.addLayout(row)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜尋檔名")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._refresh_media_tree)
        layout.addWidget(self.search_edit)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("排序"))
        self.sort_combo = QComboBox()
        self.sort_combo.addItems(["拍攝日期", "檔名", "長度"])
        self.sort_combo.currentIndexChanged.connect(self._refresh_media_tree)
        row2.addWidget(self.sort_combo, 1)
        self.sort_desc = QPushButton("遞減")
        self.sort_desc.setCheckable(True)
        self.sort_desc.toggled.connect(self._refresh_media_tree)
        row2.addWidget(self.sort_desc)
        layout.addLayout(row2)

        row3 = QHBoxLayout()
        btn_all = QPushButton("全選")
        btn_all.clicked.connect(lambda: self._set_all_checked(True))
        btn_none = QPushButton("全不選")
        btn_none.clicked.connect(lambda: self._set_all_checked(False))
        btn_invert = QPushButton("反選")
        btn_invert.clicked.connect(self._invert_checked)
        self.group_check = QCheckBox("依日期分組")
        self.group_check.setChecked(True)
        self.group_check.toggled.connect(self._refresh_media_tree)
        row3.addWidget(btn_all)
        row3.addWidget(btn_none)
        row3.addWidget(btn_invert)
        row3.addWidget(self.group_check)
        layout.addLayout(row3)

        self.media_tree = MediaTree()
        self.media_tree.on_files_dropped = self.import_paths
        self.media_tree.setColumnCount(4)
        self.media_tree.setHeaderLabels(["選取", "縮圖", "檔案", "字幕"])
        self.media_tree.setIconSize(self._thumb_size())
        self.media_tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        header = self.media_tree.header()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.media_tree.setColumnWidth(0, 40)
        self.media_tree.setColumnWidth(1, 82)
        self.media_tree.setColumnWidth(3, 40)
        self.media_tree.itemChanged.connect(self._on_media_item_changed)
        self.media_tree.itemClicked.connect(self._on_media_clicked)
        self.media_tree.itemDoubleClicked.connect(
            lambda item, col: self._add_media_to_timeline(item.data(0, Qt.ItemDataRole.UserRole)))
        self.media_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.media_tree.customContextMenuRequested.connect(self._media_context_menu)
        layout.addWidget(self.media_tree, 1)

        hint = QLabel("可拖放檔案或資料夾到此處 雙擊加入時間軸")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        row4 = QHBoxLayout()
        btn_add = QPushButton("加入時間軸")
        btn_add.setObjectName("primary")
        btn_add.clicked.connect(self._add_checked_to_timeline)
        btn_remove = QPushButton("移除媒體")
        btn_remove.clicked.connect(self._remove_checked_media)
        row4.addWidget(btn_add)
        row4.addWidget(btn_remove)
        layout.addLayout(row4)
        panel.setMinimumWidth(300)
        return panel

    @staticmethod
    def _thumb_size():
        from PySide6.QtCore import QSize
        return QSize(76, 43)

    def _build_preview_panel(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("previewPanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(8, 8, 8, 8)
        self.preview_title = QLabel("預覽")
        self.preview_title.setObjectName("title")
        layout.addWidget(self.preview_title)

        self.player = None
        self.audio = None
        if QMediaPlayer is not None and QVideoWidget is not None:
            try:
                self.video_widget = QVideoWidget()
                self.video_widget.setMinimumSize(320, 200)
                self.player = QMediaPlayer(self)
                self.audio = QAudioOutput(self)
                self.player.setAudioOutput(self.audio)
                self.player.setVideoOutput(self.video_widget)
                self.player.positionChanged.connect(self._on_player_position)
                self.player.durationChanged.connect(self._on_player_duration)
                self.player.playbackStateChanged.connect(self._on_playback_state)
                self.player.errorOccurred.connect(
                    lambda err, msg: self._show_error(f"預覽播放失敗 {msg}"))
                layout.addWidget(self.video_widget, 1)
            except Exception as exc:
                self.player = None
                layout.addWidget(self._placeholder(f"預覽播放器初始化失敗 {exc}"), 1)
        else:
            layout.addWidget(self._placeholder("此環境缺少 Qt 多媒體後端 無法預覽"), 1)

        tc_row = QHBoxLayout()
        self.tc_source_label = QLabel("來源 TC 00:00:00:00")
        self.tc_source_label.setObjectName("tcSource")
        self.tc_timeline_label = QLabel("時間軸 TC 00:00:00:00")
        self.tc_timeline_label.setObjectName("tcTimeline")
        tc_row.addWidget(self.tc_source_label)
        tc_row.addStretch(1)
        tc_row.addWidget(self.tc_timeline_label)
        layout.addLayout(tc_row)

        self.seek_slider = QSlider(Qt.Orientation.Horizontal)
        self.seek_slider.setRange(0, 0)
        self.seek_slider.sliderMoved.connect(lambda v: self._seek_ms(v))
        layout.addWidget(self.seek_slider)

        row = QHBoxLayout()
        self.btn_prev_frame = QPushButton("上一格")
        self.btn_prev_frame.clicked.connect(lambda: self._step_frame(-1))
        self.btn_play = QPushButton("播放")
        self.btn_play.setObjectName("primary")
        self.btn_play.clicked.connect(self._toggle_play)
        self.btn_next_frame = QPushButton("下一格")
        self.btn_next_frame.clicked.connect(lambda: self._step_frame(1))
        self.position_label = QLabel("00:00.0 / 00:00.0")
        self.position_label.setObjectName("muted")
        row.addStretch(1)
        row.addWidget(self.btn_prev_frame)
        row.addWidget(self.btn_play)
        row.addWidget(self.btn_next_frame)
        row.addWidget(self.position_label)
        row.addStretch(1)
        layout.addLayout(row)

        self._preview_timer = QTimer(self)
        self._preview_timer.setInterval(60)
        self._preview_timer.timeout.connect(self._check_preview_end)
        panel.setMinimumWidth(360)
        return panel

    @staticmethod
    def _placeholder(text) -> QLabel:
        label = QLabel(text)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setObjectName("muted")
        label.setWordWrap(True)
        return label

    def _build_right_panel(self) -> QWidget:
        from PySide6.QtWidgets import QScrollArea

        def scrollable(page):
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setFrameShape(QScrollArea.Shape.NoFrame)
            area.setWidget(page)
            return area

        tabs = QTabWidget()
        tabs.addTab(scrollable(self._build_analysis_tab()), "AI 分析")
        tabs.addTab(scrollable(self._build_subtitle_tab()), "字幕")
        tabs.addTab(scrollable(self._build_settings_tab()), "設定")
        tabs.setMinimumWidth(360)
        return tabs

    def _build_analysis_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 8, 8, 8)

        group = QGroupBox("分析參數")
        form = QFormLayout(group)
        self.scene_spin = QDoubleSpinBox()
        self.scene_spin.setRange(1, 100)
        self.scene_spin.setDecimals(1)
        self.scene_spin.setValue(float(getattr(self.settings, "scene_threshold", 27) or 27))
        self.scene_spin.setToolTip("數值越小 切分越敏感")
        form.addRow("場景門檻", self.scene_spin)
        self.silence_db_spin = QDoubleSpinBox()
        self.silence_db_spin.setRange(-80, 0)
        self.silence_db_spin.setDecimals(1)
        self.silence_db_spin.setSuffix(" dB")
        self.silence_db_spin.setValue(float(getattr(self.settings, "silence_db", -35) or -35))
        form.addRow("靜音門檻", self.silence_db_spin)
        self.silence_min_spin = QDoubleSpinBox()
        self.silence_min_spin.setRange(0.1, 30)
        self.silence_min_spin.setDecimals(2)
        self.silence_min_spin.setSuffix(" 秒")
        self.silence_min_spin.setValue(float(getattr(self.settings, "silence_min", 1.5) or 1.5))
        form.addRow("靜音最短長度", self.silence_min_spin)
        self.silence_buffer_spin = QDoubleSpinBox()
        self.silence_buffer_spin.setRange(0, 5)
        self.silence_buffer_spin.setDecimals(2)
        self.silence_buffer_spin.setSuffix(" 秒")
        self.silence_buffer_spin.setValue(float(getattr(self.settings, "silence_buffer", 0.2) or 0.2))
        form.addRow("靜音保留緩衝", self.silence_buffer_spin)
        for spin in (self.scene_spin, self.silence_db_spin,
                     self.silence_min_spin, self.silence_buffer_spin):
            spin.valueChanged.connect(self._sync_settings_from_ui)
        layout.addWidget(group)

        row = QHBoxLayout()
        self.btn_analyze = QPushButton("執行分析")
        self.btn_analyze.setObjectName("primary")
        self.btn_analyze.clicked.connect(self.run_analysis)
        self.btn_analyze_cancel = QPushButton("取消")
        self.btn_analyze_cancel.setEnabled(False)
        self.btn_analyze_cancel.clicked.connect(self._cancel_current_worker)
        row.addWidget(self.btn_analyze, 1)
        row.addWidget(self.btn_analyze_cancel)
        layout.addLayout(row)
        hint = QLabel("分析勾選的影片 未勾選時分析目前影片 手動調整過的片段不會被覆蓋")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.segment_table = QTableWidget(0, 5)
        self.segment_table.setHorizontalHeaderLabels(["決策", "類型", "範圍", "原因", "手動"])
        self.segment_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.segment_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        seg_header = self.segment_table.horizontalHeader()
        seg_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        for col in (0, 1, 2, 4):
            seg_header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.segment_table.setMinimumHeight(160)
        self.segment_table.itemSelectionChanged.connect(self._on_segment_selected)
        self.segment_table.itemDoubleClicked.connect(lambda *_: self.preview_segment())
        layout.addWidget(self.segment_table, 1)

        edit_group = QGroupBox("片段調整")
        edit_form = QFormLayout(edit_group)
        self.seg_start_spin = QDoubleSpinBox()
        self.seg_start_spin.setRange(0, 86400)
        self.seg_start_spin.setDecimals(2)
        self.seg_start_spin.setSuffix(" 秒")
        self.seg_end_spin = QDoubleSpinBox()
        self.seg_end_spin.setRange(0, 86400)
        self.seg_end_spin.setDecimals(2)
        self.seg_end_spin.setSuffix(" 秒")
        edit_form.addRow("開始", self.seg_start_spin)
        edit_form.addRow("結束", self.seg_end_spin)
        layout.addWidget(edit_group)

        row2 = QHBoxLayout()
        for text, decision in (("保留", "KEEP"), ("移除", "REMOVE"), ("待確認", "REVIEW")):
            btn = QPushButton(text)
            btn.clicked.connect(lambda _=False, d=decision: self._set_segment_decision(d))
            row2.addWidget(btn)
        layout.addLayout(row2)
        row3 = QHBoxLayout()
        btn_accept = QPushButton("接受建議")
        btn_accept.clicked.connect(lambda: self._accept_reject_segment(True))
        btn_reject = QPushButton("拒絕建議")
        btn_reject.clicked.connect(lambda: self._accept_reject_segment(False))
        btn_preview = QPushButton("預覽片段")
        btn_preview.clicked.connect(self.preview_segment)
        btn_apply = QPushButton("套用範圍")
        btn_apply.clicked.connect(self._apply_segment_range)
        for btn in (btn_accept, btn_reject, btn_preview, btn_apply):
            row3.addWidget(btn)
        layout.addLayout(row3)

        btn_build = QPushButton("依保留片段建立時間軸")
        btn_build.setObjectName("primary")
        btn_build.clicked.connect(self._build_timeline_from_segments)
        layout.addWidget(btn_build)
        return page

    def _build_subtitle_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 8, 8, 8)

        group = QGroupBox("語音辨識")
        form = QFormLayout(group)
        self.lang_combo = QComboBox()
        for label, code in (("繁體中文", "zh-TW"), ("英文", "en"), ("日文", "ja"),
                            ("韓文", "ko"), ("自動偵測", "auto")):
            self.lang_combo.addItem(label, code)
        form.addRow("語言", self.lang_combo)
        self.model_combo = QComboBox()
        self.model_combo.addItems(["tiny", "base", "small", "medium", "large-v3"])
        self.model_combo.setCurrentText(str(getattr(self.settings, "whisper_model", "small") or "small"))
        self.model_combo.currentTextChanged.connect(self._sync_settings_from_ui)
        form.addRow("模型大小", self.model_combo)
        layout.addWidget(group)

        row = QHBoxLayout()
        self.btn_transcribe = QPushButton("辨識已勾字幕的影片")
        self.btn_transcribe.setObjectName("primary")
        self.btn_transcribe.clicked.connect(lambda: self.run_transcribe(replace=False))
        self.btn_retranscribe = QPushButton("重新辨識")
        self.btn_retranscribe.clicked.connect(lambda: self.run_transcribe(replace=True))
        row.addWidget(self.btn_transcribe, 1)
        row.addWidget(self.btn_retranscribe)
        layout.addLayout(row)
        hint = QLabel("只辨識左側字幕欄已勾選的影片 預設全部不勾")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.cue_table = QTableWidget(0, 4)
        self.cue_table.setHorizontalHeaderLabels(["檔案", "開始 秒", "結束 秒", "字幕文字"])
        self.cue_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        cue_header = self.cue_table.horizontalHeader()
        cue_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        for col in (0, 1, 2):
            cue_header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        self.cue_table.setMinimumHeight(220)
        self.cue_table.cellChanged.connect(self._on_cue_cell_changed)
        layout.addWidget(self.cue_table, 1)

        row2 = QHBoxLayout()
        btn_merge = QPushButton("合併選取")
        btn_merge.clicked.connect(self._merge_selected_cues)
        btn_split = QPushButton("分割字幕")
        btn_split.clicked.connect(self._split_selected_cue)
        btn_add = QPushButton("新增字幕")
        btn_add.clicked.connect(self._add_cue)
        btn_delete = QPushButton("刪除字幕")
        btn_delete.clicked.connect(self._delete_selected_cues)
        for btn in (btn_merge, btn_split, btn_add, btn_delete):
            row2.addWidget(btn)
        layout.addLayout(row2)
        return page

    def _build_settings_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(8, 8, 8, 8)

        group = QGroupBox("匯出設定")
        form = QFormLayout(group)
        export_row = QHBoxLayout()
        self.export_dir_edit = QLineEdit(str(getattr(self.settings, "export_dir", "") or ""))
        self.export_dir_edit.setPlaceholderText("尚未設定匯出資料夾")
        self.export_dir_edit.editingFinished.connect(self._sync_settings_from_ui)
        btn_browse = QPushButton("瀏覽")
        btn_browse.clicked.connect(self._choose_export_dir)
        export_row.addWidget(self.export_dir_edit, 1)
        export_row.addWidget(btn_browse)
        form.addRow("匯出資料夾", export_row)
        self.settings_model_combo = QComboBox()
        self.settings_model_combo.addItems(["tiny", "base", "small", "medium", "large-v3"])
        self.settings_model_combo.setCurrentText(
            str(getattr(self.settings, "whisper_model", "small") or "small"))
        self.settings_model_combo.currentTextChanged.connect(self._on_settings_model_changed)
        form.addRow("Whisper 模型", self.settings_model_combo)
        layout.addWidget(group)

        self.project_label = QLabel()
        self.project_label.setObjectName("muted")
        self.project_label.setWordWrap(True)
        layout.addWidget(self.project_label)

        btn_export = QPushButton("匯出專案")
        btn_export.setObjectName("primary")
        btn_export.clicked.connect(self.export_project)
        layout.addWidget(btn_export)

        layout.addWidget(QLabel("錯誤紀錄"))
        self.error_log_view = QPlainTextEdit()
        self.error_log_view.setReadOnly(True)
        layout.addWidget(self.error_log_view, 1)
        btn_refresh_log = QPushButton("重新整理紀錄")
        btn_refresh_log.clicked.connect(self._refresh_error_log)
        layout.addWidget(btn_refresh_log)
        return page

    def _build_timeline_panel(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(8, 6, 8, 8)
        row = QHBoxLayout()
        title = QLabel("時間軸")
        title.setObjectName("title")
        row.addWidget(title)
        self.btn_undo = QPushButton("復原")
        self.btn_undo.clicked.connect(lambda: self.timeline.undo())
        self.btn_redo = QPushButton("重做")
        self.btn_redo.clicked.connect(lambda: self.timeline.redo())
        btn_delete = QPushButton("刪除片段")
        btn_delete.clicked.connect(lambda: self.timeline.delete_selected())
        row.addWidget(self.btn_undo)
        row.addWidget(self.btn_redo)
        row.addWidget(btn_delete)
        row.addSpacing(16)
        row.addWidget(QLabel("縮放"))
        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setRange(2, 240)
        self.zoom_slider.setValue(24)
        self.zoom_slider.setFixedWidth(180)
        self.zoom_slider.valueChanged.connect(
            lambda v: hasattr(self, "timeline") and self.timeline.set_zoom(v))
        row.addWidget(self.zoom_slider)
        row.addStretch(1)
        self.timeline_info = QLabel("總長度 00:00.0")
        self.timeline_info.setObjectName("muted")
        row.addWidget(self.timeline_info)
        layout.addLayout(row)

        self.timeline = TimelineWidget()
        self.timeline.clips_changed.connect(self._on_timeline_changed)
        self.timeline.clip_selected.connect(self._on_timeline_clip_selected)
        self.timeline.playhead_moved.connect(self._on_timeline_playhead)
        self.timeline.clip_activated.connect(self._preview_timeline_clip)
        layout.addWidget(self.timeline, 1)
        return panel

    def _build_statusbar(self):
        self.status_label = QLabel("就緒")
        self.statusBar().addWidget(self.status_label, 1)
        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedWidth(220)
        self.progress_bar.setVisible(False)
        self.statusBar().addPermanentWidget(self.progress_bar)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.setVisible(False)
        self.btn_cancel.clicked.connect(self._cancel_current_worker)
        self.statusBar().addPermanentWidget(self.btn_cancel)

    # ================= 專案存取 =================
    def _open_db(self, path, quiet=False):
        try:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            self.db = ProjectDB(path) if ProjectDB is not None else _FallbackDB(path)
            self.db_path = str(path)
            self.project_name = Path(path).stem or "未命名專案"
            return True
        except Exception as exc:
            self.db = None
            if not quiet:
                self._show_error(f"開啟專案資料庫失敗 {exc}")
            else:
                self._log_error(f"開啟專案資料庫失敗 {exc}")
            return False

    def _load_project(self):
        if self.db is None:
            return
        try:
            self.media = list(self.db.load_media() or [])
            self.segments = list(self.db.load_segments() or [])
            self.cues = list(self.db.load_cues() or [])
            clips = list(self.db.load_timeline() or [])
            settings = self.db.load_settings()
            if settings is not None:
                self.settings = settings if not isinstance(settings, dict) \
                    else ProjectSettings.from_dict(settings)
            for item in self.media:
                item.missing = not Path(item.path).exists()
            self.timeline.set_clips(clips)
            if self.media:
                self.current_media_id = self.media[0].id
        except Exception as exc:
            self._log_error(f"載入專案失敗 {exc}")

    def save_project(self, show_message=False):
        if self.db is None and not self._open_db(self.db_path):
            return False
        try:
            self._sync_settings_from_ui()
            self.db.save_media(self.media)
            self.db.save_segments(self.segments)
            self.db.save_cues(self.cues)
            self.db.save_timeline(self.timeline.clips())
            self.db.save_settings(self.settings)
            self._set_status("專案已儲存")
            if show_message:
                QMessageBox.information(self, "儲存專案", "專案已儲存")
            return True
        except Exception as exc:
            self._show_error(f"儲存專案失敗 {exc}")
            return False

    def _autosave(self):
        if self.db is not None:
            self.save_project(show_message=False)

    def new_project(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "新專案", "", "Muse Cut 專案 (*.db);;所有檔案 (*)")
        if not path:
            return
        if not path.endswith(".db"):
            path += ".db"
        if Path(path).exists():
            answer = QMessageBox.question(
                self, "新專案", "檔案已存在 建立新專案會清空其內容 是否繼續")
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.media, self.segments, self.cues = [], [], []
        self.settings = ProjectSettings()
        self._checked_ids.clear()
        self.current_media_id = None
        if self._open_db(path):
            self.timeline.set_clips([])
            self._apply_settings_to_ui()
            self.save_project()
            self._refresh_all()
            self._set_status("已建立新專案")

    def open_project(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "開啟專案", "", "Muse Cut 專案 (*.db *.sqlite);;所有檔案 (*)")
        if not path:
            return
        if self._open_db(path):
            self.media, self.segments, self.cues = [], [], []
            self._checked_ids.clear()
            self._load_project()
            self._apply_settings_to_ui()
            self._refresh_all()
            if self.current_media_id:
                self._load_preview(self._media_by_id(self.current_media_id))
            self._set_status("專案已開啟")

    def export_project(self):
        if core_export is None or not hasattr(core_export, "export_project"):
            self._show_error("匯出模組尚未就緒 無法匯出")
            return
        self._sync_settings_from_ui()
        out_dir = str(getattr(self.settings, "export_dir", "") or "")
        if not out_dir:
            out_dir = QFileDialog.getExistingDirectory(self, "選擇匯出資料夾")
            if not out_dir:
                return
            self.export_dir_edit.setText(out_dir)
            self._sync_settings_from_ui()
        answer = QMessageBox.warning(
            self, "匯出專案",
            "CapCut 草稿格式尚未驗證 可能無法在 CapCut 正常開啟\n"
            "同時會匯出字幕與時間軸交換檔作為備援\n是否繼續匯出",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.save_project()
        media, clips, cues, segments, settings = (
            list(self.media), self.timeline.clips(), list(self.cues),
            list(self.segments), self.settings)
        name = self.project_name

        def work(progress_callback=None, cancel_event=None):
            if progress_callback:
                progress_callback(10, "匯出中")
            result = core_export.export_project(out_dir, name, media, clips, cues, segments, settings)
            if progress_callback:
                progress_callback(100, "匯出完成")
            return result

        def done(result):
            paths = result.values() if isinstance(result, dict) else [result]
            listing = "\n".join(str(p) for p in paths if p)
            QMessageBox.information(self, "匯出完成", f"已匯出到 {out_dir}\n{listing}")
            self._set_status("匯出完成")

        self._run_worker(work, done, "匯出專案")

    # ================= 設定同步 =================
    def _sync_settings_from_ui(self, *_):
        try:
            self.settings.scene_threshold = self.scene_spin.value()
            self.settings.silence_db = self.silence_db_spin.value()
            self.settings.silence_min = self.silence_min_spin.value()
            self.settings.silence_buffer = self.silence_buffer_spin.value()
            self.settings.whisper_model = self.model_combo.currentText()
            self.settings.export_dir = self.export_dir_edit.text().strip()
        except Exception:
            pass

    def _apply_settings_to_ui(self):
        s = self.settings
        self.scene_spin.setValue(float(getattr(s, "scene_threshold", 27) or 27))
        self.silence_db_spin.setValue(float(getattr(s, "silence_db", -35) or -35))
        self.silence_min_spin.setValue(float(getattr(s, "silence_min", 1.5) or 1.5))
        self.silence_buffer_spin.setValue(float(getattr(s, "silence_buffer", 0.2) or 0.2))
        model = str(getattr(s, "whisper_model", "small") or "small")
        self.model_combo.setCurrentText(model)
        self.settings_model_combo.setCurrentText(model)
        self.export_dir_edit.setText(str(getattr(s, "export_dir", "") or ""))

    def _on_settings_model_changed(self, text):
        if self.model_combo.currentText() != text:
            self.model_combo.setCurrentText(text)
        self._sync_settings_from_ui()

    def _choose_export_dir(self):
        folder = QFileDialog.getExistingDirectory(self, "選擇匯出資料夾")
        if folder:
            self.export_dir_edit.setText(folder)
            self._sync_settings_from_ui()
            self._autosave()

    # ================= 媒體匯入 =================
    def import_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "匯入影片檔案", "",
            "影片檔案 (*.mp4 *.mov *.m4v *.mkv *.avi);;所有檔案 (*)")
        if paths:
            self.import_paths(paths)

    def import_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "匯入資料夾")
        if folder:
            self.import_paths([folder])

    def dragEnterEvent(self, event):  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):  # noqa: N802
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.import_paths(paths)
            event.acceptProposedAction()

    def import_paths(self, paths):
        files = []
        for raw in paths or []:
            p = Path(raw)
            if p.is_dir():
                files.extend(self._scan_folder(str(p)))
            elif p.is_file() and p.suffix.lower() in VIDEO_EXTS:
                files.append(str(p))
        known = {str(Path(m.path).resolve()) if Path(m.path).exists() else m.path
                 for m in self.media}
        files = [f for f in dict.fromkeys(files)
                 if (str(Path(f).resolve()) if Path(f).exists() else f) not in known]
        if not files:
            self._set_status("沒有新的影片檔案可匯入")
            return

        def work(progress_callback=None, cancel_event=None):
            items = []
            for i, path in enumerate(files):
                if cancel_event is not None and cancel_event.is_set():
                    break
                if progress_callback:
                    progress_callback(int(i * 100 / max(1, len(files))),
                                      f"讀取媒體資訊 {Path(path).name}")
                try:
                    item = core_media.probe(path) if core_media and hasattr(core_media, "probe") \
                        else _probe_fallback(path)
                except Exception:
                    item = _probe_fallback(path)
                if isinstance(item, dict):
                    item = MediaItem.from_dict(item)
                items.append(item)
            if progress_callback:
                progress_callback(100, "匯入完成")
            return items

        def done(items):
            for item in items or []:
                item.sort_order = len(self.media)
                item.subtitle_enabled = bool(getattr(item, "subtitle_enabled", False))
                self.media.append(item)
                self._checked_ids.add(item.id)
            if items and not self.current_media_id:
                self.current_media_id = items[0].id
                self._load_preview(items[0])
            self._refresh_media_tree()
            self._autosave()
            self._set_status(f"已匯入 {len(items or [])} 個影片")
            self._request_thumbnails(items or [])

        self._run_worker(work, done, "匯入媒體")

    def _scan_folder(self, folder):
        if core_media is not None and hasattr(core_media, "scan_folder"):
            try:
                return list(core_media.scan_folder(folder, recursive=True) or [])
            except Exception as exc:
                self._log_error(f"掃描資料夾失敗 {exc}")
        return [str(p) for p in sorted(Path(folder).rglob("*"))
                if p.is_file() and p.suffix.lower() in VIDEO_EXTS]

    def _thumb_cache_dir(self) -> Path:
        base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation)
        folder = (Path(base) if base else Path.home() / ".cache" / "muse-cut") / "thumbnails"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _request_thumbnails(self, items):
        pending = [m for m in items if not getattr(m, "missing", False)
                   and m.id not in self._thumb_paths]
        if not pending:
            return
        cache = self._thumb_cache_dir()

        def work(progress_callback=None, cancel_event=None):
            results = {}
            for i, item in enumerate(pending):
                if cancel_event is not None and cancel_event.is_set():
                    break
                digest = hashlib.md5(item.path.encode("utf-8", "ignore")).hexdigest()[:16]
                out = str(cache / f"{digest}.jpg")
                if Path(out).exists():
                    results[item.id] = out
                    continue
                try:
                    made = core_media.make_thumbnail(item.path, out, at=1.0, width=320) \
                        if core_media and hasattr(core_media, "make_thumbnail") \
                        else _thumbnail_fallback(item.path, out)
                except Exception:
                    made = _thumbnail_fallback(item.path, out)
                if made:
                    results[item.id] = str(made)
                if progress_callback:
                    progress_callback(int((i + 1) * 100 / len(pending)), "產生縮圖")
            return results

        def done(results):
            self._thumb_paths.update(results or {})
            self._refresh_media_tree()

        self._run_worker(work, done, "產生縮圖", quiet=True)

    # ================= 媒體清單 =================
    def _media_by_id(self, media_id):
        return next((m for m in self.media if m.id == media_id), None)

    def _sorted_media(self):
        mode = self.sort_combo.currentIndex()
        items = list(self.media)
        if mode == 1:
            key = lambda m: (m.filename or "").lower()
        elif mode == 2:
            key = lambda m: float(m.duration or 0)
        else:
            key = lambda m: (m.capture_date or "", m.filename or "")
        return sorted(items, key=key, reverse=self.sort_desc.isChecked())

    def _refresh_media_tree(self, *_):
        if not hasattr(self, "media_tree"):
            return
        self._rebuilding = True
        try:
            self.media_tree.clear()
            keyword = self.search_edit.text().strip().lower()
            items = [m for m in self._sorted_media()
                     if not keyword or keyword in (m.filename or "").lower()]
            groups: dict = {}
            if self.group_check.isChecked():
                for item in items:
                    day = (item.capture_date or "")[:10] or "未知日期"
                    groups.setdefault(day, []).append(item)
            else:
                groups = {"": items}
            for day, group_items in groups.items():
                parent = self.media_tree
                if day:
                    group_node = QTreeWidgetItem([f"{day} 共 {len(group_items)} 個"])
                    group_node.setFlags(Qt.ItemFlag.ItemIsEnabled)
                    self.media_tree.addTopLevelItem(group_node)
                    group_node.setFirstColumnSpanned(True)
                    group_node.setExpanded(True)
                    parent = group_node
                for item in group_items:
                    node = QTreeWidgetItem()
                    node.setData(0, Qt.ItemDataRole.UserRole, item.id)
                    node.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                                  | Qt.ItemFlag.ItemIsUserCheckable)
                    node.setCheckState(0, Qt.CheckState.Checked
                                       if item.id in self._checked_ids else Qt.CheckState.Unchecked)
                    thumb = self._thumb_paths.get(item.id)
                    if thumb and Path(thumb).exists():
                        node.setIcon(1, QIcon(thumb))
                    node.setText(2, self._media_info_text(item))
                    node.setToolTip(2, item.path)
                    if getattr(item, "missing", False):
                        node.setForeground(2, QColor(COLORS["remove"]))
                    node.setCheckState(3, Qt.CheckState.Checked
                                       if getattr(item, "subtitle_enabled", False)
                                       else Qt.CheckState.Unchecked)
                    if parent is self.media_tree:
                        self.media_tree.addTopLevelItem(node)
                    else:
                        parent.addChild(node)
                    if item.id == self.current_media_id:
                        self.media_tree.setCurrentItem(node)
            self.media_tree.expandAll()
        finally:
            self._rebuilding = False

    @staticmethod
    def _media_info_text(item) -> str:
        lines = [item.filename or Path(item.path).name]
        meta = [format_clock(item.duration or 0)]
        if item.width and item.height:
            meta.append(f"{item.width}x{item.height}")
        lines.append("  ".join(meta))
        if item.fps:
            lines.append(f"{float(item.fps):.2f} FPS".replace(".00 ", " "))
        if item.capture_date:
            lines.append(str(item.capture_date).replace("T", " ")[:19])
        if getattr(item, "missing", False):
            lines.append("檔案遺失")
        return "\n".join(lines)

    def _iter_media_nodes(self):
        def walk(node):
            for i in range(node.childCount()):
                child = node.child(i)
                if child.data(0, Qt.ItemDataRole.UserRole):
                    yield child
                yield from walk(child)
        root = self.media_tree.invisibleRootItem()
        yield from walk(root)

    def _set_all_checked(self, checked):
        for node in self._iter_media_nodes():
            node.setCheckState(0, Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)

    def _invert_checked(self):
        for node in self._iter_media_nodes():
            node.setCheckState(0, Qt.CheckState.Unchecked
                               if node.checkState(0) == Qt.CheckState.Checked
                               else Qt.CheckState.Checked)

    def _on_media_item_changed(self, item, column):
        if self._rebuilding:
            return
        media_id = item.data(0, Qt.ItemDataRole.UserRole)
        if not media_id:
            return
        if column == 0:
            if item.checkState(0) == Qt.CheckState.Checked:
                self._checked_ids.add(media_id)
            else:
                self._checked_ids.discard(media_id)
        elif column == 3:
            media = self._media_by_id(media_id)
            if media is not None:
                media.subtitle_enabled = item.checkState(3) == Qt.CheckState.Checked
                if media.subtitle_enabled:
                    media.subtitle_lang = self.lang_combo.currentData() or "auto"
                self._autosave()

    def _on_media_clicked(self, item, _column):
        media_id = item.data(0, Qt.ItemDataRole.UserRole)
        if media_id and media_id != self.current_media_id:
            self.current_media_id = media_id
            self._load_preview(self._media_by_id(media_id))
            self._refresh_segments()
            self._refresh_cues()

    def _media_context_menu(self, pos):
        item = self.media_tree.itemAt(pos)
        if item is None or not item.data(0, Qt.ItemDataRole.UserRole):
            return
        media_id = item.data(0, Qt.ItemDataRole.UserRole)
        menu = QMenu(self)
        act_preview = menu.addAction("預覽")
        act_add = menu.addAction("加入時間軸")
        act_subtitle = menu.addAction("切換字幕辨識")
        menu.addSeparator()
        act_remove = menu.addAction("從專案移除")
        chosen = menu.exec(self.media_tree.viewport().mapToGlobal(pos))
        if chosen is act_preview:
            self.current_media_id = media_id
            self._load_preview(self._media_by_id(media_id))
        elif chosen is act_add:
            self._add_media_to_timeline(media_id)
        elif chosen is act_subtitle:
            media = self._media_by_id(media_id)
            if media is not None:
                media.subtitle_enabled = not media.subtitle_enabled
                self._refresh_media_tree()
                self._autosave()
        elif chosen is act_remove:
            self._checked_ids = {media_id}
            self._remove_checked_media()

    def _remove_checked_media(self):
        ids = set(self._checked_ids)
        if not ids:
            self._set_status("請先勾選要移除的媒體")
            return
        answer = QMessageBox.question(
            self, "移除媒體", f"從專案移除 {len(ids)} 個媒體 原始檔案不會被刪除 是否繼續")
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.media = [m for m in self.media if m.id not in ids]
        self.segments = [s for s in self.segments if s.media_id not in ids]
        self.cues = [c for c in self.cues if c.media_id not in ids]
        self.timeline.set_clips(
            [c for c in self.timeline.clips() if c.media_id not in ids], keep_history=True)
        self._checked_ids.clear()
        if self.current_media_id in ids:
            self.current_media_id = self.media[0].id if self.media else None
            self._load_preview(self._media_by_id(self.current_media_id))
        self._refresh_all()
        self._autosave()

    # ================= 預覽 =================
    def _load_preview(self, media):
        self._preview_end = None
        if media is None:
            self.preview_title.setText("預覽")
            return
        self.preview_title.setText(f"預覽 {media.filename}")
        if getattr(media, "missing", False) or not Path(media.path).exists():
            self._show_error(f"檔案遺失 無法預覽 {media.filename}")
            return
        if self.player is not None:
            self.player.setSource(QUrl.fromLocalFile(media.path))
            self.player.pause()
        self._update_timecode_labels(0)

    def _toggle_play(self):
        if self.player is None:
            self._show_error("此環境缺少 Qt 多媒體後端 無法播放")
            return
        if not self.player.source().isValid() or self.player.source().isEmpty():
            media = self._media_by_id(self.current_media_id)
            if media is None:
                self._set_status("請先選擇影片")
                return
            self._load_preview(media)
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self._preview_end = None
            self.player.play()

    def _seek_ms(self, ms):
        if self.player is not None:
            self.player.setPosition(int(ms))

    def _step_frame(self, frames):
        if self.player is None:
            return
        media = self._media_by_id(self.current_media_id)
        fps = float(getattr(media, "fps", 0) or 30) if media else 30
        self.player.pause()
        self.player.setPosition(max(0, self.player.position() + int(frames * 1000 / fps)))

    def _on_player_position(self, ms):
        if not self.seek_slider.isSliderDown():
            self.seek_slider.setValue(int(ms))
        self._update_timecode_labels(ms / 1000.0)

    def _on_player_duration(self, ms):
        self.seek_slider.setRange(0, max(0, int(ms)))

    def _on_playback_state(self, state):
        playing = QMediaPlayer is not None and state == QMediaPlayer.PlaybackState.PlayingState
        self.btn_play.setText("暫停" if playing else "播放")
        if playing:
            self._preview_timer.start()
        else:
            self._preview_timer.stop()

    def _check_preview_end(self):
        if self.player is not None and self._preview_end is not None:
            if self.player.position() >= self._preview_end * 1000:
                self.player.pause()
                self._preview_end = None

    def _update_timecode_labels(self, source_seconds):
        media = self._media_by_id(self.current_media_id)
        fps = float(getattr(media, "fps", 0) or 30) if media else 30
        self.tc_source_label.setText(f"來源 TC {format_timecode(source_seconds, fps)}")
        timeline_seconds = self._source_to_timeline(self.current_media_id, source_seconds)
        if timeline_seconds is None:
            timeline_seconds = self.timeline.playhead()
        self.tc_timeline_label.setText(f"時間軸 TC {format_timecode(timeline_seconds, fps)}")
        duration = float(getattr(media, "duration", 0) or 0) if media else 0
        self.position_label.setText(f"{format_clock(source_seconds)} / {format_clock(duration)}")

    def _source_to_timeline(self, media_id, seconds):
        offset = 0.0
        for clip in self.timeline.clips():
            dur = max(0.0, clip.source_out - clip.source_in)
            if clip.media_id == media_id and clip.source_in <= seconds <= clip.source_out:
                return offset + (seconds - clip.source_in)
            offset += dur
        return None

    def _play_range(self, media, start, end):
        if media is None:
            return
        if self.current_media_id != media.id or self.player is None \
                or self.player.source().toLocalFile() != media.path:
            self.current_media_id = media.id
            self._load_preview(media)
        if self.player is None:
            self._show_error("此環境缺少 Qt 多媒體後端 無法預覽片段")
            return
        self._preview_end = float(end)
        self.player.setPosition(int(float(start) * 1000))
        self.player.play()

    # ================= AI 分析 =================
    def _analysis_targets(self):
        targets = [m for m in self.media if m.id in self._checked_ids
                   and not getattr(m, "missing", False)]
        if not targets and self.current_media_id:
            current = self._media_by_id(self.current_media_id)
            if current is not None and not getattr(current, "missing", False):
                targets = [current]
        return targets

    def run_analysis(self):
        if core_analysis is None:
            self._show_error("AI 分析模組尚未就緒 無法執行分析")
            return
        targets = self._analysis_targets()
        if not targets:
            self._show_error("請先匯入並勾選要分析的影片")
            return
        self._sync_settings_from_ui()
        threshold = self.scene_spin.value()
        db, min_dur, buffer = (self.silence_db_spin.value(),
                               self.silence_min_spin.value(),
                               self.silence_buffer_spin.value())
        existing_manual = [s for s in self.segments if getattr(s, "manual", False)]

        def work(progress_callback=None, cancel_event=None):
            produced = []
            for i, media in enumerate(targets):
                if cancel_event is not None and cancel_event.is_set():
                    break
                base = int(i * 100 / len(targets))
                span = int(100 / len(targets))
                if progress_callback:
                    progress_callback(base, f"分析場景 {media.filename}")
                scenes = core_analysis.detect_scenes(media.path, threshold=threshold)
                if cancel_event is not None and cancel_event.is_set():
                    break
                if progress_callback:
                    progress_callback(base + span // 2, f"分析靜音 {media.filename}")
                silences = core_analysis.detect_silence(
                    media.path, db=db, min_dur=min_dur, buffer=buffer)
                classified = core_analysis.classify_segments(
                    float(media.duration or 0), scenes or [], silences or [])
                manual_here = [s for s in existing_manual if s.media_id == media.id]
                if manual_here and hasattr(core_analysis, "apply_decisions"):
                    try:
                        classified = core_analysis.apply_decisions(classified, manual_here)
                    except Exception:
                        pass
                for entry in classified or []:
                    produced.append((media.id, entry))
                if progress_callback:
                    progress_callback(base + span, f"完成 {media.filename}")
            return produced

        def done(produced):
            target_ids = {m.id for m in targets}
            kept = [s for s in self.segments
                    if s.media_id not in target_ids or getattr(s, "manual", False)]
            seen_manual = {(s.media_id, round(s.start, 2), round(s.end, 2))
                           for s in kept if getattr(s, "manual", False)}
            for media_id, entry in produced or []:
                segment = self._normalize_segment(media_id, entry)
                key = (segment.media_id, round(segment.start, 2), round(segment.end, 2))
                if key in seen_manual:
                    continue
                kept.append(segment)
            self.segments = sorted(kept, key=lambda s: (s.media_id, s.start))
            self._refresh_segments()
            self._autosave()
            self._set_status(f"分析完成 共 {len(produced or [])} 個片段")

        self._run_worker(work, done, "AI 分析", cancellable=True)

    @staticmethod
    def _normalize_segment(media_id, entry):
        if isinstance(entry, dict):
            data = dict(entry)
            data.setdefault("id", _uid())
            data["media_id"] = data.get("media_id") or media_id
            data.setdefault("kind", "scene")
            data.setdefault("decision", "REVIEW")
            data.setdefault("reason", "")
            data.setdefault("manual", False)
            try:
                return Segment.from_dict(data)
            except Exception:
                return _Segment(**{k: v for k, v in data.items()
                                   if k in _Segment.__dataclass_fields__})
        if not getattr(entry, "id", None):
            entry.id = _uid()
        if not getattr(entry, "media_id", None):
            entry.media_id = media_id
        return entry

    def _visible_segments(self):
        if self.current_media_id:
            mine = [s for s in self.segments if s.media_id == self.current_media_id]
            if mine:
                return mine
        return list(self.segments)

    def _refresh_segments(self):
        if not hasattr(self, "segment_table"):
            return
        segments = self._visible_segments()
        self.segment_table.setRowCount(len(segments))
        for row, seg in enumerate(segments):
            chip = QTableWidgetItem(DECISION_LABEL.get(seg.decision, seg.decision))
            chip.setBackground(QColor(DECISION_COLOR.get(seg.decision, COLORS["review"])))
            chip.setForeground(QColor("#ffffff"))
            chip.setData(Qt.ItemDataRole.UserRole, seg.id)
            self.segment_table.setItem(row, 0, chip)
            kind_label = {"scene": "場景", "silence": "靜音", "manual": "手動"}.get(seg.kind, seg.kind)
            self.segment_table.setItem(row, 1, QTableWidgetItem(kind_label))
            self.segment_table.setItem(row, 2, QTableWidgetItem(
                f"{format_clock(seg.start)} - {format_clock(seg.end)}"))
            media = self._media_by_id(seg.media_id)
            reason = seg.reason or ""
            if media is not None and seg.media_id != self.current_media_id:
                reason = f"{media.filename} {reason}".strip()
            self.segment_table.setItem(row, 3, QTableWidgetItem(reason))
            badge = QTableWidgetItem("手動保護" if getattr(seg, "manual", False) else "")
            if getattr(seg, "manual", False):
                badge.setForeground(QColor(COLORS["review"]))
            self.segment_table.setItem(row, 4, badge)

    def _selected_segment(self):
        row = self.segment_table.currentRow()
        if row < 0:
            return None
        item = self.segment_table.item(row, 0)
        seg_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        return next((s for s in self.segments if s.id == seg_id), None)

    def _on_segment_selected(self):
        seg = self._selected_segment()
        if seg is not None:
            self.seg_start_spin.setValue(float(seg.start))
            self.seg_end_spin.setValue(float(seg.end))

    def _set_segment_decision(self, decision):
        seg = self._selected_segment()
        if seg is None:
            self._set_status("請先選擇片段")
            return
        seg.decision = decision
        seg.manual = True
        self._refresh_segments()
        self._autosave()

    def _accept_reject_segment(self, accept):
        seg = self._selected_segment()
        if seg is None:
            self._set_status("請先選擇片段")
            return
        if not accept:
            seg.decision = {"REMOVE": "KEEP", "KEEP": "REMOVE",
                            "REVIEW": "KEEP"}.get(seg.decision, "KEEP")
        seg.manual = True
        self._refresh_segments()
        self._autosave()
        self._set_status("已接受建議並設為手動保護" if accept else "已拒絕建議並設為手動保護")

    def _apply_segment_range(self):
        seg = self._selected_segment()
        if seg is None:
            self._set_status("請先選擇片段")
            return
        start, end = self.seg_start_spin.value(), self.seg_end_spin.value()
        if end <= start:
            self._show_error("片段結束時間必須大於開始時間")
            return
        media = self._media_by_id(seg.media_id)
        if media is not None and media.duration:
            end = min(end, float(media.duration))
        seg.start, seg.end = float(start), float(end)
        seg.manual = True
        if seg.kind != "manual":
            seg.kind = "manual"
        self._refresh_segments()
        self._autosave()

    def preview_segment(self):
        seg = self._selected_segment()
        if seg is None:
            self._set_status("請先選擇片段")
            return
        self._play_range(self._media_by_id(seg.media_id), seg.start, seg.end)

    def _build_timeline_from_segments(self):
        keeps = [s for s in self.segments if s.decision == "KEEP"]
        if not keeps:
            self._show_error("尚無保留片段 請先執行分析或手動設定保留")
            return
        order_of = {m.id: i for i, m in enumerate(self._sorted_media())}
        keeps.sort(key=lambda s: (order_of.get(s.media_id, 999), s.start))
        clips = [TimelineClip(id=_uid(), media_id=s.media_id,
                              source_in=float(s.start), source_out=float(s.end), order=i)
                 for i, s in enumerate(keeps)]
        self.timeline.set_clips(clips)
        self._on_timeline_changed()
        self._set_status(f"已依保留片段建立時間軸 共 {len(clips)} 個片段")

    # ================= 字幕 =================
    def run_transcribe(self, replace=False):
        if core_subtitles is None or not hasattr(core_subtitles, "transcribe"):
            self._show_error("字幕辨識模組尚未就緒 無法執行辨識")
            return
        targets = [m for m in self.media if getattr(m, "subtitle_enabled", False)
                   and not getattr(m, "missing", False)]
        if not targets:
            self._show_error("請先在左側勾選要辨識字幕的影片")
            return
        lang = self.lang_combo.currentData() or "auto"
        model = self.model_combo.currentText()
        self._sync_settings_from_ui()

        def work(progress_callback=None, cancel_event=None):
            produced = {}
            for i, media in enumerate(targets):
                if cancel_event is not None and cancel_event.is_set():
                    break
                if progress_callback:
                    progress_callback(int(i * 100 / len(targets)),
                                      f"辨識字幕 {media.filename}")
                cues = core_subtitles.transcribe(media.path, lang=lang, model=model)
                normalized = []
                for cue in cues or []:
                    if isinstance(cue, dict):
                        data = dict(cue)
                        data.setdefault("id", _uid())
                        data["media_id"] = data.get("media_id") or media.id
                        cue = SubtitleCue.from_dict(data)
                    else:
                        if not getattr(cue, "id", None):
                            cue.id = _uid()
                        if not getattr(cue, "media_id", None):
                            cue.media_id = media.id
                    normalized.append(cue)
                produced[media.id] = normalized
            if progress_callback:
                progress_callback(100, "字幕辨識完成")
            return produced

        def done(produced):
            for media_id, cues in (produced or {}).items():
                if replace:
                    self.cues = [c for c in self.cues if c.media_id != media_id]
                self.cues.extend(cues)
                media = self._media_by_id(media_id)
                if media is not None:
                    media.subtitle_lang = lang
            self.cues.sort(key=lambda c: (c.media_id, c.start))
            self._refresh_cues()
            self._autosave()
            total = sum(len(v) for v in (produced or {}).values())
            self._set_status(f"字幕辨識完成 共 {total} 句")

        self._run_worker(work, done, "字幕辨識", cancellable=True)

    def _refresh_cues(self):
        if not hasattr(self, "cue_table"):
            return
        self._rebuilding = True
        try:
            cues = sorted(self.cues, key=lambda c: (c.media_id, c.start))
            self.cue_table.setRowCount(len(cues))
            for row, cue in enumerate(cues):
                media = self._media_by_id(cue.media_id)
                name_item = QTableWidgetItem(media.filename if media else cue.media_id[:8])
                name_item.setData(Qt.ItemDataRole.UserRole, cue.id)
                name_item.setFlags(name_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.cue_table.setItem(row, 0, name_item)
                self.cue_table.setItem(row, 1, QTableWidgetItem(f"{float(cue.start):.2f}"))
                self.cue_table.setItem(row, 2, QTableWidgetItem(f"{float(cue.end):.2f}"))
                self.cue_table.setItem(row, 3, QTableWidgetItem(cue.text or ""))
        finally:
            self._rebuilding = False

    def _cue_by_row(self, row):
        item = self.cue_table.item(row, 0)
        cue_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        return next((c for c in self.cues if c.id == cue_id), None)

    def _selected_cues(self):
        rows = sorted({index.row() for index in self.cue_table.selectedIndexes()})
        return [cue for cue in (self._cue_by_row(r) for r in rows) if cue is not None]

    def _on_cue_cell_changed(self, row, column):
        if self._rebuilding or column == 0:
            return
        cue = self._cue_by_row(row)
        if cue is None:
            return
        text = self.cue_table.item(row, column).text()
        try:
            if column == 1:
                cue.start = max(0.0, float(text))
            elif column == 2:
                cue.end = max(cue.start + 0.05, float(text))
            elif column == 3:
                cue.text = text
        except ValueError:
            self._show_error("字幕時間必須是秒數數字")
            self._refresh_cues()
            return
        self._autosave()

    def _merge_selected_cues(self):
        selected = self._selected_cues()
        if len(selected) < 2:
            self._set_status("請選取至少兩句字幕再合併")
            return
        if len({c.media_id for c in selected}) > 1:
            self._show_error("只能合併同一支影片的字幕")
            return
        merged = None
        if core_subtitles is not None and hasattr(core_subtitles, "merge_cues"):
            try:
                result = core_subtitles.merge_cues(
                    list(self.cues), [c.id for c in selected])
                if result:
                    self.cues = list(result)
                    merged = True
            except Exception as exc:
                self._log_error(f"合併字幕失敗 改用內建方式 {exc}")
        if not merged:
            selected.sort(key=lambda c: c.start)
            first = selected[0]
            first.end = max(c.end for c in selected)
            first.text = " ".join(c.text.strip() for c in selected if c.text.strip())
            drop = {c.id for c in selected[1:]}
            self.cues = [c for c in self.cues if c.id not in drop]
        self._refresh_cues()
        self._autosave()

    def _split_selected_cue(self):
        selected = self._selected_cues()
        if len(selected) != 1:
            self._set_status("請選取一句字幕再分割")
            return
        cue = selected[0]
        at = (cue.start + cue.end) / 2
        if self.player is not None and self.current_media_id == cue.media_id:
            pos = self.player.position() / 1000.0
            if cue.start < pos < cue.end:
                at = pos
        parts = None
        if core_subtitles is not None and hasattr(core_subtitles, "split_cue"):
            try:
                result = core_subtitles.split_cue(cue, at)
                if result:
                    parts = list(result)
            except Exception as exc:
                self._log_error(f"分割字幕失敗 改用內建方式 {exc}")
        if parts:
            self.cues = [c for c in self.cues if c.id != cue.id] + parts
        else:
            ratio = (at - cue.start) / max(0.01, cue.end - cue.start)
            cut = int(len(cue.text) * ratio)
            second = SubtitleCue(id=_uid(), media_id=cue.media_id, start=at,
                                 end=cue.end, text=cue.text[cut:].strip())
            cue.end = at
            cue.text = cue.text[:cut].strip()
            self.cues.append(second)
        self.cues.sort(key=lambda c: (c.media_id, c.start))
        self._refresh_cues()
        self._autosave()

    def _add_cue(self):
        media_id = self.current_media_id or (self.media[0].id if self.media else None)
        if not media_id:
            self._set_status("請先匯入影片")
            return
        start = self.player.position() / 1000.0 if self.player is not None else 0.0
        self.cues.append(SubtitleCue(id=_uid(), media_id=media_id,
                                     start=start, end=start + 2.0, text=""))
        self.cues.sort(key=lambda c: (c.media_id, c.start))
        self._refresh_cues()
        self._autosave()

    def _delete_selected_cues(self):
        selected = self._selected_cues()
        if not selected:
            self._set_status("請先選取字幕")
            return
        drop = {c.id for c in selected}
        self.cues = [c for c in self.cues if c.id not in drop]
        self._refresh_cues()
        self._autosave()

    # ================= 時間軸連動 =================
    def _add_media_to_timeline(self, media_id):
        media = self._media_by_id(media_id) if media_id else None
        if media is None:
            return
        if getattr(media, "missing", False):
            self._show_error(f"檔案遺失 無法加入時間軸 {media.filename}")
            return
        clip = TimelineClip(id=_uid(), media_id=media.id, source_in=0.0,
                            source_out=float(media.duration or 0),
                            order=len(self.timeline.clips()))
        self.timeline.add_clip(clip)

    def _add_checked_to_timeline(self):
        targets = [m for m in self._sorted_media() if m.id in self._checked_ids]
        if not targets and self.current_media_id:
            current = self._media_by_id(self.current_media_id)
            targets = [current] if current else []
        if not targets:
            self._set_status("請先勾選要加入時間軸的影片")
            return
        for media in targets:
            if not getattr(media, "missing", False):
                self.timeline.add_clip(TimelineClip(
                    id=_uid(), media_id=media.id, source_in=0.0,
                    source_out=float(media.duration or 0),
                    order=len(self.timeline.clips())))
        self._set_status(f"已加入 {len(targets)} 個片段到時間軸")

    def _on_timeline_changed(self):
        self.timeline.set_media_map({m.id: m for m in self.media})
        self.timeline_info.setText(
            f"總長度 {format_clock(self.timeline.total_duration())} "
            f"共 {len(self.timeline.clips())} 個片段")
        self.btn_undo.setEnabled(self.timeline.can_undo())
        self.btn_redo.setEnabled(self.timeline.can_redo())
        self.act_undo.setEnabled(self.timeline.can_undo())
        self.act_redo.setEnabled(self.timeline.can_redo())
        self._autosave()

    def _on_timeline_clip_selected(self, clip_id):
        clip = next((c for c in self.timeline.clips() if c.id == clip_id), None)
        if clip is not None:
            self.timeline.set_playhead(self.timeline.clip_offset(clip.id))
            self._update_timecode_labels(clip.source_in)

    def _on_timeline_playhead(self, seconds):
        # 時間軸播放頭對應回來源片段 顯示來源 TC 並定位預覽
        offset = 0.0
        for clip in self.timeline.clips():
            dur = max(0.0, clip.source_out - clip.source_in)
            if offset <= seconds <= offset + dur:
                source_t = clip.source_in + (seconds - offset)
                media = self._media_by_id(clip.media_id)
                if media is not None and media.id != self.current_media_id:
                    self.current_media_id = media.id
                    self._load_preview(media)
                if self.player is not None:
                    self.player.setPosition(int(source_t * 1000))
                self._update_timecode_labels(source_t)
                return
            offset += dur
        self.tc_timeline_label.setText(f"時間軸 TC {format_timecode(seconds, 30)}")

    def _preview_timeline_clip(self, clip_id):
        clip = next((c for c in self.timeline.clips() if c.id == clip_id), None)
        if clip is not None:
            self._play_range(self._media_by_id(clip.media_id),
                             clip.source_in, clip.source_out)

    # ================= 背景工作與訊息 =================
    def _run_worker(self, fn, on_result, label, cancellable=False, quiet=False):
        worker = FunctionWorker(fn)
        self._workers.add(worker)
        if cancellable or not quiet:
            self._current_worker = worker
        if not quiet:
            self.progress_bar.setVisible(True)
            self.progress_bar.setValue(0)
            self.btn_cancel.setVisible(True)
            self.btn_analyze_cancel.setEnabled(True)
            self._set_status(f"{label}執行中")

        def on_progress(percent, message):
            if not quiet:
                self.progress_bar.setValue(percent)
                if message:
                    self._set_status(message)

        def on_error(message):
            self._show_error(f"{label}失敗 {message}")

        def on_finished():
            self._workers.discard(worker)
            if self._current_worker is worker:
                self._current_worker = None
            if not quiet:
                self.progress_bar.setVisible(False)
                self.btn_cancel.setVisible(False)
                self.btn_analyze_cancel.setEnabled(False)

        worker.signals.progress.connect(on_progress)
        worker.signals.result.connect(on_result)
        worker.signals.error.connect(on_error)
        worker.signals.finished.connect(on_finished)
        self._pool.start(worker)
        return worker

    def _cancel_current_worker(self):
        if self._current_worker is not None:
            self._current_worker.cancel()
            self._set_status("正在取消目前工作")
        for worker in list(self._workers):
            worker.cancel()

    def _set_status(self, message):
        if hasattr(self, "status_label"):
            self.status_label.setText(message)

    def _log_error(self, message):
        line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {message}"
        self._error_lines.append(line)
        if self.db is not None:
            try:
                self.db.log_error(str(message))
            except Exception:
                pass
        self._refresh_error_log()

    def _show_error(self, message):
        self._log_error(message)
        self._set_status(message)
        QMessageBox.warning(self, "Muse Cut", str(message))

    def _refresh_error_log(self):
        if not hasattr(self, "error_log_view"):
            return
        lines = list(self._error_lines)
        if self.db is not None:
            try:
                stored = self.db.errors() or []
                for entry in stored:
                    text = entry if isinstance(entry, str) else str(
                        entry.get("message", entry) if isinstance(entry, dict) else entry)
                    if not any(text in line for line in lines):
                        lines.append(text)
            except Exception:
                pass
        self.error_log_view.setPlainText("\n".join(lines[-200:]))

    # ================= 其他 =================
    def _refresh_all(self):
        self._apply_settings_to_ui()
        self.timeline.set_media_map({m.id: m for m in self.media})
        self._refresh_media_tree()
        self._refresh_segments()
        self._refresh_cues()
        self._refresh_error_log()
        self.project_label.setText(f"專案 {self.project_name}\n{self.db_path}")
        self.timeline_info.setText(
            f"總長度 {format_clock(self.timeline.total_duration())} "
            f"共 {len(self.timeline.clips())} 個片段")
        self.btn_undo.setEnabled(self.timeline.can_undo())
        self.btn_redo.setEnabled(self.timeline.can_redo())
        self._request_thumbnails(self.media)

    def closeEvent(self, event):  # noqa: N802
        try:
            self.save_project()
        except Exception:
            pass
        self._cancel_current_worker()
        self._pool.waitForDone(3000)
        super().closeEvent(event)


def create_main_window(db_path=None) -> MainWindow:
    return MainWindow(db_path=db_path)

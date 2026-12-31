"""深色專業剪輯軟體主題

平面深灰介面 無漸層 以細邊框與低彩度強調色區分層次
"""
from __future__ import annotations

COLORS = {
    "bg": "#1b1d21",
    "panel": "#23262c",
    "panel_alt": "#2a2e35",
    "surface": "#2f333b",
    "border": "#3a3f48",
    "border_soft": "#30343c",
    "text": "#e6e8eb",
    "muted": "#9aa1ab",
    "faint": "#6f7680",
    "accent": "#4c9aff",
    "accent_dark": "#2f6fb8",
    "keep": "#3d9970",
    "remove": "#c0504d",
    "review": "#c9a227",
    "playhead": "#e5484d",
    "clip": "#35506e",
    "clip_alt": "#3d4a5c",
}

STYLESHEET = """
* { font-family: "Microsoft JhengHei UI", "Noto Sans TC", "PingFang TC", sans-serif; font-size: 13px; }
QMainWindow, QDialog { background: #1b1d21; color: #e6e8eb; }
QWidget { color: #e6e8eb; }
QWidget#panel { background: #23262c; }
QWidget#previewPanel { background: #141518; }
QLabel { color: #e6e8eb; background: transparent; }
QLabel#muted { color: #9aa1ab; }
QLabel#title { font-size: 13px; font-weight: 600; color: #e6e8eb; }
QLabel#timecode { font-family: "Consolas", "DejaVu Sans Mono", monospace; font-size: 15px; color: #e6e8eb; }
QLabel#tcSource { font-family: "Consolas", monospace; color: #9ec5ff; }
QLabel#tcTimeline { font-family: "Consolas", monospace; color: #f0c674; }

QMenuBar { background: #23262c; color: #e6e8eb; border-bottom: 1px solid #3a3f48; }
QMenuBar::item { padding: 5px 10px; background: transparent; }
QMenuBar::item:selected { background: #2f333b; }
QMenu { background: #2a2e35; color: #e6e8eb; border: 1px solid #3a3f48; padding: 4px; }
QMenu::item { padding: 5px 24px 5px 12px; }
QMenu::item:selected { background: #35506e; }
QMenu::separator { height: 1px; background: #3a3f48; margin: 4px 8px; }

QToolBar { background: #23262c; border-bottom: 1px solid #3a3f48; spacing: 4px; padding: 4px; }
QToolBar QToolButton { background: transparent; border: 1px solid transparent; border-radius: 3px; padding: 5px 10px; color: #e6e8eb; }
QToolBar QToolButton:hover { background: #2f333b; border-color: #3a3f48; }
QToolBar QToolButton:pressed { background: #35506e; }
QToolBar QToolButton:disabled { color: #6f7680; }

QPushButton { background: #2f333b; color: #e6e8eb; border: 1px solid #3a3f48; border-radius: 3px; padding: 5px 12px; min-height: 18px; }
QPushButton:hover { background: #383d46; }
QPushButton:pressed { background: #35506e; }
QPushButton:disabled { color: #6f7680; background: #26292f; }
QPushButton#primary { background: #2f6fb8; border-color: #2f6fb8; color: #ffffff; }
QPushButton#primary:hover { background: #3a7fc9; }
QPushButton#danger { background: #4a2b2b; border-color: #6e3a38; }
QPushButton#danger:hover { background: #5a3432; }
QPushButton:checked { background: #35506e; border-color: #4c9aff; }

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit {
    background: #1e2025; color: #e6e8eb; border: 1px solid #3a3f48; border-radius: 3px; padding: 4px 6px;
    selection-background-color: #35506e;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color: #4c9aff; }
QComboBox::drop-down { border: none; width: 18px; }
QComboBox QAbstractItemView { background: #2a2e35; color: #e6e8eb; border: 1px solid #3a3f48; selection-background-color: #35506e; }
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button { background: #2f333b; border: none; width: 16px; }

QTreeWidget, QListWidget, QTableWidget {
    background: #1e2025; color: #e6e8eb; border: 1px solid #30343c; border-radius: 3px;
    alternate-background-color: #22252b; outline: none;
}
QTreeWidget::item, QListWidget::item { padding: 3px 4px; border-bottom: 1px solid #26292f; }
QTreeWidget::item:selected, QListWidget::item:selected, QTableWidget::item:selected { background: #35506e; color: #ffffff; }
QTreeWidget::item:hover, QListWidget::item:hover { background: #2a2e35; }
QHeaderView::section { background: #2a2e35; color: #9aa1ab; border: none; border-right: 1px solid #30343c; border-bottom: 1px solid #3a3f48; padding: 5px 6px; font-weight: 600; }
QTableWidget { gridline-color: #30343c; }
QTableCornerButton::section { background: #2a2e35; border: none; }

QTabWidget::pane { border: 1px solid #30343c; background: #23262c; top: -1px; }
QTabBar::tab { background: #1e2025; color: #9aa1ab; border: 1px solid #30343c; border-bottom: none; padding: 6px 16px; }
QTabBar::tab:selected { background: #23262c; color: #e6e8eb; border-top: 2px solid #4c9aff; }
QTabBar::tab:hover { color: #e6e8eb; }

QSplitter::handle { background: #30343c; }
QSplitter::handle:horizontal { width: 3px; }
QSplitter::handle:vertical { height: 3px; }
QSplitter::handle:hover { background: #4c9aff; }

QScrollBar:vertical { background: #1e2025; width: 12px; margin: 0; }
QScrollBar:horizontal { background: #1e2025; height: 12px; margin: 0; }
QScrollBar::handle:vertical, QScrollBar::handle:horizontal { background: #3a3f48; border-radius: 3px; min-height: 24px; min-width: 24px; }
QScrollBar::handle:hover { background: #4a505c; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

QSlider::groove:horizontal { height: 4px; background: #3a3f48; border-radius: 2px; }
QSlider::handle:horizontal { width: 12px; height: 12px; margin: -4px 0; background: #c8ccd2; border-radius: 6px; }
QSlider::handle:horizontal:hover { background: #ffffff; }
QSlider::sub-page:horizontal { background: #4c9aff; border-radius: 2px; }

QProgressBar { background: #1e2025; border: 1px solid #3a3f48; border-radius: 3px; text-align: center; color: #e6e8eb; height: 16px; }
QProgressBar::chunk { background: #2f6fb8; border-radius: 2px; }

QCheckBox, QRadioButton { color: #e6e8eb; spacing: 6px; background: transparent; }
QCheckBox::indicator { width: 15px; height: 15px; border: 1px solid #4a505c; border-radius: 2px; background: #1e2025; }
QCheckBox::indicator:checked { background: #2f6fb8; border-color: #4c9aff; }
QCheckBox::indicator:hover { border-color: #4c9aff; }

QGroupBox { border: 1px solid #30343c; border-radius: 3px; margin-top: 10px; padding: 10px 8px 8px 8px; background: #23262c; }
QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 4px; color: #9aa1ab; font-weight: 600; }

QStatusBar { background: #23262c; color: #9aa1ab; border-top: 1px solid #3a3f48; }
QStatusBar::item { border: none; }
QToolTip { background: #2f333b; color: #e6e8eb; border: 1px solid #4a505c; padding: 4px 8px; }
QVideoWidget { background: #000000; }
"""


def apply_theme(app) -> None:
    """套用深色主題到 QApplication"""
    try:
        from PySide6.QtGui import QColor, QPalette
        from PySide6.QtWidgets import QStyleFactory

        style = QStyleFactory.create("Fusion")
        if style is not None:
            app.setStyle(style)
        palette = QPalette()
        palette.setColor(QPalette.ColorRole.Window, QColor(COLORS["bg"]))
        palette.setColor(QPalette.ColorRole.WindowText, QColor(COLORS["text"]))
        palette.setColor(QPalette.ColorRole.Base, QColor("#1e2025"))
        palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#22252b"))
        palette.setColor(QPalette.ColorRole.Text, QColor(COLORS["text"]))
        palette.setColor(QPalette.ColorRole.Button, QColor(COLORS["surface"]))
        palette.setColor(QPalette.ColorRole.ButtonText, QColor(COLORS["text"]))
        palette.setColor(QPalette.ColorRole.Highlight, QColor("#35506e"))
        palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
        palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(COLORS["faint"]))
        app.setPalette(palette)
    except Exception:
        pass
    app.setStyleSheet(STYLESHEET)

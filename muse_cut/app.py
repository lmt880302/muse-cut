"""Muse Cut 應用程式入口"""
from __future__ import annotations

import sys


def main(argv=None) -> int:
    from PySide6.QtWidgets import QApplication

    from .gui.main_window import MainWindow
    from .gui.theme import apply_theme

    args = list(sys.argv if argv is None else argv)
    app = QApplication(args)
    app.setApplicationName("Muse Cut")
    app.setOrganizationName("Muse Cut")
    apply_theme(app)
    db_path = args[1] if len(args) > 1 else None
    window = MainWindow(db_path=db_path)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())

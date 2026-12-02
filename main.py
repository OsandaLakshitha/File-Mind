"""FileMind entry point."""
from __future__ import annotations

import sys

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from app.ui.theme import theme
from app.utils.config import APP_NAME, APP_VERSION, load_settings
from app.utils.logger import setup_logging


def main() -> int:
    log = setup_logging()
    log.info("Starting %s %s", APP_NAME, APP_VERSION)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setOrganizationName(APP_NAME)
    app.setStyle("Fusion")
    font = QFont()
    font.setFamilies(["Segoe UI Variable Text", "Segoe UI", "SF Pro Text", "Inter", "Helvetica Neue"])
    font.setPixelSize(13)
    app.setFont(font)

    settings = load_settings()
    theme().set_mode(settings.theme)

    from app.ui.main_window import MainWindow  # imported after QApplication exists
    from app.ui.state import AppState
    state = AppState()
    win = MainWindow(state)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

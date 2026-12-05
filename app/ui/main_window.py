"""Main window: sidebar, top bar, animated page stack."""
from __future__ import annotations

import logging
import os

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QMessageBox, QGraphicsOpacityEffect, QHBoxLayout, QLineEdit, QStackedWidget,
                               QVBoxLayout, QWidget, QMainWindow)

from app.core import dependencies
from app.ui import icons
from app.ui.components.page import Page
from app.ui.components.scan_strip import ScanStrip
from app.ui.components.sidebar import Sidebar
from app.ui.state import AppState
from app.ui.components.widgets import Button, label
from app.ui.pages.all_files import AllFilesPage
from app.ui.pages.analytics import AnalyticsPage
from app.ui.pages.categories import CategoriesPage
from app.ui.pages.duplicates import DuplicatesPage
from app.ui.pages.home import HomePage
from app.ui.pages.organizer import OrganizerPage
from app.ui.pages.search import SearchPage
from app.ui.pages.settings import SettingsPage
from app.ui.theme import apply_palette, build_qss, theme
from app.utils.config import get_settings, save_settings

log = logging.getLogger(__name__)

NAV_GROUPS = [
    ("Library", [("home", "Home", "home"), ("files", "All Files", "files"),
                 ("categories", "Categories", "grid"), ("search", "Smart Search", "search")]),
    ("Tools", [("duplicates", "Duplicates", "copy"), ("organizer", "Smart Organizer", "layers"),
               ("analytics", "Storage Analytics", "pie")]),
]
FOOTER = [("settings", "Settings", "sliders")]


class TopBar(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("topbar")
        self.setFixedHeight(52)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(32, 0, 20, 0)
        lay.setSpacing(10)
        self.crumb = label("")
        lay.addWidget(self.crumb, 1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search files   Ctrl+F")
        self.search.setFixedWidth(280)
        self._act = self.search.addAction(icons.icon("search", theme().c["text3"], 16), QLineEdit.LeadingPosition)
        lay.addWidget(self.search)
        self.theme_btn = Button("", "ghost")
        self.theme_btn.setFixedSize(34, 32)
        self.theme_btn.setToolTip("Toggle light / dark")
        lay.addWidget(self.theme_btn)
        theme().changed.connect(self.refresh_icons)
        self.refresh_icons()

    def refresh_icons(self) -> None:
        c = theme().c
        self._act.setIcon(icons.icon("search", c["text3"], 16))
        self.theme_btn.setIcon(icons.icon("sun" if theme().name == "dark" else "moon", c["text2"], 18))
        self.set_crumbs(self._parts if hasattr(self, "_parts") else [])

    def set_crumbs(self, parts: list[str]) -> None:
        self._parts = parts
        c = theme().c
        if len(parts) < 2:   # the page title already says where you are
            self.crumb.setText("")
            return
        sep = f' <span style="color:{c["text3"]}">&nbsp;›&nbsp;</span> '
        html = sep.join(
            f'<span style="color:{c["text"] if i == len(parts) - 1 else c["text2"]};font-weight:{600 if i == len(parts) - 1 else 500}">{p}</span>'
            for i, p in enumerate(parts))
        self.crumb.setText(html)


class MainWindow(QMainWindow):
    def __init__(self, state: AppState) -> None:
        super().__init__()
        self.state = state
        self.setWindowTitle("FileMind")
        self.setWindowIcon(icons.app_icon())
        self.resize(1320, 840)
        self.setMinimumSize(1080, 700)
        self.s = get_settings()

        root = QWidget()
        root.setObjectName("content")
        self.setCentralWidget(root)
        h = QHBoxLayout(root)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        self.sidebar = Sidebar(NAV_GROUPS, FOOTER)
        h.addWidget(self.sidebar)
        right = QVBoxLayout()
        right.setSpacing(0)
        self.topbar = TopBar()
        right.addWidget(self.topbar)
        self.scan_strip = ScanStrip(state)
        right.addWidget(self.scan_strip)
        self.stack = QStackedWidget()
        right.addWidget(self.stack, 1)
        h.addLayout(right, 1)

        self.pages: dict[str, Page] = {
            "home": HomePage(state), "files": AllFilesPage(state), "categories": CategoriesPage(state),
            "search": SearchPage(state), "duplicates": DuplicatesPage(state), "organizer": OrganizerPage(state),
            "analytics": AnalyticsPage(state), "settings": SettingsPage(self.set_theme_mode, state),
        }
        self._keys = list(self.pages)
        for key, page in self.pages.items():
            self.stack.addWidget(page)
            page.navigate.connect(self.go)
            page.crumbs_changed.connect(self._refresh_crumbs)

        self.sidebar.selected.connect(self.go)
        self.topbar.search.returnPressed.connect(self._global_search)
        self.topbar.theme_btn.clicked.connect(self._toggle_theme)
        theme().changed.connect(self._apply_theme)
        state.data_changed.connect(self._refresh_pages)
        state.task_finished.connect(self._report_failures)

        for i, key in enumerate(self._keys[:8], 1):
            QShortcut(QKeySequence(f"Ctrl+{i}"), self, activated=lambda k=key: self.go(k))
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self._focus_search)

        self._apply_theme()
        start = self.s.last_page if self.s.startup_page == "last" and self.s.last_page in self.pages else "home"
        self.go(start, animate=False)
        lacking = dependencies.missing()
        if lacking:
            log.warning("Missing optional components: %s", ", ".join(c.pip_name for c in lacking))
            self.scan_strip.notify("info", "warning", "Some components are missing: "
                                   + ", ".join(c.pip_name for c in lacking) + ". Run  " + dependencies.install_hint(lacking)
                                   + "  then restart. Details in Settings → Application.", 30)

    # -- navigation --------------------------------------------------------
    def go(self, key: str, payload=None, animate: bool = True) -> None:
        if key not in self.pages:
            return
        page = self.pages[key]
        changed = self.stack.currentWidget() is not page
        self.stack.setCurrentWidget(page)
        self.sidebar.set_current(key, animate)
        self._refresh_crumbs()
        if hasattr(page, "on_show"):
            page.on_show()
        if key == "files" and payload is not None:
            page.focus_file(payload)
        if changed and animate:
            self._fade(page)
        self.s.last_page = key
        save_settings()

    def _fade(self, w: QWidget) -> None:
        eff = QGraphicsOpacityEffect(w)
        w.setGraphicsEffect(eff)
        a = QPropertyAnimation(eff, b"opacity", w)
        a.setDuration(180)
        a.setStartValue(0.0)
        a.setEndValue(1.0)
        a.setEasingCurve(QEasingCurve.OutCubic)
        a.finished.connect(lambda: w.setGraphicsEffect(None))
        a.start(QPropertyAnimation.DeleteWhenStopped)
        self._anim = a

    def _report_failures(self, kind: str, result) -> None:
        """One place that tells the user which files an operation could not handle, and why."""
        failed = getattr(result, "failed", None)
        if not failed:
            return
        lines = "\n".join(f"• {os.path.basename(str(p))}: {why}" for p, why in failed[:8])
        more = f"\n…and {len(failed) - 8} more." if len(failed) > 8 else ""
        QMessageBox.warning(self, "Some files were not changed",
                            f"{len(failed)} file{'s' if len(failed) != 1 else ''} could not be handled and "
                            f"{'were' if len(failed) != 1 else 'was'} left exactly as {'they were' if len(failed) != 1 else 'it was'}:"
                            f"\n\n{lines}{more}")

    def _refresh_pages(self) -> None:
        for page in self.pages.values():
            if hasattr(page, "refresh"):
                page.refresh()
        self._refresh_crumbs()

    def _refresh_crumbs(self) -> None:
        page = self.stack.currentWidget()
        if isinstance(page, Page):
            self.topbar.set_crumbs(page.crumbs())

    def _focus_search(self) -> None:
        self.topbar.search.setFocus()
        self.topbar.search.selectAll()

    def _global_search(self) -> None:
        q = self.topbar.search.text().strip()
        self.go("search")
        self.pages["search"].set_query(q)

    # -- theming -----------------------------------------------------------
    def set_theme_mode(self, mode: str) -> None:
        theme().set_mode(mode)

    def _toggle_theme(self) -> None:
        mode = "light" if theme().name == "dark" else "dark"
        self.s.theme = mode
        save_settings()
        self.pages["settings"].sync_theme_control()
        theme().set_mode(mode)

    def _apply_theme(self) -> None:
        app = QApplication.instance()
        apply_palette(app)
        app.setStyleSheet(build_qss())

    def closeEvent(self, e) -> None:  # noqa: N802
        self.state.shutdown()
        save_settings()
        super().closeEvent(e)

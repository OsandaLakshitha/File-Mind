from __future__ import annotations

import html
from datetime import datetime, timedelta

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QScrollArea, QVBoxLayout, QWidget

from app.core import dependencies
from app.core.categorizer import Category
from app.core.extractors import INDEXABLE_EXTS
from app.database.models import FileFilter
from app.ui import icons
from app.ui.components.page import Page
from app.ui.components.widgets import Button, Card, EmptyState, ListRow, Switch, clear_layout, label
from app.ui.state import AppState
from app.ui.theme import CATEGORY_COLORS, theme
from app.utils.config import get_settings
from app.utils.helpers import format_size, relative_time

SIZES = [("Any size", None), ("Under 1 MB", (0, 1 << 20)), ("1 – 100 MB", (1 << 20, 100 << 20)),
         ("100 MB – 1 GB", (100 << 20, 1 << 30)), ("Over 1 GB", (1 << 30, None))]
DATES = [("Any time", None), ("Past 24 hours", 1), ("Past 7 days", 7), ("Past 30 days", 30), ("Past year", 365)]


class SearchPage(Page):
    MAX = 60

    def __init__(self, state: AppState) -> None:
        super().__init__("Smart Search", "Search by name, extension, category, size and date.", scroll=False)
        self.state, self.db = state, state.db
        self.query = QLineEdit()
        self.query.setProperty("large", True)
        self.query.setPlaceholderText("Search files — try “invoice”, “.pdf” or “report”")
        self.query.setClearButtonEnabled(True)
        self._act = self.query.addAction(icons.icon("search", theme().c["text3"], 18), QLineEdit.LeadingPosition)
        theme().changed.connect(lambda: self._act.setIcon(icons.icon("search", theme().c["text3"], 18)))
        self.body.addWidget(self.query)

        f = QHBoxLayout()
        f.setSpacing(10)
        self.cat = QComboBox()
        self.cat.addItem("Any category", None)
        for c in Category:
            self.cat.addItem(c.label, c)
        self.size = QComboBox()
        for t, v in SIZES:
            self.size.addItem(t, v)
        self.date = QComboBox()
        for t, v in DATES:
            self.date.addItem(t, v)
        for w in (self.cat, self.size, self.date):
            w.setMinimumWidth(150)
            f.addWidget(w)
        f.addStretch(1)
        self.content_sw = Switch(False)
        self.content_sw.setEnabled(state.db.fts_available)
        if not state.db.fts_available:
            self.content_sw.setToolTip("This SQLite build lacks FTS5, so content search is unavailable")
        f.addWidget(label("Search inside documents", "caption"))
        f.addWidget(self.content_sw)
        self.body.addLayout(f)
        status = QHBoxLayout()
        status.setSpacing(10)
        self.count = label("", "caption")
        status.addWidget(self.count, 1)
        self.index_status = label("", "faint")
        status.addWidget(self.index_status)
        self.update_btn = Button("Update Index", "ghost")
        self.update_btn.clicked.connect(lambda: state.start_indexing())
        status.addWidget(self.update_btn)
        self.body.addLayout(status)
        state.busy_changed.connect(lambda busy: self.update_btn.setEnabled(not busy))

        self.card = Card(10)
        self.results = QVBoxLayout()
        self.results.setSpacing(0)
        host = QWidget()
        host.setLayout(self.results)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QScrollArea.NoFrame)
        area.setWidget(host)
        self.card.lay.addWidget(area)
        self.body.addWidget(self.card, 1)

        self._timer = QTimer(self, singleShot=True, interval=160)
        self._timer.timeout.connect(self.run)
        self.query.textChanged.connect(lambda _: self._timer.start())
        for w in (self.cat, self.size, self.date):
            w.currentIndexChanged.connect(lambda _: self._timer.start())
        self.content_sw.toggled.connect(self._mode_changed)
        self.run()

    def _mode_changed(self, on: bool) -> None:
        self.query.setPlaceholderText("Search inside PDF, DOCX and text files — try “lease agreement”" if on else
                                      "Search files — try “invoice”, “.pdf” or “report”")
        self.run()

    @staticmethod
    def _snippet_html(snip: str) -> str:
        safe = html.escape(snip.replace("\n", " "))
        c = theme().c["text"]
        return safe.replace("\x02", f'<b style="color:{c}">').replace("\x03", "</b>")

    def _update_index_status(self) -> None:
        if not self.db.fts_available:
            self.index_status.setText("")
            self.update_btn.hide()
            return
        mx = get_settings().max_index_size_mb << 20
        eligible, indexed = self.db.content_stats(INDEXABLE_EXTS, mx)
        pending = self.db.content_candidate_count(INDEXABLE_EXTS, mx)
        text = f"{indexed:,} of {eligible:,} documents searchable" + (f"  ·  {pending:,} waiting" if pending else "")
        waiting = self.db.missing_dep_counts()
        if waiting:
            lacking = [c for c in dependencies.COMPONENTS if c.import_name in waiting]
            text += (f"  ·  {sum(waiting.values()):,} need {', '.join(c.pip_name for c in lacking)} "
                     f"({dependencies.install_hint(lacking)})")
        self.index_status.setText(text)
        self.update_btn.setVisible(pending > 0 or any(c.available for c in dependencies.COMPONENTS if c.import_name in waiting))

    def set_query(self, text: str) -> None:
        self.query.setText(text)
        self.query.setFocus()
        self._timer.stop()
        self.run()

    def refresh(self) -> None:
        self.run()

    def run(self) -> None:
        text = self.query.text().strip()
        cat, size, days = self.cat.currentData(), self.size.currentData(), self.date.currentData()
        clear_layout(self.results)
        self._update_index_status()
        if self.db.stats()["count"] == 0:
            self.count.setText("")
            self.results.addWidget(EmptyState("search", "Nothing to search yet", "Scan a folder first, then search it here.",
                                              "Scan a Folder", lambda: self.state.choose_and_scan(self)))
            return
        content = self.content_sw.isChecked()
        if content:
            self._run_content(text, cat, size, days)
            return
        if not text and not cat and not size and not days:
            self.count.setText("")
            self.results.addWidget(EmptyState("search", "Search your files",
                                              "Type a name or an extension such as .pdf, or use the filters above."))
            return
        flt = self._filter(text, cat, size, days)
        total, _ = self.db.count(flt)
        hits = self.db.query_files(flt, "modified", True, self.MAX)
        self.count.setText(f"{total:,} result{'s' if total != 1 else ''}"
                           + (f" · showing the {self.MAX} most recent" if total > self.MAX else ""))
        if not hits:
            self.results.addWidget(EmptyState("search", "No matches", "Try a shorter name or loosen the filters."))
            return
        for f in hits:
            r = ListRow(icons.CATEGORY_ICON[f.category], CATEGORY_COLORS[f.category.value], f.name, f.folder,
                        f"{format_size(f.size)}  ·  {relative_time(f.modified)}")
            r.clicked.connect(lambda fid=f.id: self.navigate.emit("files", fid))
            self.results.addWidget(r)
        self.results.addStretch(1)

    @staticmethod
    def _filter(text, cat, size, days) -> FileFilter:
        return FileFilter(text=text, category=cat, size_min=size[0] if size else None,
                          size_max=size[1] if size else None,
                          modified_since=(datetime.now() - timedelta(days=days)).timestamp() if days else None)

    def _run_content(self, text: str, cat, size, days) -> None:
        if not text:
            self.count.setText("")
            self.results.addWidget(EmptyState("file-text", "Search inside documents",
                                              "Type words to find them inside indexed PDF, DOCX and text files."))
            return
        hits, total = self.db.search_content(text, self._filter("", cat, size, days), self.MAX)
        self.count.setText(f"{total:,} document{'s' if total != 1 else ''} match"
                           + (f" · showing the best {self.MAX}" if total > self.MAX else ""))
        if not hits:
            self.results.addWidget(EmptyState("search", "No documents match",
                                              "Only indexed documents are searched. Try different words, or update the index."))
            return
        for f, snip in hits:
            r = ListRow(icons.CATEGORY_ICON[f.category], CATEGORY_COLORS[f.category.value], f.name, f.folder,
                        format_size(f.size), snippet_html=self._snippet_html(snip))
            r.clicked.connect(lambda fid=f.id: self.navigate.emit("files", fid))
            self.results.addWidget(r)
        self.results.addStretch(1)

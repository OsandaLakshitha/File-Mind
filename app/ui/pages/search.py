from __future__ import annotations

from datetime import timedelta

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QScrollArea, QVBoxLayout, QWidget

from app.core.categorizer import Category
from app.ui import icons
from app.ui.components.page import Page
from app.ui.components.widgets import (Card, EmptyState, ListRow, Switch, clear_layout, label)
from app.ui.theme import CATEGORY_COLORS, qcolor, theme
from app.utils import sample_data as sd
from app.utils.helpers import format_size, relative_time

SIZES = [("Any size", None), ("Under 1 MB", (0, 1 << 20)), ("1 – 100 MB", (1 << 20, 100 << 20)),
         ("100 MB – 1 GB", (100 << 20, 1 << 30)), ("Over 1 GB", (1 << 30, 1 << 62))]
DATES = [("Any time", None), ("Past 24 hours", 1), ("Past 7 days", 7), ("Past 30 days", 30), ("Past year", 365)]


class SearchPage(Page):
    MAX = 60

    def __init__(self) -> None:
        super().__init__("Smart Search", "Search by name, extension, category, size and date.", scroll=False)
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
        sw = Switch(False)
        sw.setEnabled(False)
        sw.setToolTip("Not implemented yet — document content search arrives in Phase 3")
        f.addWidget(label("Search inside documents", "caption"))
        f.addWidget(sw)
        self.body.addLayout(f)
        self.count = label("", "caption")
        self.body.addWidget(self.count)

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

        self._timer = QTimer(self, singleShot=True, interval=140)
        self._timer.timeout.connect(self.run)
        self.query.textChanged.connect(lambda _: self._timer.start())
        for w in (self.cat, self.size, self.date):
            w.currentIndexChanged.connect(lambda _: self._timer.start())
        self.run()

    def set_query(self, text: str) -> None:
        self.query.setText(text)
        self.query.setFocus()

    def run(self) -> None:
        text = self.query.text().strip().lower()
        cat, size, days = self.cat.currentData(), self.size.currentData(), self.date.currentData()
        clear_layout(self.results)
        if not text and not cat and not size and not days:
            self.count.setText("")
            self.results.addWidget(EmptyState("search", "Search your files",
                                              "Type a name or an extension such as .pdf, or use the filters above."))
            return
        tokens = text.split()
        cutoff = sd.NOW - timedelta(days=days) if days else None
        hits = []
        for f in sd.FILES:
            if cat and f.category != cat:
                continue
            if size and not (size[0] <= f.size < size[1]):
                continue
            if cutoff and f.modified < cutoff:
                continue
            n = f.name.lower()
            if all((t[1:] == f.ext) if t.startswith(".") else (t in n) for t in tokens):
                hits.append(f)
        hits.sort(key=lambda f: f.modified, reverse=True)
        self.count.setText(f"{len(hits):,} result{'s' if len(hits) != 1 else ''}"
                           + (f" · showing the {self.MAX} most recent" if len(hits) > self.MAX else ""))
        if not hits:
            self.results.addWidget(EmptyState("search", "No matches", "Try a shorter name or loosen the filters."))
            return
        for f in hits[: self.MAX]:
            r = ListRow(icons.CATEGORY_ICON[f.category], CATEGORY_COLORS[f.category.value], f.name, f.folder,
                        f"{format_size(f.size)}  ·  {relative_time(f.modified)}")
            r.clicked.connect(lambda fid=f.id: self.navigate.emit("files", fid))
            self.results.addWidget(r)
        self.results.addStretch(1)

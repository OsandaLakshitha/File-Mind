from __future__ import annotations

import ntpath

from PySide6.QtWidgets import QGridLayout, QVBoxLayout, QWidget

from app.core.categorizer import Category
from app.ui import icons
from app.ui.components.charts import HBarChart, LineChart
from app.ui.components.empty import no_data_card
from app.ui.components.page import Page
from app.ui.components.scan_strip import make_scan_button
from app.ui.components.widgets import Card, ListRow, StatTile, clear_layout, label
from app.ui.state import AppState
from app.ui.theme import CATEGORY_COLORS, theme
from app.utils.helpers import format_size


def short_folder(path: str) -> str:
    parts = [p for p in path.replace("/", "\\").split("\\") if p]
    return "\\".join(parts[-2:]) if len(parts) > 1 else (parts[0] if parts else path)


class AnalyticsPage(Page):
    def __init__(self, state: AppState) -> None:
        super().__init__("Storage Analytics", "Where your space goes, and how it has changed.",
                         actions=[make_scan_button(state)])
        self.state, self.db = state, state.db
        host = QWidget()
        self.content = QVBoxLayout(host)
        self.content.setContentsMargins(0, 0, 0, 0)
        self.content.setSpacing(16)
        self.body.addWidget(host)
        self.body.addStretch(1)
        self.refresh()

    def refresh(self) -> None:
        clear_layout(self.content)
        st = self.db.stats()
        if st["count"] == 0:
            self.content.addWidget(no_data_card(self.state))
            return
        totals = self.db.category_totals()
        biggest = self.db.largest(1)[0]
        top_cat = max(Category, key=lambda c: totals[c][1])
        g = QGridLayout()
        g.setSpacing(14)
        for i, (t, v, c) in enumerate((("Total indexed storage", format_size(st["size"]), f"{st['count']:,} files"),
                                       ("Largest category", top_cat.label, format_size(totals[top_cat][1])),
                                       ("Largest file", format_size(biggest.size), biggest.name))):
            g.addWidget(StatTile(t, v, c), 0, i)

        card = Card()
        card.lay.addWidget(label("Storage by category", "section"))
        bars = HBarChart()
        bars.set_rows([(c.label, totals[c][1], CATEGORY_COLORS[c.value], format_size(totals[c][1]))
                       for c in sorted(Category, key=lambda c: -totals[c][1])])
        card.lay.addWidget(bars)
        g.addWidget(card, 1, 0, 1, 2)

        card2 = Card()
        card2.lay.addWidget(label("Largest folders", "section"))
        fb = HBarChart()
        fb.set_rows([(short_folder(f), s, theme().c["accent"], format_size(s)) for f, s in self.db.folder_totals(7)])
        card2.lay.addWidget(fb)
        g.addWidget(card2, 1, 2)

        card3 = Card()
        card3.lay.addWidget(label("Storage over time", "section"))
        trend = self.db.trend()
        if len(trend) >= 2:
            line = LineChart()
            line.set_points([(d.strftime("%d %b"), v) for d, v in trend])
            card3.lay.addWidget(line)
        else:
            card3.lay.addWidget(label("Your history builds up with each scan. Scan again later (or after adding "
                                      "files) to see how your storage changes.", "caption", wrap=True))
        g.addWidget(card3, 2, 0, 1, 3)

        card4 = Card(12)
        card4.lay.setSpacing(0)
        t = label("Largest files", "section")
        t.setContentsMargins(8, 8, 0, 4)
        card4.lay.addWidget(t)
        for f in self.db.largest(8):
            r = ListRow(icons.CATEGORY_ICON[f.category], CATEGORY_COLORS[f.category.value], f.name, f.folder,
                        format_size(f.size))
            r.clicked.connect(lambda fid=f.id: self.navigate.emit("files", fid))
            card4.lay.addWidget(r)
        g.addWidget(card4, 3, 0, 1, 3)
        for c in range(3):
            g.setColumnStretch(c, 1)
        self.content.addLayout(g)

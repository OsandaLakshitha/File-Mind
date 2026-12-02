from __future__ import annotations

from datetime import datetime

from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QVBoxLayout

from app.core.categorizer import Category
from app.core.storage_analyzer import category_totals
from app.ui import icons
from app.ui.components.charts import DonutChart
from app.ui.components.page import Page
from app.ui.components.widgets import Button, Card, ListRow, Notice, StatTile, label
from app.ui.theme import CATEGORY_COLORS, theme
from app.utils import sample_data as sd
from app.utils.helpers import format_size, relative_time


class HomePage(Page):
    def __init__(self) -> None:
        h = datetime.now().hour
        greet = "Good morning" if h < 12 else "Good afternoon" if h < 18 else "Good evening"
        super().__init__("Home", f"{greet}. Here’s an overview of your files.",
                         actions=[Button("Scan Folder", "primary", "refresh").unavailable("Phase 2")])
        self.body.addWidget(Notice("Showing sample data. Real scanning and indexing arrive in Phase 2."))

        files = sd.FILES
        totals = category_totals(files)
        groups = sd.duplicate_groups()
        stats = QHBoxLayout()
        stats.setSpacing(14)
        for title, val, cap in (
            ("Indexed files", f"{len(files):,}", f"across {len({f.folder for f in files})} folders"),
            ("Storage used", format_size(sum(f.size for f in files)), "by indexed files"),
            ("Duplicates", f"{sum(len(g.files) - 1 for g in groups)}", f"{format_size(sum(g.recoverable for g in groups))} recoverable"),
            ("Last scan", relative_time(sd.ACTIVITY[0][2]), "Downloads folder"),
        ):
            t = StatTile(title, val, cap)
            stats.addWidget(t, 1)
        self.body.addLayout(stats)

        mid = QGridLayout()
        mid.setHorizontalSpacing(14)
        mid.setColumnStretch(0, 5)
        mid.setColumnStretch(1, 4)

        # storage by category
        card = Card()
        card.lay.addWidget(label("Storage by category", "section"))
        row = QHBoxLayout()
        row.setSpacing(24)
        donut = DonutChart()
        donut.setFixedSize(210, 210)
        total = sum(s for _, s in totals.values())
        donut.set_data([(c.label, totals[c][1], CATEGORY_COLORS[c.value]) for c in Category],
                       format_size(total), "total")
        row.addWidget(donut)
        legend = QVBoxLayout()
        legend.setSpacing(6)
        for c in sorted(Category, key=lambda c: -totals[c][1]):
            r = QHBoxLayout()
            r.setSpacing(10)
            sw = label("")
            sw.setFixedSize(9, 9)
            sw.setStyleSheet(f"background:{CATEGORY_COLORS[c.value]};border-radius:4px;")
            r.addWidget(sw)
            r.addWidget(label(c.label), 1)
            r.addWidget(label(format_size(totals[c][1]), "caption"))
            legend.addLayout(r)
        row.addLayout(legend, 1)
        card.lay.addLayout(row)
        mid.addWidget(card, 0, 0)

        # recently modified
        rc = Card(12)
        t = label("Recently modified", "section")
        t.setContentsMargins(8, 8, 0, 4)
        rc.lay.addWidget(t)
        rc.lay.setSpacing(0)
        for f in sorted(files, key=lambda f: f.modified, reverse=True)[:6]:
            r = ListRow(icons.CATEGORY_ICON[f.category], CATEGORY_COLORS[f.category.value], f.name,
                        f.folder, relative_time(f.modified))
            r.clicked.connect(lambda fid=f.id: self.navigate.emit("files", fid))
            rc.lay.addWidget(r)
        mid.addWidget(rc, 0, 1)
        self.body.addLayout(mid)

        # activity
        ac = Card(12)
        t = label("Recent activity", "section")
        t.setContentsMargins(8, 8, 0, 4)
        ac.lay.addWidget(t)
        ac.lay.setSpacing(0)
        for ic, text, when in sd.ACTIVITY:
            ac.lay.addWidget(ListRow(ic, theme().c["accent"], text, "", relative_time(when), clickable=False))
        self.body.addWidget(ac)
        self.body.addStretch(1)

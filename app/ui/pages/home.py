from __future__ import annotations

import ntpath
from datetime import datetime

from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QVBoxLayout, QWidget

from app.core.categorizer import Category
from app.ui import icons
from app.ui.components.charts import DonutChart
from app.ui.components.empty import no_data_card
from app.ui.components.page import Page
from app.ui.components.scan_strip import make_scan_button
from app.ui.components.widgets import Card, ListRow, StatTile, clear_layout, label
from app.ui.state import AppState
from app.ui.theme import CATEGORY_COLORS, theme
from app.utils.helpers import format_size, relative_time

STATUS_TEXT = {"completed": "Scanned", "cancelled": "Cancelled scan of", "failed": "Failed scan of",
               "interrupted": "Interrupted scan of"}


class HomePage(Page):
    def __init__(self, state: AppState) -> None:
        h = datetime.now().hour
        greet = "Good morning" if h < 12 else "Good afternoon" if h < 18 else "Good evening"
        super().__init__("Home", f"{greet}. Here’s an overview of your files.", actions=[make_scan_button(state)])
        self.state, self.db = state, state.db
        host = QWidget()
        self.content = QVBoxLayout(host)
        self.content.setContentsMargins(0, 0, 0, 0)
        self.content.setSpacing(16)
        self.body.addWidget(host)
        self.body.addStretch(1)
        self.refresh()

    def _dup_tile(self) -> tuple[str, str, str]:
        d = self.db.duplicate_summary()
        if d["hashed"] == 0:
            return "Duplicates", "—", "Run Find Duplicates to check"
        return "Duplicates", f"{d['redundant']:,}", f"{format_size(d['recoverable'])} recoverable"

    def refresh(self) -> None:
        clear_layout(self.content)
        st = self.db.stats()
        if st["count"] == 0:
            self.content.addWidget(no_data_card(self.state))
            return
        scans = [s for s in self.db.recent_scans(8) if s.status == "completed"]
        last = scans[0] if scans else None

        stats = QHBoxLayout()
        stats.setSpacing(14)
        for title, val, cap in (
            ("Indexed files", f"{st['count']:,}", f"across {st['folders']:,} folder{'s' if st['folders'] != 1 else ''}"),
            ("Storage used", format_size(st["size"]), "by indexed files"),
            self._dup_tile(),
            ("Last scan", relative_time(last.finished or last.started) if last else "—",
             (ntpath.basename(last.root.rstrip("\\/")) or last.root) if last else ""),
        ):
            stats.addWidget(StatTile(title, val, cap), 1)
        self.content.addLayout(stats)

        totals = self.db.category_totals()
        mid = QGridLayout()
        mid.setHorizontalSpacing(14)
        mid.setColumnStretch(0, 5)
        mid.setColumnStretch(1, 4)
        card = Card()
        card.lay.addWidget(label("Storage by category", "section"))
        row = QHBoxLayout()
        row.setSpacing(24)
        donut = DonutChart()
        donut.setFixedSize(210, 210)
        donut.set_data([(c.label, totals[c][1], CATEGORY_COLORS[c.value]) for c in Category],
                       format_size(st["size"]), "total")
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
            r.addWidget(label(f"{totals[c][0]:,}  ·  {format_size(totals[c][1])}", "caption"))
            legend.addLayout(r)
        row.addLayout(legend, 1)
        card.lay.addLayout(row)
        mid.addWidget(card, 0, 0)

        rc = Card(12)
        rc.lay.setSpacing(0)
        t = label("Recently modified", "section")
        t.setContentsMargins(8, 8, 0, 4)
        rc.lay.addWidget(t)
        for f in self.db.recent(6):
            r = ListRow(icons.CATEGORY_ICON[f.category], CATEGORY_COLORS[f.category.value], f.name, f.folder,
                        relative_time(f.modified))
            r.clicked.connect(lambda fid=f.id: self.navigate.emit("files", fid))
            rc.lay.addWidget(r)
        mid.addWidget(rc, 0, 1)
        self.content.addLayout(mid)

        ac = Card(12)
        ac.lay.setSpacing(0)
        t = label("Recent activity", "section")
        t.setContentsMargins(8, 8, 0, 4)
        ac.lay.addWidget(t)
        for s in self.db.recent_scans(5):
            when = s.finished or s.started
            detail = f"{s.files_seen:,} files · {s.added:,} new · {s.updated:,} updated · {s.removed:,} removed"
            ac.lay.addWidget(ListRow("refresh" if s.status == "completed" else "info", theme().c["accent"],
                                     f"{STATUS_TEXT.get(s.status, 'Scanned')} {s.root}", detail,
                                     relative_time(when), clickable=False))
        self.content.addWidget(ac)

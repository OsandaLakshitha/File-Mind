from __future__ import annotations

from PySide6.QtWidgets import QGridLayout

from app.core.categorizer import Category
from app.core.storage_analyzer import category_totals, folder_totals
from app.ui import icons
from app.ui.components.charts import HBarChart, LineChart
from app.ui.components.page import Page
from app.ui.components.widgets import Card, ListRow, Notice, StatTile, label
from app.ui.theme import CATEGORY_COLORS, theme
from app.utils import sample_data as sd
from app.utils.helpers import format_size


class AnalyticsPage(Page):
    def __init__(self) -> None:
        super().__init__("Storage Analytics", "Where your space goes, and how it has changed.")
        self.body.addWidget(Notice("Showing sample data. Trends are built from scan history once scanning arrives in Phase 2."))
        files = sd.FILES
        totals = category_totals(files)

        g = QGridLayout()
        g.setSpacing(14)
        for i, (t, v, c) in enumerate((("Total indexed storage", format_size(sum(f.size for f in files)), f"{len(files):,} files"),
                                       ("Largest category", max(Category, key=lambda c: totals[c][1]).label,
                                        format_size(max(s for _, s in totals.values()))),
                                       ("Largest file", format_size(max(f.size for f in files)),
                                        max(files, key=lambda f: f.size).name))):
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
        fb.set_rows([(f.replace("C:\\Users\\Alex\\", ""), s, theme().c["accent"], format_size(s))
                     for f, s in folder_totals(files, 7)])
        card2.lay.addWidget(fb)
        g.addWidget(card2, 1, 2)

        card3 = Card()
        card3.lay.addWidget(label("Storage over time", "section"))
        line = LineChart()
        line.set_points(sd.trend())
        card3.lay.addWidget(line)
        g.addWidget(card3, 2, 0, 1, 3)

        card4 = Card(12)
        card4.lay.setSpacing(0)
        t = label("Largest files", "section")
        t.setContentsMargins(8, 8, 0, 4)
        card4.lay.addWidget(t)
        for f in sorted(files, key=lambda f: -f.size)[:8]:
            r = ListRow(icons.CATEGORY_ICON[f.category], CATEGORY_COLORS[f.category.value], f.name, f.folder,
                        format_size(f.size))
            r.clicked.connect(lambda fid=f.id: self.navigate.emit("files", fid))
            card4.lay.addWidget(r)
        g.addWidget(card4, 3, 0, 1, 3)
        for c in range(3):
            g.setColumnStretch(c, 1)
        self.body.addLayout(g)
        self.body.addStretch(1)

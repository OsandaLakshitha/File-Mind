from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QVBoxLayout

from app.core.categorizer import Category
from app.core.storage_analyzer import category_totals
from app.ui import icons
from app.ui.components.page import Page
from app.ui.components.widgets import Card, ListRow, TintedIcon, label, repolish, clear_layout
from app.ui.theme import CATEGORY_COLORS
from app.utils import sample_data as sd
from app.utils.helpers import format_size, relative_time


class CategoryTile(QFrame):
    def __init__(self, cat: Category, count: int, size: int, on_click) -> None:
        super().__init__()
        self.cat, self._on_click = cat, on_click
        self.setObjectName("tile")
        self.setCursor(Qt.PointingHandCursor)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)
        lay.addWidget(TintedIcon(icons.CATEGORY_ICON[cat], CATEGORY_COLORS[cat.value], 36), 0, Qt.AlignLeft)
        lay.addWidget(label(cat.label, "rowTitle"))
        lay.addWidget(label(f"{count:,} files · {format_size(size)}", "caption"))

    def set_selected(self, on: bool) -> None:
        self.setProperty("selected", on)
        repolish(self)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton:
            self._on_click(self.cat)


class CategoriesPage(Page):
    def __init__(self) -> None:
        super().__init__("Categories", "Files grouped by type. Add extensions anytime — the rules are extensible.")
        self.current = Category.DOCUMENTS
        totals = category_totals(sd.FILES)
        grid = QGridLayout()
        grid.setSpacing(14)
        self.tiles: dict[Category, CategoryTile] = {}
        for i, c in enumerate(Category):
            t = CategoryTile(c, *totals[c], self.select)
            self.tiles[c] = t
            grid.addWidget(t, i // 4, i % 4)
        for col in range(4):
            grid.setColumnStretch(col, 1)
        self.body.addLayout(grid)

        row = QHBoxLayout()
        row.setSpacing(14)
        self.largest, self.recent = Card(12), Card(12)
        for card, title in ((self.largest, "Largest files"), (self.recent, "Recently added")):
            card.lay.setSpacing(0)
            t = label(title, "section")
            t.setContentsMargins(8, 8, 0, 4)
            card.lay.addWidget(t)
            row.addWidget(card, 1)
        self.body.addLayout(row)
        self.body.addStretch(1)
        self.select(Category.DOCUMENTS)

    def crumbs(self) -> list[str]:
        return ["Categories", self.current.label]

    def select(self, cat: Category) -> None:
        self.current = cat
        for c, t in self.tiles.items():
            t.set_selected(c == cat)
        files = [f for f in sd.FILES if f.category == cat]
        for card, items, trailing in (
            (self.largest, sorted(files, key=lambda f: -f.size)[:6], lambda f: format_size(f.size)),
            (self.recent, sorted(files, key=lambda f: f.created, reverse=True)[:6], lambda f: relative_time(f.created)),
        ):
            while card.lay.count() > 1:
                it = card.lay.takeAt(1)
                if it.widget():
                    it.widget().deleteLater()
            for f in items:
                r = ListRow(icons.CATEGORY_ICON[cat], CATEGORY_COLORS[cat.value], f.name, f.folder, trailing(f))
                r.clicked.connect(lambda fid=f.id: self.navigate.emit("files", fid))
                card.lay.addWidget(r)
        self.crumbs_changed.emit()

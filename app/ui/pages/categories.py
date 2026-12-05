from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QVBoxLayout, QWidget

from app.core.categorizer import Category
from app.ui import icons
from app.ui.components.empty import no_data_card
from app.ui.components.page import Page
from app.ui.components.scan_strip import make_scan_button
from app.ui.components.widgets import Card, ListRow, TintedIcon, clear_layout, label, repolish
from app.ui.state import AppState
from app.ui.theme import CATEGORY_COLORS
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
    def __init__(self, state: AppState) -> None:
        super().__init__("Categories", "Files grouped by type. Rules are extensible in app/core/categorizer.py.",
                         actions=[make_scan_button(state)])
        self.state, self.db = state, state.db
        self.current = Category.DOCUMENTS
        self.tiles: dict[Category, CategoryTile] = {}
        host = QWidget()
        self.content = QVBoxLayout(host)
        self.content.setContentsMargins(0, 0, 0, 0)
        self.content.setSpacing(16)
        self.body.addWidget(host)
        self.body.addStretch(1)
        self.refresh()

    def crumbs(self) -> list[str]:
        return ["Categories", self.current.label] if self.tiles else ["Categories"]

    def refresh(self) -> None:
        clear_layout(self.content)
        self.tiles = {}
        totals = self.db.category_totals()
        if sum(n for n, _ in totals.values()) == 0:
            self.content.addWidget(no_data_card(self.state))
            self.crumbs_changed.emit()
            return
        grid = QGridLayout()
        grid.setSpacing(14)
        for i, c in enumerate(Category):
            t = CategoryTile(c, *totals[c], self.select)
            self.tiles[c] = t
            grid.addWidget(t, i // 4, i % 4)
        for col in range(4):
            grid.setColumnStretch(col, 1)
        self.content.addLayout(grid)
        row = QHBoxLayout()
        row.setSpacing(14)
        self.largest, self.recent = Card(12), Card(12)
        for card, title in ((self.largest, "Largest files"), (self.recent, "Recently added")):
            card.lay.setSpacing(0)
            t = label(title, "section")
            t.setContentsMargins(8, 8, 0, 4)
            card.lay.addWidget(t)
            row.addWidget(card, 1)
        self.content.addLayout(row)
        self.select(self.current)

    def select(self, cat: Category) -> None:
        self.current = cat
        for c, t in self.tiles.items():
            t.set_selected(c == cat)
        for card, items, trailing in (
            (self.largest, self.db.largest(6, cat), lambda f: format_size(f.size)),
            (self.recent, self.db.recent(6, "created", cat), lambda f: relative_time(f.created)),
        ):
            while card.lay.count() > 1:
                w = card.lay.takeAt(1).widget()          # fetch once: after setParent(None) widget() returns None
                if w is not None:
                    w.hide()
                    w.setParent(None)
                    w.deleteLater()
            if not items:
                card.lay.addWidget(label(f"No {cat.label.lower()} files indexed.", "caption"))
            for f in items:
                r = ListRow(icons.CATEGORY_ICON[cat], CATEGORY_COLORS[cat.value], f.name, f.folder, trailing(f))
                r.clicked.connect(lambda fid=f.id: self.navigate.emit("files", fid))
                card.lay.addWidget(r)
        self.crumbs_changed.emit()

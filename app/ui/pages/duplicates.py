from __future__ import annotations

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QTreeWidget, QTreeWidgetItem)

from app.database.models import DuplicateGroup
from app.ui.components.page import Page
from app.ui.components.widgets import Button, Card, Notice, StatTile, label
from app.utils import sample_data as sd
from app.utils.helpers import format_date, format_size


class DuplicatesPage(Page):
    """Review UI for duplicate groups.

    The safety rule is enforced in the UI model: it is impossible to mark every
    copy in a group for removal. Hash-based detection arrives in Phase 3.
    """

    def __init__(self) -> None:
        super().__init__("Duplicates", "Identical files, grouped. Choose which copies to remove — one always stays.",
                         scroll=False)
        self.groups: list[DuplicateGroup] = sd.duplicate_groups()
        self.body.addWidget(Notice("Showing sample groups. Hash-based detection and Recycle Bin removal arrive in Phase 3."))

        tiles = QHBoxLayout()
        tiles.setSpacing(14)
        self.t_groups = StatTile("Duplicate groups", str(len(self.groups)))
        self.t_files = StatTile("Redundant files", str(sum(len(g.files) - 1 for g in self.groups)))
        self.t_save = StatTile("Potential savings", format_size(sum(g.recoverable for g in self.groups)))
        for t in (self.t_groups, self.t_files, self.t_save):
            tiles.addWidget(t, 1)
        self.body.addLayout(tiles)

        tools = QHBoxLayout()
        tools.setSpacing(8)
        for text, fn in (("Select all but newest", lambda: self._auto(newest=True)),
                         ("Select all but oldest", lambda: self._auto(newest=False)),
                         ("Clear selection", self._clear)):
            b = Button(text, "ghost" if text.startswith("Clear") else "default")
            b.clicked.connect(fn)
            tools.addWidget(b)
        tools.addStretch(1)
        self.hint = label("", "caption")
        tools.addWidget(self.hint)
        self.body.addLayout(tools)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(5)
        self.tree.setHeaderLabels(["File", "Location", "Size", "Modified", "Action"])
        self.tree.setRootIsDecorated(False)
        self.tree.setItemsExpandable(False)
        self.tree.setSelectionMode(QAbstractItemView.NoSelection)
        self.tree.setUniformRowHeights(True)
        h = self.tree.header()
        h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        h.setSectionResizeMode(1, QHeaderView.Stretch)
        for i, w in ((2, 90), (3, 150), (4, 90)):
            h.setSectionResizeMode(i, QHeaderView.Interactive)
            self.tree.setColumnWidth(i, w)
        card = Card(8)
        card.lay.addWidget(self.tree)
        self.body.addWidget(card, 1)

        bottom = QHBoxLayout()
        self.summary = label("", "caption")
        bottom.addWidget(self.summary, 1)
        bottom.addWidget(Button("Review and Move to Recycle Bin", "primary", "trash").unavailable("Phase 3"))
        self.body.addLayout(bottom)

        self._populate()
        self.tree.itemChanged.connect(self._changed)
        self._summarise()

    def _populate(self) -> None:
        bold = QFont(self.font())
        bold.setWeight(QFont.DemiBold)
        for g in self.groups:
            top = QTreeWidgetItem(self.tree, [f"{g.files[0].name}  ·  {len(g.files)} identical copies  ·  {format_size(g.size)} each"])
            top.setFirstColumnSpanned(True)
            top.setFont(0, bold)
            top.setFlags(Qt.ItemIsEnabled)
            top.setExpanded(True)
            for f in g.files:
                it = QTreeWidgetItem(top, [f.name, f.folder, format_size(f.size), format_date(f.modified), "Keep"])
                it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                it.setCheckState(0, Qt.Unchecked)
                it.setData(0, Qt.UserRole, f.id)
                it.setToolTip(1, f.path)

    def _children(self, top: QTreeWidgetItem):
        return [top.child(i) for i in range(top.childCount())]

    def _changed(self, item: QTreeWidgetItem, col: int) -> None:
        top = item.parent()
        if col != 0 or top is None:
            return
        kids = self._children(top)
        if all(k.checkState(0) == Qt.Checked for k in kids):
            self.tree.blockSignals(True)
            item.setCheckState(0, Qt.Unchecked)
            self.tree.blockSignals(False)
            self.hint.setText("At least one copy in each group is always kept.")
            QTimer.singleShot(3500, lambda: self.hint.setText(""))
        self._sync_actions(top)
        self._summarise()

    def _sync_actions(self, top: QTreeWidgetItem) -> None:
        self.tree.blockSignals(True)
        for k in self._children(top):
            k.setText(4, "Remove" if k.checkState(0) == Qt.Checked else "Keep")
        self.tree.blockSignals(False)

    def _auto(self, newest: bool) -> None:
        self.tree.blockSignals(True)
        for gi, g in enumerate(self.groups):
            top = self.tree.topLevelItem(gi)
            keep = (max if newest else min)(range(len(g.files)), key=lambda i: g.files[i].modified)
            for i, k in enumerate(self._children(top)):
                k.setCheckState(0, Qt.Unchecked if i == keep else Qt.Checked)
            self._sync_actions(top)
        self.tree.blockSignals(False)
        self._summarise()

    def _clear(self) -> None:
        self.tree.blockSignals(True)
        for gi in range(len(self.groups)):
            top = self.tree.topLevelItem(gi)
            for k in self._children(top):
                k.setCheckState(0, Qt.Unchecked)
            self._sync_actions(top)
        self.tree.blockSignals(False)
        self._summarise()

    def selected_ids(self) -> list[int]:
        return [k.data(0, Qt.UserRole) for gi in range(len(self.groups))
                for k in self._children(self.tree.topLevelItem(gi)) if k.checkState(0) == Qt.Checked]

    def _summarise(self) -> None:
        n = size = 0
        for gi, g in enumerate(self.groups):
            for i, k in enumerate(self._children(self.tree.topLevelItem(gi))):
                if k.checkState(0) == Qt.Checked:
                    n += 1
                    size += g.size
        self.summary.setText("No files selected. Nothing is ever deleted without your confirmation."
                             if not n else f"{n} file{'s' if n != 1 else ''} selected  ·  {format_size(size)} will be freed")

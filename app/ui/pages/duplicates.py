from __future__ import annotations

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QMenu, QMessageBox, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from app.core.duplicate_detector import build_removal_plan
from app.core.file_operations import recycle_bin_available, reveal_in_file_manager
from app.database.models import DuplicateGroup
from app.ui.components.empty import no_data_card
from app.ui.components.page import Page
from app.ui.components.widgets import Button, Card, EmptyState, StatTile, clear_layout, label
from app.ui.dialogs.review_dialog import ReviewDialog
from app.ui.state import AppState
from app.utils.helpers import format_date, format_size


class DuplicatesPage(Page):
    """Duplicate review. Detection = size grouping → quick fingerprint → SHA-256 (app/core/duplicate_detector.py).

    Safety: one copy per group can never be marked, the plan is re-verified against the disk, and the
    final step is an explicit confirmation dialog. Deletion goes to the Recycle Bin only.
    """
    MAX_GROUPS = 300

    def __init__(self, state: AppState) -> None:
        self.find_btn = Button("Find Duplicates", "primary", "search")
        super().__init__("Duplicates", "Identical files, confirmed by content. You choose what to remove — one copy always stays.",
                         scroll=False, actions=[self.find_btn])
        self.state, self.db = state, state.db
        self.groups: list[DuplicateGroup] = []
        self.last_result = None
        self.find_btn.clicked.connect(self._find)
        self.find_btn.setEnabled(not state.busy)
        state.busy_changed.connect(self._busy)
        state.task_finished.connect(self._task_finished)

        host = QWidget()
        self.content = QVBoxLayout(host)
        self.content.setContentsMargins(0, 0, 0, 0)
        self.content.setSpacing(14)
        self.body.addWidget(host, 1)
        self.refresh()

    # -- state ---------------------------------------------------------------
    def _find(self) -> None:
        self.state.start_duplicate_search()

    def _busy(self, busy: bool) -> None:
        self.find_btn.setEnabled(not busy)
        if hasattr(self, "review_btn"):
            self._summarise()

    def _task_finished(self, kind: str, result) -> None:
        if kind == "duplicates":
            self.last_result = result
        elif kind == "trash" and result.failed:
            lines = "\n".join(f"• {f.name}: {why}" for f, why in result.failed[:6])
            QMessageBox.warning(self, "Some files could not be moved",
                                f"{len(result.failed)} file(s) were left where they are:\n\n{lines}")

    def refresh(self) -> None:
        clear_layout(self.content)
        self.groups = []
        if hasattr(self, "review_btn"):
            del self.review_btn
        if self.db.stats()["count"] == 0:
            self.content.addWidget(no_data_card(self.state))
            return
        self.groups = self.db.duplicate_groups(self.MAX_GROUPS)
        if not self.groups:
            c = Card(0)
            c.setMinimumHeight(380)
            if self.last_result is not None:
                c.lay.addWidget(EmptyState("check", "No duplicates found",
                                           f"{self.last_result.files_hashed:,} files were compared by content. "
                                           "Nothing in your index is identical.", "Search Again", self._find))
            else:
                c.lay.addWidget(EmptyState(
                    "copy", "Find duplicate files",
                    "FileMind groups files by size, then confirms matches with SHA-256, so only genuinely identical "
                    "files are listed. Nothing is changed until you review and confirm.", "Find Duplicates", self._find))
            self.content.addWidget(c)
            return
        self._build_review()

    # -- review UI -------------------------------------------------------------
    def _build_review(self) -> None:
        s = self.db.duplicate_summary()
        tiles = QHBoxLayout()
        tiles.setSpacing(14)
        tiles.addWidget(StatTile("Duplicate groups", f"{s['groups']:,}"), 1)
        tiles.addWidget(StatTile("Redundant files", f"{s['redundant']:,}"), 1)
        tiles.addWidget(StatTile("Potential savings", format_size(s["recoverable"])), 1)
        self.content.addLayout(tiles)

        tools = QHBoxLayout()
        tools.setSpacing(8)
        for text, fn, variant in (("Select all but newest", lambda: self._auto(True), "default"),
                                  ("Select all but oldest", lambda: self._auto(False), "default"),
                                  ("Clear selection", self._clear, "ghost")):
            b = Button(text, variant)
            b.clicked.connect(fn)
            tools.addWidget(b)
        tools.addStretch(1)
        self.hint = label("", "caption")
        tools.addWidget(self.hint)
        self.content.addLayout(tools)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(5)
        self.tree.setHeaderLabels(["File", "Location", "Size", "Modified", "Action"])
        self.tree.setRootIsDecorated(False)
        self.tree.setItemsExpandable(False)
        self.tree.setSelectionMode(QAbstractItemView.NoSelection)
        self.tree.setUniformRowHeights(True)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)
        h = self.tree.header()
        h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        h.setSectionResizeMode(1, QHeaderView.Stretch)
        for i, w in ((2, 90), (3, 150), (4, 90)):
            h.setSectionResizeMode(i, QHeaderView.Interactive)
            self.tree.setColumnWidth(i, w)
        card = Card(8)
        card.lay.addWidget(self.tree)
        self.content.addWidget(card, 1)

        bottom = QHBoxLayout()
        self.summary = label("", "caption")
        bottom.addWidget(self.summary, 1)
        self.review_btn = Button("Review and Move to Recycle Bin", "primary", "trash")
        self.review_btn.clicked.connect(self._review)
        bottom.addWidget(self.review_btn)
        self.content.addLayout(bottom)

        bold = QFont(self.font())
        bold.setWeight(QFont.DemiBold)
        for g in self.groups:
            top = QTreeWidgetItem(self.tree, [f"{g.files[0].name}  ·  {len(g.files)} identical copies  ·  {format_size(g.size)} each"])
            top.setFirstColumnSpanned(True)
            top.setFont(0, bold)
            top.setFlags(Qt.ItemIsEnabled)
            for f in g.files:
                it = QTreeWidgetItem(top, [f.name, f.folder, format_size(f.size), format_date(f.modified), "Keep"])
                it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                it.setCheckState(0, Qt.Unchecked)
                it.setData(0, Qt.UserRole, f.id)
                it.setData(1, Qt.UserRole, f.path)
                it.setToolTip(1, f.path)
            top.setExpanded(True)
        self.tree.itemChanged.connect(self._changed)
        self._summarise()

    def _kids(self, top: QTreeWidgetItem):
        return [top.child(i) for i in range(top.childCount())]

    def _changed(self, item: QTreeWidgetItem, col: int) -> None:
        top = item.parent()
        if col != 0 or top is None:
            return
        if all(k.checkState(0) == Qt.Checked for k in self._kids(top)):    # never allow every copy to be marked
            self.tree.blockSignals(True)
            item.setCheckState(0, Qt.Unchecked)
            self.tree.blockSignals(False)
            self.hint.setText("At least one copy in each group is always kept.")
            QTimer.singleShot(3500, self._clear_hint)
        self._sync(top)
        self._summarise()

    def _clear_hint(self) -> None:
        try:
            self.hint.setText("")
        except (AttributeError, RuntimeError):      # page was rebuilt in the meantime
            pass

    def _sync(self, top: QTreeWidgetItem) -> None:
        self.tree.blockSignals(True)
        for k in self._kids(top):
            k.setText(4, "Remove" if k.checkState(0) == Qt.Checked else "Keep")
        self.tree.blockSignals(False)

    def _auto(self, newest: bool) -> None:
        self.tree.blockSignals(True)
        for gi, g in enumerate(self.groups):
            top = self.tree.topLevelItem(gi)
            keep = (max if newest else min)(range(len(g.files)), key=lambda i: g.files[i].modified)
            for i, k in enumerate(self._kids(top)):
                k.setCheckState(0, Qt.Unchecked if i == keep else Qt.Checked)
            self._sync(top)
        self.tree.blockSignals(False)
        self._summarise()

    def _clear(self) -> None:
        self.tree.blockSignals(True)
        for gi in range(len(self.groups)):
            top = self.tree.topLevelItem(gi)
            for k in self._kids(top):
                k.setCheckState(0, Qt.Unchecked)
            self._sync(top)
        self.tree.blockSignals(False)
        self._summarise()

    def _selections(self) -> list[tuple[DuplicateGroup, set[int]]]:
        out = []
        for gi, g in enumerate(self.groups):
            ids = {k.data(0, Qt.UserRole) for k in self._kids(self.tree.topLevelItem(gi))
                   if k.checkState(0) == Qt.Checked}
            if ids:
                out.append((g, ids))
        return out

    def _summarise(self) -> None:
        n = size = 0
        for g, ids in self._selections():
            n += len(ids)
            size += g.size * len(ids)
        self.summary.setText("No files selected. Nothing is removed without your confirmation."
                             if not n else f"{n} file{'s' if n != 1 else ''} selected  ·  {format_size(size)} will be freed")
        self.review_btn.setEnabled(n > 0 and not self.state.busy)

    def _menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        if item is None or item.parent() is None:
            return
        path = item.data(1, Qt.UserRole)
        m = QMenu(self)
        m.addAction("Show in folder", lambda: reveal_in_file_manager(path))
        m.exec(self.tree.viewport().mapToGlobal(pos))

    def _review(self) -> None:
        if not recycle_bin_available():
            QMessageBox.warning(self, "Recycle Bin support is missing",
                                "FileMind only removes files by moving them to the Recycle Bin, and that needs the "
                                "“send2trash” package, which isn’t installed in this Python environment.\n\n"
                                "Nothing has been changed. Install it, then restart FileMind:\n\n"
                                "    python -m pip install send2trash")
            return
        plan = build_removal_plan(self._selections())      # re-checks every file on disk
        if plan.count == 0:
            QMessageBox.information(self, "Nothing to remove",
                                    "\n".join(plan.problems) or "No files are selected.")
            self.refresh()
            return
        if ReviewDialog(plan, self).exec():
            self.state.start_trash(plan)

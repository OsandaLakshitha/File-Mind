from __future__ import annotations

from pathlib import PureWindowsPath

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QHBoxLayout, QHeaderView, QTableWidget, QTableWidgetItem

from app.core.categorizer import Category, categorize
from app.ui.components.page import Page
from app.ui.components.widgets import Button, Card, EmptyState, Notice, divider, label
from app.utils import sample_data as sd
from app.utils.config import get_settings
from app.utils.helpers import format_size


def destination_key(name: str) -> str:
    cat = categorize(name)
    if cat == Category.APPLICATIONS:
        return "installers"
    return cat.value if cat.value in ("documents", "images", "videos", "audio", "archives") else "other"


class OrganizerPage(Page):
    """Proposal review for the Downloads organizer. Nothing moves in Phase 1."""

    def __init__(self) -> None:
        super().__init__("Smart Organizer", "Review proposed moves for your Downloads folder. You approve every change.",
                         scroll=False)
        self.body.addWidget(Notice("Showing a sample Downloads folder. Executing approved moves and undo arrive in Phase 4."))
        dests = get_settings().destinations

        tools = QHBoxLayout()
        tools.setSpacing(8)
        b1, b2 = Button("Approve all"), Button("Clear approvals", "ghost")
        b1.clicked.connect(lambda: self._set_all(True))
        b2.clicked.connect(lambda: self._set_all(False))
        tools.addWidget(b1)
        tools.addWidget(b2)
        tools.addStretch(1)
        self.summary = label("", "caption")
        tools.addWidget(self.summary)
        tools.addWidget(Button("Apply Approved Moves", "primary", "check").unavailable("Phase 4"))
        self.body.addLayout(tools)

        items = sd.organizer_inputs()
        self.table = QTableWidget(len(items), 4)
        self.table.setHorizontalHeaderLabels(["File", "Size", "Move to", "Note"])
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setDefaultSectionSize(38)
        h = self.table.horizontalHeader()
        h.setHighlightSections(False)
        h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        h.setSectionResizeMode(3, QHeaderView.Stretch)
        for i, w in ((1, 90), (2, 190)):
            h.setSectionResizeMode(i, QHeaderView.Interactive)
            self.table.setColumnWidth(i, w)
        base = PureWindowsPath(get_settings().default_scan_dir)
        for r, (name, size, clash) in enumerate(items):
            it = QTableWidgetItem(name)
            it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Unchecked)
            self.table.setItem(r, 0, it)
            sz = QTableWidgetItem(format_size(size))
            sz.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.table.setItem(r, 1, sz)
            folder = dests.get(destination_key(name), "Other")
            self.table.setItem(r, 2, QTableWidgetItem(f"{base.name}\\{folder}\\"))
            stem, dot, ext = name.rpartition(".")
            note = f"A file with this name exists — will be saved as “{stem} (2).{ext}”" if clash else ""
            self.table.setItem(r, 3, QTableWidgetItem(note))
        card = Card(8)
        card.lay.addWidget(self.table)
        self.body.addWidget(card, 1)

        hist = Card(0)
        hist.setFixedHeight(150)
        hist.lay.addWidget(EmptyState("undo", "No completed operations",
                                      "Moves you approve will be recorded here, with an Undo option."))
        self.body.addWidget(hist)
        self.table.itemChanged.connect(lambda _: self._summarise())
        self._summarise()

    def _set_all(self, on: bool) -> None:
        self.table.blockSignals(True)
        for r in range(self.table.rowCount()):
            self.table.item(r, 0).setCheckState(Qt.Checked if on else Qt.Unchecked)
        self.table.blockSignals(False)
        self._summarise()

    def _summarise(self) -> None:
        n = sum(self.table.item(r, 0).checkState() == Qt.Checked for r in range(self.table.rowCount()))
        self.summary.setText(f"{n} of {self.table.rowCount()} approved")

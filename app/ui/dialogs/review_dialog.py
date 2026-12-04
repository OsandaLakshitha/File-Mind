"""Explicit confirmation screen shown before anything is moved to the Recycle Bin."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QHBoxLayout, QHeaderView, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout)

from app.core.duplicate_detector import RemovalPlan
from app.ui.components.widgets import Button, label
from app.ui.theme import theme
from app.utils.helpers import format_size


class ReviewDialog(QDialog):
    def __init__(self, plan: RemovalPlan, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Review before removing")
        self.setModal(True)
        self.resize(780, 560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 20)
        lay.setSpacing(12)
        n = plan.count
        lay.addWidget(label(f"Move {n:,} file{'s' if n != 1 else ''} to the Recycle Bin?", "title"))
        lay.addWidget(label(f"{format_size(plan.bytes)} will be freed. One copy of every file stays exactly where it is, "
                            "and you can restore anything from the Recycle Bin.", "subtitle", wrap=True))

        tree = QTreeWidget()
        tree.setColumnCount(3)
        tree.setHeaderLabels(["File", "Location", "Result"])
        tree.setRootIsDecorated(False)
        tree.setSelectionMode(QAbstractItemView.NoSelection)
        h = tree.header()
        h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        h.setSectionResizeMode(1, QHeaderView.Stretch)
        h.setSectionResizeMode(2, QHeaderView.Interactive)
        tree.setColumnWidth(2, 150)
        bold = QFont(self.font())
        bold.setWeight(QFont.DemiBold)
        c = theme().c
        for g in plan.groups:
            copies = len(g.keep) + len(g.remove)
            head = (f"{(g.keep + g.remove)[0].name}  ·  {copies} copies of the same video" if g.similar
                    else f"{(g.keep + g.remove)[0].name}  ·  {format_size(g.size)} each")
            top = QTreeWidgetItem(tree, [head])
            top.setFirstColumnSpanned(True)
            top.setFont(0, bold)
            top.setFlags(Qt.ItemIsEnabled)
            for f in g.keep:
                it = QTreeWidgetItem(top, [f.name, f.folder, "Stays"])
                it.setForeground(2, self.palette().color(self.foregroundRole()))
                it.setToolTip(1, f.path)
            for f in g.remove:
                it = QTreeWidgetItem(top, [f.name, f.folder, "Recycle Bin"])
                it.setFont(2, bold)
                it.setToolTip(1, f.path)
        tree.expandAll()
        lay.addWidget(tree, 1)

        if plan.problems:
            shown = plan.problems[:4]
            more = f"\n…and {len(plan.problems) - 4} more." if len(plan.problems) > 4 else ""
            warn = label("Left out for safety:\n" + "\n".join(shown) + more, "caption", wrap=True)
            warn.setStyleSheet(f"color:{c['warning']};")
            lay.addWidget(warn)

        self.ack = None
        if plan.has_similar:
            warn = label("Some of these files are not byte-identical. They were matched because they have the same "
                         "length and the same pictures, so quality, audio tracks or subtitles may differ. "
                         "The copy marked “Stays” is kept.", "caption", wrap=True)
            warn.setStyleSheet(f"color:{c['warning']};")
            lay.addWidget(warn)
            self.ack = QCheckBox("I’ve checked that the files marked “Recycle Bin” are not the ones I want to keep")
            lay.addWidget(self.ack)

        row = QHBoxLayout()
        row.addStretch(1)
        cancel = Button("Cancel")
        cancel.setDefault(True)
        cancel.clicked.connect(self.reject)
        go = Button("Move to Recycle Bin", "primary", "trash")
        go.clicked.connect(self.accept)
        if self.ack is not None:
            go.setEnabled(False)
            self.ack.toggled.connect(go.setEnabled)
        row.addWidget(cancel)
        row.addWidget(go)
        lay.addLayout(row)

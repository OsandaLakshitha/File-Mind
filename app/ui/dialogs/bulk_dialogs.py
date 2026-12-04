"""Preview / confirmation dialogs for bulk operations."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QHeaderView,
                               QLineEdit, QSpinBox, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from app.core.bulk_rename import RenamePlan, RenameRules, plan_renames
from app.ui.components.widgets import Button, label
from app.ui.theme import qcolor, theme


def _tree(columns: list[str], stretch: tuple[int, ...] = (0, 1)) -> QTreeWidget:
    t = QTreeWidget()
    t.setColumnCount(len(columns))
    t.setHeaderLabels(columns)
    t.setRootIsDecorated(False)
    t.setSelectionMode(QAbstractItemView.NoSelection)
    t.setUniformRowHeights(True)
    h = t.header()
    h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    for i in range(len(columns)):
        h.setSectionResizeMode(i, QHeaderView.Stretch if i in stretch else QHeaderView.Interactive)
    return t


class PreviewDialog(QDialog):
    """Shows exactly what will happen and waits for an explicit confirmation. Cancel is the default button."""

    def __init__(self, parent, title: str, heading: str, subtitle: str, columns: list[str],
                 rows: list[tuple[str, ...]], confirm_text: str, confirm_icon: str = "check",
                 warnings: list[str] | None = None, max_rows: int = 500) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.resize(820, 560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 20)
        lay.setSpacing(12)
        lay.addWidget(label(heading, "title"))
        lay.addWidget(label(subtitle, "subtitle", wrap=True))
        tree = _tree(columns)
        for r in rows[:max_rows]:
            QTreeWidgetItem(tree, list(r))
        if len(rows) > max_rows:
            QTreeWidgetItem(tree, [f"…and {len(rows) - max_rows:,} more"])
        lay.addWidget(tree, 1)
        if warnings:
            shown = warnings[:5] + ([f"…and {len(warnings) - 5} more."] if len(warnings) > 5 else [])
            w = label("Left out:\n" + "\n".join(shown), "caption", wrap=True)
            w.setStyleSheet(f"color:{theme().c['warning']};")
            lay.addWidget(w)
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = Button("Cancel")
        cancel.setDefault(True)
        cancel.clicked.connect(self.reject)
        go = Button(confirm_text, "primary", confirm_icon)
        go.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(go)
        lay.addLayout(row)


class BulkRenameDialog(QDialog):
    """Rules on the left, live before/after preview. Apply stays disabled while any name is invalid."""
    PREVIEW_ROWS = 400

    def __init__(self, parent, files: list[tuple[str, str]]) -> None:
        super().__init__(parent)
        self.files = files
        self.plan: RenamePlan | None = None
        self.setWindowTitle("Rename files")
        self.setModal(True)
        self.resize(900, 620)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 20)
        lay.setSpacing(12)
        lay.addWidget(label(f"Rename {len(files):,} file{'s' if len(files) != 1 else ''}", "title"))
        lay.addWidget(label("Combine any of the rules below. The preview updates as you type, and nothing changes "
                            "until you press Rename.", "subtitle", wrap=True))

        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(8)
        self.find, self.repl = QLineEdit(), QLineEdit()
        self.prefix, self.suffix = QLineEdit(), QLineEdit()
        self.find.setPlaceholderText("Text to look for (ignores capitals)")
        self.repl.setPlaceholderText("Replace with (leave empty to delete it)")
        self.number = QComboBox()
        for key, text in (("none", "No numbering"), ("append", "Add a number after the name"),
                          ("replace", "Replace the name with a number")):
            self.number.addItem(text, key)
        self.start, self.digits = QSpinBox(), QSpinBox()
        self.start.setRange(0, 999999)
        self.start.setValue(1)
        self.digits.setRange(1, 8)
        self.digits.setValue(2)
        for sp in (self.start, self.digits):
            sp.setFixedWidth(80)
        nums = QHBoxLayout()
        nums.addWidget(self.number, 1)
        nums.addWidget(label("start", "caption"))
        nums.addWidget(self.start)
        nums.addWidget(label("digits", "caption"))
        nums.addWidget(self.digits)
        self.case = QComboBox()
        for key, text in (("keep", "Leave as is"), ("lower", "lowercase"), ("upper", "UPPERCASE"), ("title", "Title Case")):
            self.case.addItem(text, key)
        self.keep_ext = QCheckBox("Keep the file extension unchanged")
        self.keep_ext.setChecked(True)
        form.addRow("Find", self.find)
        form.addRow("Replace", self.repl)
        form.addRow("Add before", self.prefix)
        form.addRow("Add after", self.suffix)
        form.addRow("Numbering", nums)
        form.addRow("Capitals", self.case)
        form.addRow("", self.keep_ext)
        lay.addLayout(form)

        self.tree = _tree(["Current name", "New name", "Status"], stretch=(0, 1))
        self.tree.header().resizeSection(2, 260)
        lay.addWidget(self.tree, 1)
        self.status = label("", "caption")
        lay.addWidget(self.status)
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = Button("Cancel")
        cancel.clicked.connect(self.reject)
        self.go = Button("Rename", "primary", "check")
        self.go.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(self.go)
        lay.addLayout(row)

        for w in (self.find, self.repl, self.prefix, self.suffix):
            w.textChanged.connect(self.update_preview)
        for w in (self.start, self.digits):
            w.valueChanged.connect(self.update_preview)
        for w in (self.number, self.case):
            w.currentIndexChanged.connect(self.update_preview)
        self.keep_ext.toggled.connect(self.update_preview)
        self.update_preview()

    def rules(self) -> RenameRules:
        return RenameRules(self.find.text(), self.repl.text(), self.prefix.text(), self.suffix.text(),
                           self.number.currentData(), self.start.value(), self.digits.value(),
                           self.case.currentData(), self.keep_ext.isChecked())

    def update_preview(self) -> None:
        self.plan = plan_renames(self.files, self.rules())
        self.tree.clear()
        c = theme().c
        shown = 0
        for r in self.plan.rows:
            if shown >= self.PREVIEW_ROWS:
                break
            if not r.changed and not r.error:
                state = "unchanged"
            else:
                state = r.error or "ok"
            it = QTreeWidgetItem(self.tree, [r.old, r.new, "" if state == "ok" else state])
            if r.error:
                it.setText(2, "⚠ " + r.error)
                it.setForeground(2, QBrush(qcolor(c["warning"])))
            shown += 1
        if len(self.plan.rows) > shown:
            QTreeWidgetItem(self.tree, [f"…and {len(self.plan.rows) - shown:,} more files"])
        p = self.plan
        self.go.setEnabled(p.can_apply)
        self.go.setText(f"Rename {p.changes:,} file{'s' if p.changes != 1 else ''}" if p.changes else "Rename")
        msg = (f"{p.errors:,} file{'s' if p.errors != 1 else ''} would get an invalid or conflicting name — "
               "fix the rules to continue." if p.errors else
               ("No names would change yet." if not p.changes else f"{p.changes:,} of {len(p.rows):,} files will be renamed."))
        self.status.setText(msg)
        self.status.setStyleSheet(f"color:{c['warning'] if p.errors else c['text2']};")

    def items(self):
        """(source path, destination path) for every row that changes."""
        return [(r.path, r.dst) for r in self.plan.rows if r.changed and not r.error]

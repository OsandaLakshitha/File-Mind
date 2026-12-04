from __future__ import annotations

import os
import threading

from PySide6.QtCore import QAbstractTableModel, QItemSelectionModel, QModelIndex, QSize, QThreadPool, QTimer, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLineEdit, QFileDialog, QFrame, QMenu, QMessageBox, QScrollArea, QTableView,
                               QVBoxLayout, QWidget)

from app.core.categorizer import Category
from app.core.file_operations import recycle_bin_available
from app.core.operations import OpItem, plan_transfer
from app.core.scanner import is_protected
from app.core.duplicate_detector import hash_file_cached
from app.core.file_operations import reveal_in_file_manager
from app.core.inspector import IMAGE_EXTS, read_metadata
from app.database.database import Database
from app.database.models import FileFilter, FileRecord
from app.ui import icons
from app.ui.components.empty import no_data_card
from app.ui.components.page import Page
from app.ui.components.scan_strip import make_scan_button
from app.ui.components.widgets import Button, Card, EmptyState, TintedIcon, clear_layout, divider, label
from app.ui.dialogs.bulk_dialogs import BulkRenameDialog, PreviewDialog
from app.ui.state import AppState
from app.ui.theme import CATEGORY_COLORS, theme
from app.workers.job import Job, JobSignals
from app.utils.config import get_settings
from app.utils.helpers import format_date, format_size

COLUMNS = ["Name", "Kind", "Size", "Modified", "Location"]
SORT_KEYS = ["name", "kind", "size", "modified", "location"]


class FilesQueryModel(QAbstractTableModel):
    """Pages rows from SQLite on demand, so the table stays fast with very large libraries."""
    PAGE = 500

    def __init__(self, db: Database) -> None:
        super().__init__()
        self.db = db
        self.filter = FileFilter()
        self.sort_col, self.order = 3, Qt.DescendingOrder
        self.rows: list[FileRecord] = []
        self.total, self.total_size = 0, 0
        self._icons = {c: icons.icon(icons.CATEGORY_ICON[c], CATEGORY_COLORS[c.value], 18) for c in Category}

    def reload(self) -> None:
        self.beginResetModel()
        self.rows = []
        self.total, self.total_size = self.db.count(self.filter)
        self.endResetModel()
        if self.total:
            self.fetchMore(QModelIndex())

    def set_filter(self, f: FileFilter) -> None:
        self.filter = f
        self.reload()

    def sort(self, column: int, order=Qt.AscendingOrder) -> None:
        self.sort_col, self.order = column, order
        self.reload()

    def canFetchMore(self, parent=QModelIndex()) -> bool:  # noqa: N802
        return not parent.isValid() and len(self.rows) < self.total

    def fetchMore(self, parent=QModelIndex()) -> None:  # noqa: N802
        recs = self.db.query_files(self.filter, SORT_KEYS[self.sort_col], self.order == Qt.DescendingOrder,
                                   self.PAGE, len(self.rows))
        if not recs:
            self.total = len(self.rows)
            return
        self.beginInsertRows(QModelIndex(), len(self.rows), len(self.rows) + len(recs) - 1)
        self.rows.extend(recs)
        self.endInsertRows()

    def record(self, row: int) -> FileRecord:
        return self.rows[row]

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return len(COLUMNS)

    def headerData(self, s, o, role=Qt.DisplayRole):  # noqa: N802
        if o == Qt.Horizontal and role == Qt.DisplayRole:
            return COLUMNS[s]
        if o == Qt.Horizontal and role == Qt.TextAlignmentRole:
            return int((Qt.AlignRight if s == 2 else Qt.AlignLeft) | Qt.AlignVCenter)

    def data(self, idx: QModelIndex, role=Qt.DisplayRole):
        f, col = self.rows[idx.row()], idx.column()
        if role == Qt.DisplayRole:
            return (f.name, f.kind, format_size(f.size), format_date(f.modified), f.folder)[col]
        if role == Qt.DecorationRole and col == 0:
            return self._icons[f.category]
        if role == Qt.TextAlignmentRole and col == 2:
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.ToolTipRole and col in (0, 4):
            return f.path


class Inspector(Card):
    """File details: core facts instantly; metadata and SHA-256 load off the UI thread."""

    def __init__(self, state: AppState) -> None:
        super().__init__(18)
        self.state = state
        self.setFixedWidth(300)
        self.lay.setSpacing(10)
        self.lay.setContentsMargins(4, 12, 4, 12)
        self._host = QVBoxLayout()
        self._host.setSpacing(10)
        self._host.setContentsMargins(14, 0, 10, 0)
        inner = QWidget()
        inner.setLayout(self._host)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QScrollArea.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setWidget(inner)
        self.lay.addWidget(area)
        self._token = 0
        self._cancel: threading.Event | None = None
        self._sig = JobSignals(self)
        self._sig.result.connect(self._on_result)
        self._sig.progress.connect(self._on_progress)
        self._sig.error.connect(self._on_error)
        self._rec: FileRecord | None = None
        self._meta_box = self._hash_box = None
        self.clear()

    # -- lifecycle -------------------------------------------------------------
    def _begin(self) -> None:
        self._token += 1                       # invalidates results from any previous selection
        if self._cancel:
            self._cancel.set()
        self._cancel = None
        self._meta_box = self._hash_box = None
        clear_layout(self._host)

    def clear(self) -> None:
        self._begin()
        self._rec = None
        self._host.addWidget(EmptyState("files", "No selection", "Select a file to see its details."))

    def show_multi(self, recs: list[FileRecord]) -> None:
        self._begin()
        self._host.addWidget(label(f"{len(recs)} items selected", "section"))
        self._host.addWidget(label(f"{format_size(sum(r.size for r in recs))} in total", "caption"))
        self._host.addWidget(label("Use the actions above the table to rename, move, copy, recategorize or delete "
                                   "these files.", "faint", wrap=True))
        self._host.addStretch(1)

    def show_record(self, r: FileRecord) -> None:
        self._begin()
        self._rec = r
        col = CATEGORY_COLORS[r.category.value]
        head = QHBoxLayout()
        head.setSpacing(12)
        head.addWidget(TintedIcon(icons.CATEGORY_ICON[r.category], col, 44))
        t = QVBoxLayout()
        t.setSpacing(0)
        nm = label(r.name, "section", wrap=True)
        nm.setTextInteractionFlags(Qt.TextSelectableByMouse)
        t.addWidget(nm)
        t.addWidget(label(r.category.label, "caption"))
        head.addLayout(t, 1)
        w = QWidget()
        w.setLayout(head)
        self._host.addWidget(w)
        self._host.addWidget(divider())
        exists = os.path.exists(r.path)
        if not exists:
            warn = label("This file is no longer on disk. Rescan to update the index.", "caption", wrap=True)
            warn.setStyleSheet(f"color:{theme().c['warning']};")
            self._host.addWidget(warn)
        for k, v in (("Size", f"{format_size(r.size)}  ({r.size:,} bytes)"), ("Kind", r.kind),
                     ("Created", format_date(r.created)), ("Modified", format_date(r.modified)),
                     ("Extension", f".{r.ext}" if r.ext else "—"), ("Location", r.folder)):
            self._host.addWidget(label(k.upper(), "overline"))
            val = label(v, wrap=True)
            val.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self._host.addWidget(val)

        self._meta_box = QVBoxLayout()
        self._meta_box.setSpacing(10)
        self._meta_box.setContentsMargins(0, 0, 0, 0)
        mw = QWidget()
        mw.setLayout(self._meta_box)
        self._host.addWidget(mw)

        self._host.addWidget(label("SHA-256", "overline"))
        self._host.addWidget(label("A fingerprint of the file’s exact contents. Two files with the same value "
                                   "are identical, byte for byte.", "faint", wrap=True))
        self._hash_box = QVBoxLayout()
        self._hash_box.setSpacing(6)
        self._hash_box.setContentsMargins(0, 0, 0, 0)
        hw = QWidget()
        hw.setLayout(self._hash_box)
        self._host.addWidget(hw)
        cached = self.state.db.valid_hashes([r.id]).get(r.id)
        if r.cloud:
            self._hash_box.addWidget(label("Online-only file. FileMind won’t download it just to hash it.", "caption", wrap=True))
        elif cached:
            self._show_hash(cached)
        elif exists:
            self._hash_button()
        else:
            self._hash_box.addWidget(label("—", "faint"))

        if exists:
            show = Button("Show in folder", "ghost", "folder-open")
            show.clicked.connect(lambda: reveal_in_file_manager(r.path))
            self._host.addWidget(show, 0, Qt.AlignLeft)
            if not r.cloud and (r.ext in IMAGE_EXTS or r.ext == "pdf"):
                self._start(lambda cancel, prog: read_metadata(r.path, r.ext), "meta")
        self._host.addStretch(1)

    # -- jobs --------------------------------------------------------------------
    def _start(self, fn, kind: str) -> None:
        self._kind = kind
        cancel = threading.Event()
        if kind == "hash":
            self._cancel = cancel
        QThreadPool.globalInstance().start(Job(self._token * 10 + (1 if kind == "hash" else 0), fn, self._sig, cancel,
                                               self.state.db if kind == "hash" else None))

    def _hash_button(self) -> None:
        clear_layout(self._hash_box)
        b = Button("Calculate SHA-256")
        b.clicked.connect(self._calc)
        self._hash_box.addWidget(b, 0, Qt.AlignLeft)

    def _calc(self) -> None:
        r = self._rec
        if not r or self._hash_box is None:
            return
        clear_layout(self._hash_box)
        self._progress = label("Hashing…", "caption")
        self._hash_box.addWidget(self._progress)
        db = self.state.db
        self._start(lambda cancel, prog: hash_file_cached(db, r, cancel, prog), "hash")

    def _show_hash(self, digest: str) -> None:
        clear_layout(self._hash_box)
        v = label(digest[:32] + "\n" + digest[32:], "mono")       # 64 hex chars have no break points
        v.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._hash_box.addWidget(v)
        copy = Button("Copy", "ghost")
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(digest))
        self._hash_box.addWidget(copy, 0, Qt.AlignLeft)

    def _current(self, token: int) -> bool:
        return token // 10 == self._token

    def _on_result(self, token: int, value) -> None:
        if not self._current(token):
            return
        if token % 10 == 1:                                    # hash
            if value and self._hash_box is not None:
                self._show_hash(value)
            return
        if self._meta_box is not None:
            for k, v in value:
                self._meta_box.addWidget(label(k.upper(), "overline"))
                lb = label(v, wrap=True)
                lb.setTextInteractionFlags(Qt.TextSelectableByMouse)
                self._meta_box.addWidget(lb)

    def _on_progress(self, token: int, done, total) -> None:
        if self._current(token) and token % 10 == 1 and total and getattr(self, "_progress", None):
            try:
                self._progress.setText(f"Hashing… {done * 100 // total}%")
            except RuntimeError:
                pass

    def _on_error(self, token: int, message: str) -> None:
        if self._current(token) and token % 10 == 1 and self._hash_box is not None:
            clear_layout(self._hash_box)
            self._hash_box.addWidget(label(f"Could not read file: {message}", "caption", wrap=True))


class BulkBar(QFrame):
    """Appears when files are selected. Every action previews first; moves/renames are undoable."""

    def __init__(self, page: "AllFilesPage") -> None:
        super().__init__()
        self.page = page
        self.setObjectName("notice")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 8, 10, 8)
        lay.setSpacing(8)
        self.text = label("", "rowTitle")
        lay.addWidget(self.text, 1)
        self.buttons: list[Button] = []
        for text, icon, fn, variant in (("Rename…", "files", page.bulk_rename, "default"),
                                        ("Move to…", "folder-open", lambda: page.bulk_transfer("move"), "default"),
                                        ("Copy to…", "copy", lambda: page.bulk_transfer("copy"), "default")):
            b = Button(text, variant, icon)
            b.clicked.connect(fn)
            lay.addWidget(b)
            self.buttons.append(b)
        self.cat_btn = Button("Category", "default", "grid")
        menu = QMenu(self.cat_btn)
        for c in Category:
            menu.addAction(c.label, lambda c=c: page.bulk_category(c.value))
        menu.addSeparator()
        menu.addAction("Reset to automatic", lambda: page.bulk_category(None))
        self.cat_btn.setMenu(menu)
        lay.addWidget(self.cat_btn)
        self.buttons.append(self.cat_btn)
        d = Button("Delete…", "danger", "trash")
        d.clicked.connect(page.bulk_delete)
        lay.addWidget(d)
        self.buttons.append(d)
        self.hide()

    def set_selection(self, n: int, size: int) -> None:
        self.text.setText(f"{n:,} selected  ·  {format_size(size)}")
        self.setVisible(n > 0)

    def set_busy(self, busy: bool) -> None:
        for b in self.buttons:
            b.setEnabled(not busy)


class AllFilesPage(Page):
    def __init__(self, state: AppState) -> None:
        super().__init__("All Files", "Everything FileMind has indexed.", scroll=False,
                         actions=[make_scan_button(state)])
        self.state = state
        self.model = FilesQueryModel(state.db)

        self.empty = no_data_card(state)
        self.body.addWidget(self.empty)
        self.main = QWidget()
        outer = QVBoxLayout(self.main)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(14)
        self.body.addWidget(self.main, 1)

        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter by name or .extension")
        self.filter.setClearButtonEnabled(True)
        self.filter.setFixedWidth(260)
        self.cat = QComboBox()
        self.cat.addItem("All categories", None)
        for c in Category:
            self.cat.addItem(c.label, c)
        self.cat.setFixedWidth(170)
        self.count = label("", "caption")
        bar.addWidget(self.filter)
        bar.addWidget(self.cat)
        bar.addStretch(1)
        bar.addWidget(self.count)
        outer.addLayout(bar)
        self.bulk = BulkBar(self)
        outer.addWidget(self.bulk)
        state.busy_changed.connect(self.bulk.set_busy)

        row = QHBoxLayout()
        row.setSpacing(14)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setSortingEnabled(True)
        self.table.setWordWrap(False)
        self.table.setIconSize(QSize(18, 18))
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(36)
        hh = self.table.horizontalHeader()
        hh.setHighlightSections(False)
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        for i, w in ((1, 86), (2, 78), (3, 162), (4, 150)):
            hh.setSectionResizeMode(i, QHeaderView.Interactive)
            self.table.setColumnWidth(i, w)
        self.table.sortByColumn(3, Qt.DescendingOrder)
        card = Card(8)
        card.lay.addWidget(self.table)
        row.addWidget(card, 1)
        self.inspector = Inspector(state)
        row.addWidget(self.inspector)
        outer.addLayout(row, 1)

        self._timer = QTimer(self, singleShot=True, interval=200)
        self._timer.timeout.connect(self._apply_filter)
        self.filter.textChanged.connect(lambda _: self._timer.start())
        self.cat.currentIndexChanged.connect(lambda _: self._apply_filter())
        self.model.modelReset.connect(self._after_reset)
        self.model.rowsInserted.connect(lambda *_: self._update_count())
        self.table.selectionModel().selectionChanged.connect(self._on_select)
        self.refresh()

    def refresh(self) -> None:
        has = self.state.db.stats()["count"] > 0
        self.empty.setVisible(not has)
        self.main.setVisible(has)
        self._apply_filter()

    def _apply_filter(self) -> None:
        self.model.set_filter(FileFilter(text=self.filter.text(), category=self.cat.currentData()))

    def _after_reset(self) -> None:
        self.inspector.clear()
        self._update_count()

    def _update_count(self) -> None:
        m = self.model
        self.count.setText(f"{m.total:,} files · {format_size(m.total_size)}" if m.total
                           else "No files match")

    def _selected(self) -> list[FileRecord]:
        rows = sorted(i.row() for i in self.table.selectionModel().selectedRows())     # table order
        return [self.model.record(r) for r in rows]

    def _on_select(self) -> None:
        recs = self._selected()
        self.bulk.set_selection(len(recs), sum(r.size for r in recs))
        self.bulk.set_busy(self.state.busy)
        if not recs:
            self.inspector.clear()
        elif len(recs) == 1:
            self.inspector.show_record(recs[0])
        else:
            self.inspector.show_multi(recs)

    def focus_file(self, file_id: int) -> None:
        """Show one specific file: filter to its exact name, then select it."""
        rec = self.state.db.get_file(file_id)
        if not rec:
            return
        self._timer.stop()
        self.cat.blockSignals(True)
        self.cat.setCurrentIndex(0)
        self.cat.blockSignals(False)
        self.filter.blockSignals(True)
        self.filter.setText(rec.name)
        self.filter.blockSignals(False)
        self._apply_filter()
        for r, f in enumerate(self.model.rows):
            if f.id == file_id:
                idx = self.model.index(r, 0)
                self.table.selectionModel().select(idx, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
                self.table.scrollTo(idx, QAbstractItemView.PositionAtCenter)
                return

    # -- bulk operations (each previews first; none overwrite; moves/renames/categories are undoable) --------
    def bulk_rename(self) -> None:
        recs = self._selected()
        if not recs:
            return
        by_path = {r.path: r for r in recs}
        dlg = BulkRenameDialog(self, [(r.path, r.name) for r in recs])
        if not dlg.exec():
            return
        items = [OpItem("rename", src, dst, by_path[src].size, by_path[src].modified.timestamp())
                 for src, dst in dlg.items()]
        self.state.start_operation("rename", f"Renamed {len(items)} files", items)

    def bulk_transfer(self, kind: str) -> None:
        recs = self._selected()
        if not recs:
            return
        verb = "Move" if kind == "move" else "Copy"
        dest = QFileDialog.getExistingDirectory(self, f"{verb} {len(recs)} files to…", os.path.dirname(recs[0].path))
        if not dest:
            return
        if is_protected(dest) or os.path.dirname(os.path.abspath(dest)) == os.path.abspath(dest):
            QMessageBox.warning(self, "Protected location",
                                "FileMind won’t write into system folders or the root of a drive. Choose another folder.")
            return
        settings = get_settings()
        plan = plan_transfer(recs, dest, kind, settings.conflict_behavior)
        if not plan.items:
            QMessageBox.information(self, f"Nothing to {verb.lower()}",
                                    "\n".join(f"{n}: {why}" for n, why in plan.skipped[:8]) or "No files to process.")
            return
        if settings.confirm_moves or plan.skipped or plan.renamed:
            rows = [(os.path.basename(i.src), os.path.basename(i.dst),
                     "renamed — name already exists" if os.path.basename(i.src) != os.path.basename(i.dst) else "")
                    for i in plan.items]
            dlg = PreviewDialog(self, f"Review before {verb.lower()}ing", f"{verb} {len(plan.items):,} file"
                                f"{'s' if len(plan.items) != 1 else ''}?",
                                f"Destination: {dest}. Existing files are never overwritten."
                                + ("" if kind == "copy" else " You can undo this afterwards."),
                                ["File", "Saved as", "Note"], rows, f"{verb} {len(plan.items):,} Files",
                                "folder-open" if kind == "move" else "copy",
                                [f"{n}: {why}" for n, why in plan.skipped])
            if not dlg.exec():
                return
        self.state.start_operation(kind, f"{verb[:-1] + 'ed' if verb == 'Move' else 'Copied'} {len(plan.items)} files to "
                                   f"{os.path.basename(dest.rstrip(chr(92) + '/')) or dest}", plan.items)

    def bulk_category(self, category: str | None) -> None:
        ids = [r.id for r in self._selected()]
        if ids:
            self.state.start_categorize(ids, category)

    def bulk_delete(self) -> None:
        recs = self._selected()
        if not recs:
            return
        if not recycle_bin_available():
            QMessageBox.warning(self, "Recycle Bin support is missing",
                                "FileMind only deletes by moving files to the Recycle Bin, which needs the "
                                "“send2trash” package. Nothing has been changed.\n\n"
                                "    python -m pip install send2trash")
            return
        dlg = PreviewDialog(self, "Review before deleting", f"Move {len(recs):,} file{'s' if len(recs) != 1 else ''} "
                            "to the Recycle Bin?",
                            f"{format_size(sum(r.size for r in recs))} will be freed. Nothing is deleted permanently; "
                            "you can restore files from the Recycle Bin.",
                            ["File", "Location", "Size"], [(r.name, r.folder, format_size(r.size)) for r in recs],
                            "Move to Recycle Bin", "trash")
        if dlg.exec():
            self.state.start_trash_files(recs)

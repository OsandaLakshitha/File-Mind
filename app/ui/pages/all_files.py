from __future__ import annotations

from PySide6.QtCore import (QAbstractTableModel, QItemSelectionModel, QModelIndex, QSize, QSortFilterProxyModel, Qt)
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLineEdit, QTableView,
                               QVBoxLayout, QWidget)

from app.core.categorizer import Category
from app.database.models import FileRecord
from app.ui import icons
from app.ui.components.page import Page
from app.ui.components.widgets import (Button, Card, EmptyState, ElidedLabel, TintedIcon, divider, label)
from app.ui.theme import CATEGORY_COLORS
from app.utils import sample_data as sd
from app.utils.helpers import format_date, format_size

COLUMNS = ["Name", "Kind", "Size", "Modified", "Location"]


class FilesModel(QAbstractTableModel):
    def __init__(self, files: list[FileRecord]) -> None:
        super().__init__()
        self._f = files
        self._icons = {c: icons.icon(icons.CATEGORY_ICON[c], CATEGORY_COLORS[c.value], 18) for c in Category}

    def record(self, row: int) -> FileRecord:
        return self._f[row]

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._f)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return len(COLUMNS)

    def headerData(self, s, o, role=Qt.DisplayRole):  # noqa: N802
        if o == Qt.Horizontal and role == Qt.DisplayRole:
            return COLUMNS[s]
        if o == Qt.Horizontal and role == Qt.TextAlignmentRole and s == 2:
            return int(Qt.AlignRight | Qt.AlignVCenter)

    def data(self, idx: QModelIndex, role=Qt.DisplayRole):
        f, col = self._f[idx.row()], idx.column()
        if role == Qt.DisplayRole:
            return (f.name, f.kind, format_size(f.size), format_date(f.modified), f.folder)[col]
        if role == Qt.DecorationRole and col == 0:
            return self._icons[f.category]
        if role == Qt.UserRole:
            return (f.name.lower(), f.kind, f.size, f.modified.timestamp(), f.folder.lower())[col]
        if role == Qt.TextAlignmentRole and col == 2:
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.ToolTipRole and col in (0, 4):
            return f.path


class FilesProxy(QSortFilterProxyModel):
    def __init__(self) -> None:
        super().__init__()
        self.setSortRole(Qt.UserRole)
        self._cat: Category | None = None
        self._text = ""

    def set_category(self, c: Category | None) -> None:
        self._cat = c
        self.invalidateFilter()

    def set_text(self, t: str) -> None:
        self._text = t.strip().lower()
        self.invalidateFilter()

    def filterAcceptsRow(self, row: int, parent) -> bool:  # noqa: N802
        f = self.sourceModel().record(row)
        if self._cat and f.category != self._cat:
            return False
        return not self._text or self._text in f.name.lower()


class Inspector(Card):
    """Right-hand details panel. Phase 3 adds hashing and metadata extraction."""

    def __init__(self) -> None:
        super().__init__(18)
        self.setFixedWidth(300)
        self.lay.setSpacing(10)
        self._host = QVBoxLayout()
        self._host.setSpacing(10)
        self.lay.addLayout(self._host)
        self.lay.addStretch(1)
        self.clear()

    def _reset(self) -> None:
        while self._host.count():
            it = self._host.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

    def clear(self) -> None:
        self._reset()
        self._host.addWidget(EmptyState("files", "No selection", "Select a file to see its details."))

    def show_multi(self, recs: list[FileRecord]) -> None:
        self._reset()
        self._host.addWidget(label(f"{len(recs)} items selected", "section"))
        self._host.addWidget(label(f"{format_size(sum(r.size for r in recs))} in total", "caption"))
        self._host.addWidget(label("Bulk rename, move, copy and delete arrive in Phase 4.", "faint", wrap=True))

    def show_record(self, r: FileRecord) -> None:
        self._reset()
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
        for k, v in (("Size", f"{format_size(r.size)}  ({r.size:,} bytes)"), ("Kind", r.kind),
                     ("Created", format_date(r.created)), ("Modified", format_date(r.modified)),
                     ("Extension", f".{r.ext}" if r.ext else "—"), ("Location", r.folder),
                     ("SHA-256", "Calculated on demand — Phase 3")):
            self._host.addWidget(label(k.upper(), "overline"))
            val = label(v, "faint" if k == "SHA-256" else None, wrap=True)
            val.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self._host.addWidget(val)


class AllFilesPage(Page):
    def __init__(self) -> None:
        super().__init__("All Files", "Everything FileMind has indexed.", scroll=False,
                         actions=[Button("Scan Folder", "primary", "refresh").unavailable("Phase 2")])
        self.model = FilesModel(sd.FILES)
        self.proxy = FilesProxy()
        self.proxy.setSourceModel(self.model)

        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter by name")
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
        self.body.addLayout(bar)

        row = QHBoxLayout()
        row.setSpacing(14)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setSortingEnabled(True)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.horizontalHeader().setHighlightSections(False)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for i, w in ((1, 86), (2, 78), (3, 162)):
            self.table.horizontalHeader().setSectionResizeMode(i, QHeaderView.Interactive)
            self.table.setColumnWidth(i, w)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Interactive)
        self.table.setColumnWidth(4, 150)
        self.table.setIconSize(QSize(18, 18))
        self.table.sortByColumn(3, Qt.DescendingOrder)
        card = Card(8)
        card.lay.addWidget(self.table)
        row.addWidget(card, 1)
        self.inspector = Inspector()
        row.addWidget(self.inspector)
        self.body.addLayout(row, 1)

        self.filter.textChanged.connect(self._refilter)
        self.cat.currentIndexChanged.connect(self._refilter)
        self.table.selectionModel().selectionChanged.connect(self._on_select)
        self._update_count()

    def _refilter(self) -> None:
        self.proxy.set_text(self.filter.text())
        self.proxy.set_category(self.cat.currentData())
        self._update_count()

    def _update_count(self) -> None:
        n = self.proxy.rowCount()
        total = sum(self.model.record(self.proxy.mapToSource(self.proxy.index(i, 0)).row()).size for i in range(n))
        self.count.setText(f"{n:,} files · {format_size(total)}")

    def _on_select(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        recs = [self.model.record(self.proxy.mapToSource(i).row()) for i in rows]
        if not recs:
            self.inspector.clear()
        elif len(recs) == 1:
            self.inspector.show_record(recs[0])
        else:
            self.inspector.show_multi(recs)

    def select_file(self, file_id: int) -> None:
        self.filter.clear()
        self.cat.setCurrentIndex(0)
        for r in range(self.model.rowCount()):
            if self.model.record(r).id == file_id:
                idx = self.proxy.mapFromSource(self.model.index(r, 0))
                self.table.selectionModel().select(
                    idx, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
                self.table.scrollTo(idx, QAbstractItemView.PositionAtCenter)
                return

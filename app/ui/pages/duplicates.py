from __future__ import annotations

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QMenu, QMessageBox, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from app.core import dependencies, media
from app.core.duplicate_detector import build_removal_plan
from app.core.file_operations import recycle_bin_available, reveal_in_file_manager
from app.core.video_matcher import similar_groups
from app.database.models import DuplicateGroup
from app.ui.components.empty import no_data_card
from app.ui.components.page import Page
from app.ui.components.widgets import Button, Card, EmptyState, Notice, Segmented, StatTile, clear_layout, label
from app.ui.dialogs.review_dialog import ReviewDialog
from app.ui.state import AppState
from app.utils.helpers import format_date, format_size

SUBTITLES = {
    "identical": "Files with exactly the same content, confirmed by SHA-256. You choose what to remove — one copy always stays.",
    "similar": "The same video saved as different files — other name, format or quality. You choose what to remove — one copy always stays.",
}


def fmt_length(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


class DuplicatesPage(Page):
    """Two review modes sharing one safety model.

    Identical files: size → fingerprint → SHA-256 (core/duplicate_detector.py).
    Similar videos : length → frame fingerprints (core/video_matcher.py).
    One copy per group can never be marked, the plan is re-verified against the disk, a confirmation dialog is
    always shown, and removal is Recycle Bin only.
    """
    MAX_GROUPS = 300

    def __init__(self, state: AppState) -> None:
        self.find_btn = Button("Find Duplicates", "primary", "search")
        super().__init__("Duplicates", SUBTITLES["identical"], scroll=False, actions=[self.find_btn])
        self.state, self.db = state, state.db
        self.mode = "identical"
        self.groups: list[DuplicateGroup] = []
        self.last_result = None
        self.last_video = None
        self._sizes: dict[int, int] = {}
        self.find_btn.clicked.connect(self._find)
        self.find_btn.setEnabled(not state.busy)
        state.busy_changed.connect(self._busy)
        state.task_finished.connect(self._task_finished)

        self.mode_seg = Segmented([("identical", "Identical files"), ("similar", "Similar videos")], "identical")
        self.mode_seg.changed.connect(self._set_mode)
        seg_row = QHBoxLayout()
        seg_row.addWidget(self.mode_seg)
        seg_row.addStretch(1)
        self.body.addLayout(seg_row)

        host = QWidget()
        self.content = QVBoxLayout(host)
        self.content.setContentsMargins(0, 0, 0, 0)
        self.content.setSpacing(14)
        self.body.addWidget(host, 1)
        self.refresh()

    # -- mode / actions --------------------------------------------------------
    def _set_mode(self, mode: str) -> None:
        self.mode = mode
        self.find_btn.setText("Find Duplicates" if mode == "identical" else "Find Similar Videos")
        self.subtitle.setText(SUBTITLES[mode])
        self.refresh()

    def _find(self) -> None:
        if self.mode == "identical":
            self.state.start_duplicate_search()
            return
        if media.find_ffmpeg() is None:
            QMessageBox.warning(self, "ffmpeg is needed",
                                "Matching the same video across different files needs ffmpeg to read video "
                                "lengths and pictures. Nothing has been changed.\n\nInstall it, then restart FileMind:\n\n"
                                f"    {dependencies.install_hint([c for c in dependencies.COMPONENTS if c.import_name == 'imageio_ffmpeg'])}")
            return
        self.state.start_video_search()

    def _busy(self, busy: bool) -> None:
        self.find_btn.setEnabled(not busy)
        if hasattr(self, "review_btn"):
            self._summarise()

    def _task_finished(self, kind: str, result) -> None:
        if kind == "duplicates":
            self.last_result = result
        elif kind == "videos":
            self.last_video = result
        elif kind == "trash" and result.failed:
            lines = "\n".join(f"• {f.name}: {why}" for f, why in result.failed[:6])
            QMessageBox.warning(self, "Some files could not be moved",
                                f"{len(result.failed)} file(s) were left where they are:\n\n{lines}")

    # -- refresh -----------------------------------------------------------------
    def refresh(self) -> None:
        clear_layout(self.content)
        self.groups, self._sizes = [], {}
        if hasattr(self, "review_btn"):
            del self.review_btn
        if self.db.stats()["count"] == 0:
            self.content.addWidget(no_data_card(self.state))
            return
        self.groups = (self.db.duplicate_groups(self.MAX_GROUPS) if self.mode == "identical"
                       else similar_groups(self.db, self.MAX_GROUPS))
        if not self.groups:
            self.content.addWidget(self._empty_card())
            return
        self._build_review()

    def _empty_card(self) -> Card:
        c = Card(0)
        c.setMinimumHeight(380)
        if self.mode == "identical":
            if self.last_result is not None:
                c.lay.addWidget(EmptyState("check", "No duplicates found",
                                           self.last_result.summary, "Search Again", self._find))
            else:
                c.lay.addWidget(EmptyState(
                    "copy", "Find duplicate files",
                    "FileMind groups files by size, then confirms matches with SHA-256, so only files that are "
                    "identical byte for byte are listed. Nothing changes until you review and confirm.",
                    "Find Duplicates", self._find))
        else:
            videos = self.db.video_counts()[0]
            if videos == 0:
                c.lay.addWidget(EmptyState("video", "No videos indexed", "Scan a folder that contains videos first."))
            elif self.last_video is not None:
                c.lay.addWidget(EmptyState("check", "No matching videos found", self.last_video.summary,
                                           "Search Again", self._find))
            else:
                c.lay.addWidget(EmptyState(
                    "video", "Find the same video saved twice",
                    f"Checks your {videos:,} videos for the same film or episode stored as different files — other "
                    "names, formats or quality — by comparing length and what is on screen. Files are never changed.",
                    "Find Similar Videos", self._find))
        return c

    # -- review UI -----------------------------------------------------------------
    def _build_review(self) -> None:
        similar = self.mode == "similar"
        tiles = QHBoxLayout()
        tiles.setSpacing(14)
        tiles.addWidget(StatTile("Duplicate groups" if not similar else "Sets of the same video",
                                 f"{len(self.groups):,}"), 1)
        tiles.addWidget(StatTile("Redundant files", f"{sum(len(g.files) - 1 for g in self.groups):,}"), 1)
        tiles.addWidget(StatTile("Potential savings", format_size(sum(g.recoverable for g in self.groups))), 1)
        self.content.addLayout(tiles)
        if similar:
            self.content.addWidget(Notice("These files aren’t byte-identical — they were matched by length and picture "
                                          "content. Check them before removing; one copy always stays."))

        tools = QHBoxLayout()
        tools.setSpacing(8)
        actions = ([("Select all but newest", lambda: self._auto("newest")),
                    ("Select all but oldest", lambda: self._auto("oldest"))] if not similar else
                   [("Keep the largest file", lambda: self._auto("largest")),
                    ("Keep the highest resolution", lambda: self._auto("resolution"))])
        for text, fn in actions:
            b = Button(text)
            b.clicked.connect(fn)
            tools.addWidget(b)
        clear = Button("Clear selection", "ghost")
        clear.clicked.connect(self._clear)
        tools.addWidget(clear)
        tools.addStretch(1)
        self.hint = label("", "caption")
        tools.addWidget(self.hint)
        self.content.addLayout(tools)

        cols = (["File", "Location", "Length", "Resolution", "Size", "Action"] if similar
                else ["File", "Location", "Size", "Modified", "Action"])
        self._act_col = len(cols) - 1
        self.tree = QTreeWidget()
        self.tree.setColumnCount(len(cols))
        self.tree.setHeaderLabels(cols)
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
        widths = (80, 100, 90, 90) if similar else (90, 150, 90)
        for i, w in enumerate(widths, start=2):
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

        info = self.db.video_info_map([f.id for g in self.groups for f in g.files]) if similar else {}
        self._res = {i: (w, h) for i, (_d, w, h) in info.items()}
        bold = QFont(self.font())
        bold.setWeight(QFont.DemiBold)
        for g in self.groups:
            head = (f"{g.files[0].name}  ·  {len(g.files)} copies of the same video  ·  {format_size(g.recoverable)} recoverable"
                    if similar else
                    f"{g.files[0].name}  ·  {len(g.files)} identical copies  ·  {format_size(g.size)} each")
            top = QTreeWidgetItem(self.tree, [head])
            top.setFirstColumnSpanned(True)
            top.setFont(0, bold)
            top.setFlags(Qt.ItemIsEnabled)
            for f in g.files:
                self._sizes[f.id] = f.size
                if similar:
                    d, w, hh = info.get(f.id, (0.0, 0, 0))
                    row = [f.name, f.folder, fmt_length(d), f"{w}×{hh}" if w else "—", format_size(f.size), "Keep"]
                else:
                    row = [f.name, f.folder, format_size(f.size), format_date(f.modified), "Keep"]
                it = QTreeWidgetItem(top, row)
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
            k.setText(self._act_col, "Remove" if k.checkState(0) == Qt.Checked else "Keep")
        self.tree.blockSignals(False)

    def _keeper(self, g: DuplicateGroup, how: str) -> int:
        idx = range(len(g.files))
        if how == "newest":
            return max(idx, key=lambda i: g.files[i].modified)
        if how == "oldest":
            return min(idx, key=lambda i: g.files[i].modified)
        if how == "resolution":
            return max(idx, key=lambda i: (self._res.get(g.files[i].id, (0, 0))[0] * self._res.get(g.files[i].id, (0, 0))[1],
                                           g.files[i].size))
        return max(idx, key=lambda i: g.files[i].size)                     # largest

    def _auto(self, how: str) -> None:
        self.tree.blockSignals(True)
        for gi, g in enumerate(self.groups):
            top = self.tree.topLevelItem(gi)
            keep = self._keeper(g, how)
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
        sel = self._selections()
        n = sum(len(ids) for _g, ids in sel)
        size = sum(self._sizes.get(i, 0) for _g, ids in sel for i in ids)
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

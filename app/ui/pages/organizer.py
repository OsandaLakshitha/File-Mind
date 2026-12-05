from __future__ import annotations

import logging
import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QMessageBox,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from app.core.file_operations import reveal_in_file_manager
from app.core.organizer import OrganizePlan, plan_organize
from app.core.scanner import ProtectedPathError
from app.ui.components.page import Page
from app.ui.components.widgets import (Button, Card, ElidedLabel, EmptyState, IconLabel, Notice, clear_layout, label)
from app.ui.dialogs.bulk_dialogs import PreviewDialog
from app.ui.state import AppState
from app.ui.theme import qcolor, theme
from app.utils.config import get_settings
from app.utils.helpers import format_size, relative_time

log = logging.getLogger(__name__)
KIND_ICON = {"organize": "layers", "move": "folder-open", "copy": "copy", "rename": "files",
             "categorize": "grid", "trash": "trash"}


def same_path(a: str, b: str) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


class OrganizerPage(Page):
    """Proposes where each loose file in ONE folder should go. The folder is shown at the top and defaults to the
    folder you scanned most recently. Nothing moves until you approve it row by row and confirm; the sorted
    subfolders are always created INSIDE that folder, and every batch can be undone."""

    def __init__(self, state: AppState) -> None:
        self.pick_btn = Button("Choose Folder…", "default", "folder-open")
        super().__init__("Smart Organizer", "Sorts the loose files in a folder into subfolders by type "
                         "(Documents, Images, Videos…) created inside that same folder. You approve every move, "
                         "and you can undo it.", scroll=True, actions=[self.pick_btn])
        self.state, self.db = state, state.db
        self._explicit = False                     # True once the user picked a folder themselves
        self._extra: list[str] = []                # folders picked via the dialog this session
        self.folder = self._preferred()
        self.plan: OrganizePlan | None = None
        self.table = None
        self.pick_btn.clicked.connect(self._pick)
        state.busy_changed.connect(lambda _b: self._sync_buttons())

        bar = QHBoxLayout()
        bar.setSpacing(10)
        bar.addWidget(IconLabel("folder", "text2", 16))
        bar.addWidget(label("Folder to organize", "rowTitle"))
        self.combo = QComboBox()
        self.combo.setMinimumWidth(420)
        self.combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo.setMinimumContentsLength(40)
        bar.addWidget(self.combo, 1)
        self.show_btn = Button("Show", "ghost", "folder-open")
        self.show_btn.setToolTip("Open this folder in Explorer")
        self.show_btn.clicked.connect(lambda: reveal_in_file_manager(self.folder))
        bar.addWidget(self.show_btn)
        refresh = Button("Refresh", "ghost", "refresh")
        refresh.clicked.connect(self.refresh)
        bar.addWidget(refresh)
        self.body.addLayout(bar)
        self._rebuild_combo()
        self.combo.currentIndexChanged.connect(self._combo_changed)

        host = QWidget()
        self.content = QVBoxLayout(host)
        self.content.setContentsMargins(0, 0, 0, 0)
        self.content.setSpacing(14)
        self.body.addWidget(host)
        self.history = Card(12)
        self.history.lay.setSpacing(0)
        self.body.addWidget(self.history)
        self.body.addStretch(1)
        self.refresh()

    # -- which folder? --------------------------------------------------------------
    def _choices(self) -> list[tuple[str, str]]:
        """(label, path): recent scans first, then the Settings default, then folders picked this session."""
        out: list[tuple[str, str]] = []

        def add(tag: str, path: str) -> None:
            if path and os.path.isdir(path) and not any(same_path(path, p) for _t, p in out):
                out.append((tag, path))
        for i, root in enumerate(self.db.recent_scan_roots(5)):
            add("Last scanned" if i == 0 else "Scanned earlier", root)
        add("Default folder (Settings)", get_settings().default_scan_dir)
        for p in self._extra:
            add("Chosen", p)
        return out

    def _preferred(self) -> str:
        ch = self._choices()
        return ch[0][1] if ch else get_settings().default_scan_dir

    def _rebuild_combo(self) -> None:
        self.combo.blockSignals(True)
        self.combo.clear()
        choices = self._choices()
        if not any(same_path(self.folder, p) for _t, p in choices):
            choices.append(("Chosen", self.folder))
        for tag, path in choices:
            self.combo.addItem(f"{tag}  ·  {path}", path)
        for i, (_t, path) in enumerate(choices):
            if same_path(path, self.folder):
                self.combo.setCurrentIndex(i)
        self.combo.setToolTip(self.folder)
        self.combo.blockSignals(False)

    def _combo_changed(self, _i: int) -> None:
        path = self.combo.currentData()
        if path and not same_path(path, self.folder):
            self.folder, self._explicit = path, True
            self.refresh()

    def on_show(self) -> None:
        """Called whenever the page is opened: follow the most recent scan unless the user chose a folder."""
        if not self._explicit and not self.state.busy:
            pref = self._preferred()
            if not same_path(pref, self.folder):
                self.folder = pref
                self.refresh()
                return
        self._rebuild_combo()

    def _pick(self) -> None:
        p = QFileDialog.getExistingDirectory(self, "Choose a folder to organize", self.folder)
        if p:
            p = os.path.abspath(p)
            if not any(same_path(p, x) for x in self._extra):
                self._extra.append(p)
            self.folder, self._explicit = p, True
            self.refresh()

    # -- plan ------------------------------------------------------------------------
    def refresh(self) -> None:
        clear_layout(self.content)
        self.plan = None
        self.table = None
        self._rebuild_combo()
        try:
            if not os.path.isdir(self.folder):
                raise FileNotFoundError(self.folder)
            settings = get_settings()
            paths = [e.path for e in os.scandir(self.folder) if e.is_file(follow_symlinks=False)]
            self.plan = plan_organize(self.folder, settings.destinations, settings.conflict_behavior,
                                      self.db.manual_categories(paths))
        except ProtectedPathError as exc:
            self._message("shield", "This folder can’t be organized", str(exc))
        except OSError as exc:
            self._message("folder-open", "Choose a folder to organize",
                          f"FileMind couldn’t read “{self.folder}” ({exc.strerror or exc}). Pick another folder.")
        else:
            self._build()
        self._build_history()

    def _message(self, icon: str, title: str, text: str) -> None:
        c = Card(0)
        c.setMinimumHeight(300)
        c.lay.addWidget(EmptyState(icon, title, text, "Choose Folder…", self._pick))
        self.content.addWidget(c)

    def _build(self) -> None:
        plan = self.plan
        base = os.path.basename(plan.folder.rstrip("\\/")) or plan.folder
        if not plan.rows:
            c = Card(0)
            c.setMinimumHeight(260)
            why = [f"The Organizer sorts loose files that sit directly inside “{base}” — it does not look "
                   "inside subfolders."]
            if plan.subfolders:
                why.append(f"“{base}” has {plan.subfolders} subfolder{'s' if plan.subfolders != 1 else ''} "
                           "and no loose files, so there is nothing to sort. Try a messier folder such as Downloads.")
            if plan.ignored:
                why.append(f"{len(plan.ignored)} item{'s were' if len(plan.ignored) != 1 else ' was'} skipped "
                           "(unfinished downloads, temp or system files, or files changed in the last minute).")
            c.lay.addWidget(EmptyState("check", "Nothing to organize here", " ".join(why),
                                       "Choose Another Folder…", self._pick))
            self.content.addWidget(c)
            return

        ready = [r for r in plan.rows if r.approvable]
        counts: dict[str, int] = {}
        for r in ready:
            counts[r.folder_name] = counts.get(r.folder_name, 0) + 1
        self.content.addWidget(Notice(
            f"{len(ready)} file{'s' if len(ready) != 1 else ''} in “{base}” can be sorted into {len(counts)} "
            f"new subfolder{'s' if len(counts) != 1 else ''} inside it: "
            + "  ·  ".join(f"{k} ({n})" for k, n in sorted(counts.items()))
            + ".  Tick the files you agree with (or press Approve all), then press Move Approved Files. "
            "Nothing moves before that. These are folders named after the file type — not your Windows "
            "Documents or Pictures folders."))

        tools = QHBoxLayout()
        tools.setSpacing(8)
        a, b = Button("Approve all"), Button("Clear approvals", "ghost")
        a.clicked.connect(lambda: self._set_all(True))
        b.clicked.connect(lambda: self._set_all(False))
        tools.addWidget(a)
        tools.addWidget(b)
        tools.addStretch(1)
        self.hint = label("Tick files, or press Approve all →", "faint")
        tools.addWidget(self.hint)
        self.summary = label("", "caption")
        self.summary.setMinimumWidth(120)
        self.summary.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        tools.addWidget(self.summary)
        self.go_btn = Button("Move Approved Files", "primary", "check")
        self.go_btn.clicked.connect(self._execute)
        tools.addWidget(self.go_btn)
        self.content.addLayout(tools)

        t = QTableWidget(len(plan.rows), 4)
        self.table = t
        t.setHorizontalHeaderLabels(["File", "Size", f"Will be moved to (inside “{base}”)", "Note"])
        t.verticalHeader().hide()
        t.setShowGrid(False)
        t.setSelectionMode(QAbstractItemView.NoSelection)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.verticalHeader().setDefaultSectionSize(38)
        t.setMinimumHeight(min(560, 38 * len(plan.rows) + 40))
        h = t.horizontalHeader()
        h.setHighlightSections(False)
        h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        h.setSectionResizeMode(3, QHeaderView.Stretch)
        for i, w in ((1, 90), (2, 260)):
            h.setSectionResizeMode(i, QHeaderView.Interactive)
            t.setColumnWidth(i, w)
        faint = theme().c["text3"]
        for r, row in enumerate(plan.rows):
            it = QTableWidgetItem(row.name)
            it.setToolTip(row.src)
            if row.approvable:
                it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                it.setCheckState(Qt.Unchecked)                       # never pre-approved
            else:
                it.setFlags(Qt.ItemIsEnabled)
                it.setForeground(QBrush(qcolor(faint)))
            t.setItem(r, 0, it)
            sz = QTableWidgetItem(format_size(row.size))
            sz.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            t.setItem(r, 1, sz)
            dest = QTableWidgetItem(f"{base}\\{row.folder_name}\\")
            dest.setToolTip(os.path.dirname(row.dst))                # the real, full destination folder
            t.setItem(r, 2, dest)
            note = QTableWidgetItem(row.note)
            if row.note:
                note.setForeground(QBrush(qcolor(theme().c["warning"])))
            t.setItem(r, 3, note)
        card = Card(8)
        card.lay.addWidget(t)
        self.content.addWidget(card)
        if plan.ignored:
            ig = label(f"{len(plan.ignored)} item{'s' if len(plan.ignored) != 1 else ''} ignored: folders, system files, "
                       "temp files and downloads still in progress.", "faint")
            ig.setToolTip("\n".join(f"{n} — {why}" for n, why in plan.ignored[:40]))
            self.content.addWidget(ig)
        t.itemChanged.connect(lambda _i: self._summarise())
        self._summarise()

    # -- approvals -----------------------------------------------------------------
    def _approved(self):
        if self.table is None or self.plan is None:
            return []
        return [row for r, row in enumerate(self.plan.rows)
                if row.approvable and self.table.item(r, 0).checkState() == Qt.Checked]

    def _set_all(self, on: bool) -> None:
        self.table.blockSignals(True)
        for r, row in enumerate(self.plan.rows):
            if row.approvable:
                self.table.item(r, 0).setCheckState(Qt.Checked if on else Qt.Unchecked)
        self.table.blockSignals(False)
        self._summarise()

    def _summarise(self) -> None:
        n = len(self._approved())
        total = sum(r.approvable for r in self.plan.rows)
        self.summary.setText(f"{n} of {total} approved")
        self.hint.setVisible(n == 0)
        self.go_btn.setToolTip("" if n else "Tick at least one file first")
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        if self.table is not None and hasattr(self, "go_btn"):
            try:
                self.go_btn.setEnabled(bool(self._approved()) and not self.state.busy)
            except RuntimeError:
                pass
        self.pick_btn.setEnabled(not self.state.busy)
        self.combo.setEnabled(not self.state.busy)

    def _execute(self) -> None:
        rows = self._approved()
        if not rows:
            return
        settings = get_settings()
        folder = self.plan.folder
        if settings.confirm_moves:
            groups: dict[str, int] = {}
            for r in rows:
                groups[r.folder_name] = groups.get(r.folder_name, 0) + 1
            summary = "  ·  ".join(f"{n} to {name}" for name, n in sorted(groups.items()))
            dlg = PreviewDialog(self, "Review before moving", f"Move {len(rows):,} file{'s' if len(rows) != 1 else ''}?",
                                f"{summary}.  New subfolders are created inside {folder}. Nothing is overwritten, "
                                "and you can undo this afterwards.",
                                ["File", "Will be moved to", "Note"],
                                [(r.name, os.path.relpath(r.dst, folder), r.note) for r in rows],
                                f"Move {len(rows):,} Files", "check")
            if not dlg.exec():
                return
        self.state.start_operation("organize", f"Organized {folder}", [r.to_item() for r in rows],
                                   settings.conflict_behavior)

    # -- history / undo ----------------------------------------------------------------
    def _build_history(self) -> None:
        clear_layout(self.history.lay)
        t = label("History", "section")
        t.setContentsMargins(8, 8, 0, 4)
        self.history.lay.addWidget(t)
        batches = self.db.recent_batches(8)
        if not batches:
            empty = EmptyState("undo", "No completed operations",
                               "Moves, renames and copies you approve are recorded here, with an Undo option.")
            empty.setMinimumHeight(190)
            self.history.lay.addWidget(empty)
            return
        for b in batches:
            row = QWidget()
            lay = QHBoxLayout(row)
            lay.setContentsMargins(8, 8, 8, 8)
            lay.setSpacing(12)
            lay.addWidget(IconLabel(KIND_ICON.get(b.kind, "files"), "accent", 18))
            col = QVBoxLayout()
            col.setSpacing(0)
            col.addWidget(ElidedLabel(b.title, "rowTitle"))
            col.addWidget(ElidedLabel(f"{b.total:,} item{'s' if b.total != 1 else ''}  ·  {relative_time(b.created)}", "caption"))
            lay.addLayout(col, 1)
            where = self._batch_location(b)
            if where:
                s = Button("Show", "ghost", "folder-open")
                s.setToolTip(where)
                s.clicked.connect(lambda _=False, p=where: reveal_in_file_manager(p))
                lay.addWidget(s)
            if b.undone:
                lay.addWidget(label("Undone", "caption"))
            elif not b.undoable:
                lay.addWidget(label("Restore from the Recycle Bin", "caption"))
            else:
                u = Button("Undo", "default", "undo")
                u.setEnabled(not self.state.busy)
                self.state.busy_changed.connect(lambda busy, btn=u: self._safe_enable(btn, not busy))
                u.clicked.connect(lambda _=False, bid=b.id, title=b.title: self._undo(bid, title))
                lay.addWidget(u)
            self.history.lay.addWidget(row)

    def _batch_location(self, b) -> str:
        """A path the user can open to see what the batch did (first moved/copied file)."""
        if b.kind not in ("organize", "move", "copy", "rename"):
            return ""
        for op in self.db.batch_ops(b.id):
            if op.kind in ("move", "copy", "rename") and os.path.exists(op.dst):
                return op.dst
        return ""

    @staticmethod
    def _safe_enable(btn, on: bool) -> None:
        try:
            btn.setEnabled(on)
        except RuntimeError:
            pass

    def _undo(self, batch_id: int, title: str) -> None:
        ask = QMessageBox(self)
        ask.setIcon(QMessageBox.Question)
        ask.setWindowTitle("Undo operation")
        ask.setText(f"Undo “{title}”?")
        ask.setInformativeText("Files are moved back to where they were. Anything you changed since is left alone "
                               "and reported.")
        ask.setStandardButtons(QMessageBox.Cancel | QMessageBox.Yes)
        ask.setDefaultButton(QMessageBox.Cancel)
        ask.button(QMessageBox.Yes).setText("Undo")
        if ask.exec() == QMessageBox.Yes:
            self.state.start_undo(batch_id)

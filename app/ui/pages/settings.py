from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QSize, QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QComboBox, QFileDialog, QFrame, QHBoxLayout, QLineEdit, QListWidget, QLabel, QMessageBox, QPlainTextEdit,
                               QScrollArea, QSpinBox, QStackedWidget, QVBoxLayout, QWidget, QGridLayout)

from app.core import dependencies
from app.ui.components.page import Page
from app.ui.components.widgets import Button, Card, Segmented, Switch, divider, label
from app.ui.theme import theme
from app.utils.config import (APP_NAME, APP_VERSION, DEFAULT_DESTINATIONS, data_dir, database_path, get_settings,
                              logs_dir, save_settings)


def setting_row(title: str, desc: str, control: QWidget, stacked: bool = False) -> QWidget:
    w = QWidget()
    lay = QVBoxLayout(w) if stacked else QHBoxLayout(w)
    lay.setContentsMargins(0, 12, 0, 12)
    lay.setSpacing(10 if stacked else 24)
    col = QVBoxLayout()
    col.setSpacing(2)
    col.addWidget(label(title, "rowTitle"))
    if desc:
        col.addWidget(label(desc, "caption", wrap=True))
    lay.addLayout(col, 1)
    if stacked and isinstance(control, QLabel):
        lay.addWidget(control)          # wrapped text needs the full width to size itself correctly
    else:
        lay.addWidget(control, 0, Qt.AlignVCenter if not stacked else Qt.AlignLeft)
    if stacked:
        control.setSizePolicy(control.sizePolicy().horizontalPolicy(), control.sizePolicy().verticalPolicy())
    return w


def group(*rows: QWidget) -> Card:
    c = Card(20)
    c.lay.setSpacing(0)
    for i, r in enumerate(rows):
        if i:
            c.lay.addWidget(divider())
        c.lay.addWidget(r)
    return c


def open_folder(path: Path) -> None:
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


class SettingsPage(Page):
    theme_requested = None  # set by main window (callable)

    SECTIONS = ["General", "Scanning", "Organization", "Privacy", "Application"]

    def __init__(self, on_theme, state) -> None:
        super().__init__("Settings", "Changes are saved automatically.", scroll=False)
        self._on_theme = on_theme
        self.state = state
        self.s = get_settings()
        row = QHBoxLayout()
        row.setSpacing(24)
        self.nav = QListWidget()
        self.nav.setObjectName("settingsNav")
        self.nav.setFixedWidth(170)
        self.nav.addItems(self.SECTIONS)
        row.addWidget(self.nav)
        self.stack = QStackedWidget()
        for build in (self._general, self._scanning, self._organization, self._privacy, self._application):
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setFrameShape(QScrollArea.NoFrame)
            host = QWidget()
            host.setObjectName("pageHost")
            v = QVBoxLayout(host)
            v.setContentsMargins(0, 0, 12, 24)
            v.setSpacing(16)
            build(v)
            v.addStretch(1)
            area.setWidget(host)
            self.stack.addWidget(area)
        row.addWidget(self.stack, 1)
        self.body.addLayout(row, 1)
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.setCurrentRow(0)

    # -- sections ----------------------------------------------------------
    def _general(self, v: QVBoxLayout) -> None:
        seg = Segmented([("light", "Light"), ("dark", "Dark"), ("system", "System")], self.s.theme)
        seg.changed.connect(self._set_theme)
        self.theme_seg = seg

        startup = QComboBox()
        startup.addItem("Open Home", "home")
        startup.addItem("Reopen last page", "last")
        startup.setCurrentIndex(0 if self.s.startup_page == "home" else 1)
        startup.currentIndexChanged.connect(lambda _: self._save(startup_page=startup.currentData()))

        d = QLineEdit(self.s.default_scan_dir)
        d.setReadOnly(True)
        d.setMinimumWidth(260)
        browse = Button("Choose…")

        def pick() -> None:
            p = QFileDialog.getExistingDirectory(self, "Default scan directory", d.text())
            if p:
                d.setText(p)
                self._save(default_scan_dir=p)
        browse.clicked.connect(pick)
        box = QWidget()
        h = QHBoxLayout(box)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(d, 1)
        h.addWidget(browse)
        v.addWidget(group(
            setting_row("Appearance", "Match your system or choose a theme.", seg),
            setting_row("On startup", "Which page FileMind shows when it opens.", startup),
            setting_row("Default scan directory", "Where the folder pickers start, and the Organizer’s fallback when you haven’t scanned anything.", box, stacked=True),
        ))

    def _scanning(self, v: QVBoxLayout) -> None:
        ex = QPlainTextEdit(self.s.exclusions)
        ex.setFixedHeight(110)
        ex.textChanged.connect(lambda: self._save(exclusions=ex.toPlainText()))
        mx = QSpinBox()
        mx.setRange(1, 500)
        mx.setSuffix(" MB")
        mx.setValue(self.s.max_index_size_mb)
        mx.setButtonSymbols(QSpinBox.NoButtons)
        mx.setFixedWidth(90)
        mx.valueChanged.connect(lambda n: self._save(max_index_size_mb=n))
        bg = Switch(False)
        bg.setEnabled(False)
        bg.setToolTip("Not implemented yet — live file watching arrives in Phase 5")
        ic = Switch(self.s.index_contents)
        ic.toggled.connect(lambda on: self._save(index_contents=on))
        v.addWidget(group(
            setting_row("Exclusion rules", "One folder or file name per line. System folders are always skipped.", ex, stacked=True),
            setting_row("Maximum file size for content indexing", "Larger documents are listed but their text is not indexed.", mx),
            setting_row("Index document contents after scanning", "Makes PDF, DOCX and TXT text searchable in Smart Search.", ic),
            setting_row("Keep the index current in the background", "Live file watching is not built yet (Phase 5).", bg),
        ))

    def _organization(self, v: QVBoxLayout) -> None:
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        self.dest_edits: dict[str, QLineEdit] = {}
        for i, (key, default) in enumerate(DEFAULT_DESTINATIONS.items()):
            grid.addWidget(label(key.capitalize(), "caption"), i, 0)
            e = QLineEdit(self.s.destinations.get(key, default))
            e.editingFinished.connect(lambda k=key, ed=e: self._save_dest(k, ed))
            grid.addWidget(e, i, 1)
            self.dest_edits[key] = e
        grid.setColumnStretch(1, 1)
        gw = QWidget()
        gw.setLayout(grid)

        conflict = QComboBox()
        for k, t in (("keep_both", "Keep both (rename the new file)"), ("skip", "Skip the file")):
            conflict.addItem(t, k)
        conflict.setCurrentIndex(max(0, conflict.findData(self.s.conflict_behavior)))
        conflict.currentIndexChanged.connect(lambda _: self._save(conflict_behavior=conflict.currentData()))
        cm = Switch(self.s.confirm_moves)
        cm.toggled.connect(lambda on: self._save(confirm_moves=on))
        cd = Switch(True)
        cd.setEnabled(False)
        cd.setToolTip("Deleting always requires confirmation")
        v.addWidget(group(
            setting_row("Destination folders", "Folder names created inside the folder you organize.", gw, stacked=True),
            setting_row("When a file name already exists", "FileMind never overwrites a file. The preview always shows what will happen.", conflict),
            setting_row("Confirm before moving files", "Show a summary before approved moves run.", cm),
            setting_row("Confirm before deleting", "Always on. This protects you from accidental data loss.", cd),
        ))

    def _privacy(self, v: QVBoxLayout) -> None:
        lo = Switch(True)
        lo.setEnabled(False)
        lo.setToolTip("FileMind has no network features")
        db = label(str(database_path()), "mono", wrap=True)
        db.setTextInteractionFlags(Qt.TextSelectableByMouse)
        show = Button("Show in Explorer", "default", "folder-open")
        show.clicked.connect(lambda: open_folder(data_dir()))
        box = QWidget()
        h = QHBoxLayout(box)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(db, 1)
        h.addWidget(show)
        v.addWidget(group(
            setting_row("Local-only processing", "File contents and metadata never leave this computer.", lo),
            setting_row("Database location", "", box, stacked=True),
            setting_row("Clear indexed data", "Removes the search index and scan history. Your files are not touched.",
                        self._clear_button()),
        ))

    def _application(self, v: QVBoxLayout) -> None:
        logs = Button("Open logs folder", "default", "folder-open")
        logs.clicked.connect(lambda: open_folder(logs_dir()))
        about = label(f"{APP_NAME} is a local-first file manager that organizes, searches and cleans your files "
                      "without sending anything off your computer.", "caption", wrap=True)
        parts = []
        for comp in dependencies.COMPONENTS:
            parts.append(f"{'✓' if comp.available else '✗ missing'}  {comp.pip_name} — {comp.purpose}")
        lacking = dependencies.missing()
        comps = label("\n".join(parts) + (f"\n\nTo fix, run in your FileMind environment:\n{dependencies.install_hint(lacking)}\n"
                                         "then restart FileMind." if lacking else ""), "caption", wrap=True)
        comps.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(group(
            setting_row("Version", f"{APP_NAME} {APP_VERSION} (Phase 3 preview) · Python {sys.version.split()[0]}", QWidget()),
            setting_row("Components", "Optional packages FileMind uses for some features.", comps, stacked=True),
            setting_row("About FileMind", "", about, stacked=True),
            setting_row("Logs", "Diagnostic logs are stored locally.", logs),
        ))

    def _clear_button(self) -> Button:
        b = Button("Clear…", "danger", "trash")
        b.setEnabled(not self.state.busy)
        self.state.busy_changed.connect(lambda busy: b.setEnabled(not busy))

        def ask() -> None:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle("Clear indexed data")
            box.setText("Clear the index and scan history?")
            box.setInformativeText("FileMind will forget what it has scanned. Your files are not touched, "
                                   "and you can scan again at any time.")
            box.setStandardButtons(QMessageBox.Cancel | QMessageBox.Yes)
            box.setDefaultButton(QMessageBox.Cancel)
            box.button(QMessageBox.Yes).setText("Clear Data")
            if box.exec() == QMessageBox.Yes:
                self.state.clear_data()
        b.clicked.connect(ask)
        return b

    # -- persistence -------------------------------------------------------
    def _save(self, **kw) -> None:
        for k, val in kw.items():
            setattr(self.s, k, val)
        save_settings()

    def _save_dest(self, key: str, edit: QLineEdit) -> None:
        text = edit.text().strip().strip("\\/") or DEFAULT_DESTINATIONS[key]
        bad = any(ch in text for ch in '<>:"|?*')
        if bad:
            text = DEFAULT_DESTINATIONS[key]
        edit.setText(text)
        self.s.destinations[key] = text
        save_settings()

    def _set_theme(self, mode: str) -> None:
        self._save(theme=mode)
        self._on_theme(mode)

    def sync_theme_control(self) -> None:
        self.theme_seg.set_current(self.s.theme)

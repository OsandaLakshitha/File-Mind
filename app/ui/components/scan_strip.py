"""Thin status strip shown under the top bar while scanning and after a scan finishes."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QTimer, QVariantAnimation, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from app.ui.components.widgets import Button, ElidedLabel, IconLabel
from app.ui.state import AppState
from app.ui.theme import qcolor, theme
from app.utils.helpers import format_size


class IndeterminateBar(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(3)
        self._t = 0.0
        self._anim = QVariantAnimation(self, duration=1500, startValue=0.0, endValue=1.0, loopCount=-1,
                                       easingCurve=QEasingCurve.InOutSine)
        self._anim.valueChanged.connect(self._tick)

    def _tick(self, v) -> None:
        self._t = float(v)
        self.update()

    def start(self) -> None:
        self._anim.start()

    def stop(self) -> None:
        self._anim.stop()
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        c = theme().c
        p = QPainter(self)
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor(c["border"]))
        p.drawRect(self.rect())
        if self._anim.state() == QVariantAnimation.Running:
            w = self.width() * 0.28
            x = -w + (self.width() + w) * self._t
            p.setBrush(qcolor(c["accent"]))
            p.drawRoundedRect(x, 0, w, 3, 1.5, 1.5)


class ScanStrip(QFrame):
    def __init__(self, state: AppState) -> None:
        super().__init__()
        self.state = state
        self.setObjectName("scanStrip")
        self.hide()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        row = QHBoxLayout()
        row.setContentsMargins(32, 8, 20, 8)
        row.setSpacing(10)
        self.icon = IconLabel("refresh", "accent", 16)
        self.text = ElidedLabel("")
        self.cancel = Button("Cancel", "ghost")
        self.cancel.clicked.connect(state.cancel_scan)
        row.addWidget(self.icon)
        row.addWidget(self.text, 1)
        row.addWidget(self.cancel)
        outer.addLayout(row)
        self.bar = IndeterminateBar()
        outer.addWidget(self.bar)
        self._hide_timer = QTimer(self, singleShot=True)
        self._hide_timer.timeout.connect(self.hide)
        state.scan_started.connect(self._started)
        state.scan_progress.connect(self._progress)
        state.scan_finished.connect(self._finished)
        state.scan_failed.connect(self._failed)

    def _show(self, icon: str, role: str, text: str, scanning: bool) -> None:
        self._hide_timer.stop()
        self.icon.set_icon(icon)
        self.icon._r = role
        self.icon._refresh()
        self.text.setText(text)
        self.cancel.setVisible(scanning)
        self.bar.setVisible(scanning)
        self.bar.start() if scanning else self.bar.stop()
        self.show()

    def _started(self, root: str) -> None:
        self._show("refresh", "accent", f"Scanning {root} …", True)

    def _progress(self, files: int, current: str) -> None:
        self.text.setText(f"Scanning  ·  {files:,} files  ·  {current}")

    def _finished(self, s) -> None:
        if s.status == "completed":
            msg = (f"Scan complete  ·  {s.seen:,} files ({format_size(s.bytes_seen)})  ·  {s.added:,} new  ·  "
                   f"{s.updated:,} updated  ·  {s.removed:,} removed")
            if s.errors:
                msg += f"  ·  {s.errors} folder{'s' if s.errors != 1 else ''} not accessible"
            self._show("check", "success", msg, False)
        elif s.status == "cancelled":
            self._show("info", "text2", f"Scan cancelled after {s.seen:,} files. Nothing was removed from your index.", False)
        else:
            self._show("info", "danger", f"Scan failed: {s.error}", False)
        self._hide_timer.start(10_000)

    def _failed(self, message: str) -> None:
        self._show("info", "danger", message, False)
        self._hide_timer.start(12_000)


def make_scan_button(state: AppState, text: str = "Scan Folder") -> Button:
    b = Button(text, "primary", "refresh")
    b.clicked.connect(lambda: state.choose_and_scan(b))
    b.setEnabled(not state.scanning)
    state.scan_started.connect(lambda _r: b.setEnabled(False))
    state.scan_finished.connect(lambda _s: b.setEnabled(True))
    state.scan_failed.connect(lambda _m: b.setEnabled(True))
    return b

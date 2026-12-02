"""Compact sidebar with animated hover / selection states."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QFont, QPainter
from PySide6.QtWidgets import QAbstractButton, QButtonGroup, QHBoxLayout, QVBoxLayout, QWidget

from app.ui import icons
from app.ui.components.widgets import IconLabel, label
from app.ui.theme import qcolor, theme
from app.utils.config import APP_VERSION


class NavItem(QAbstractButton):
    def __init__(self, key: str, text: str, icon_name: str) -> None:
        super().__init__()
        self.key, self._text, self._icon = key, text, icon_name
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(34)
        self._hover = 0.0
        self._sel = 1.0 if self.isChecked() else 0.0
        self._ah = QVariantAnimation(self, duration=130, easingCurve=QEasingCurve.OutCubic)
        self._ah.valueChanged.connect(lambda v: self._set("_hover", v))
        self._as = QVariantAnimation(self, duration=200, easingCurve=QEasingCurve.OutCubic)
        self._as.valueChanged.connect(lambda v: self._set("_sel", v))
        self.toggled.connect(lambda on: self._run(self._as, self._sel, 1.0 if on else 0.0))
        theme().changed.connect(self.update)

    def _set(self, attr: str, v) -> None:
        setattr(self, attr, float(v))
        self.update()

    @staticmethod
    def _run(anim: QVariantAnimation, a: float, b: float) -> None:
        anim.stop()
        anim.setStartValue(a)
        anim.setEndValue(b)
        anim.start()

    def enterEvent(self, e) -> None:  # noqa: N802
        self._run(self._ah, self._hover, 1.0)
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:  # noqa: N802
        self._run(self._ah, self._hover, 0.0)
        super().leaveEvent(e)

    def paintEvent(self, _e) -> None:  # noqa: N802
        c = theme().c
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        p.setPen(Qt.NoPen)
        if self._hover > 0:
            p.setBrush(qcolor(c["hover"], qcolor(c["hover"]).alphaF() * self._hover * (1 - self._sel)))
            p.drawRoundedRect(r, 8, 8)
        if self._sel > 0:
            p.setBrush(qcolor(c["accent_soft"], qcolor(c["accent_soft"]).alphaF() * self._sel))
            p.drawRoundedRect(r, 8, 8)
        sel = self._sel > 0.5
        p.drawPixmap(12, (self.height() - 18) // 2, icons.pixmap(self._icon, c["accent"] if sel else c["text2"], 18))
        f = QFont(self.font())
        f.setPixelSize(13)
        f.setWeight(QFont.DemiBold if sel else QFont.Medium)
        p.setFont(f)
        p.setPen(qcolor(c["text"] if sel else c["text2"] if self._hover < 0.5 else c["text"]))
        p.drawText(QRectF(40, 0, self.width() - 48, self.height()), Qt.AlignVCenter | Qt.AlignLeft, self._text)


class Sidebar(QWidget):
    selected = Signal(str)

    def __init__(self, groups: list[tuple[str | None, list[tuple[str, str, str]]]],
                 footer: list[tuple[str, str, str]]) -> None:
        super().__init__()
        self.setObjectName("sidebar")
        self.setFixedWidth(220)
        self._items: dict[str, NavItem] = {}
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 18, 12, 14)
        lay.setSpacing(2)

        brand = QHBoxLayout()
        brand.setContentsMargins(6, 0, 0, 14)
        brand.setSpacing(10)
        mark = IconLabel("folder", "#FFFFFF", 16)
        mark.setObjectName("brandMark")
        mark.setFixedSize(28, 28)
        mark.setAlignment(Qt.AlignCenter)
        mark.setStyleSheet("background:#3478F6;border-radius:8px;")
        brand.addWidget(mark)
        name = label("FileMind")
        name.setStyleSheet("font-size:15px;font-weight:600;")
        brand.addWidget(name, 1)
        lay.addLayout(brand)

        for title, items in groups:
            if title:
                o = label(title.upper(), "overline")
                o.setContentsMargins(12, 12, 0, 4)
                lay.addWidget(o)
            for key, text, ic in items:
                lay.addWidget(self._add(key, text, ic))
        lay.addStretch(1)
        for key, text, ic in footer:
            lay.addWidget(self._add(key, text, ic))
        lay.addSpacing(8)
        foot = QHBoxLayout()
        foot.setContentsMargins(12, 0, 0, 0)
        foot.setSpacing(6)
        foot.addWidget(IconLabel("shield", "text3", 14))
        foot.addWidget(label(f"Local only  ·  v{APP_VERSION}", "faint"), 1)
        lay.addLayout(foot)

    def _add(self, key: str, text: str, ic: str) -> NavItem:
        it = NavItem(key, text, ic)
        it.clicked.connect(lambda: self.selected.emit(key))
        self._group.addButton(it)
        self._items[key] = it
        return it

    def set_current(self, key: str, animate: bool = True) -> None:
        if key in self._items:
            it = self._items[key]
            it.setChecked(True)
            if not animate:
                it._as.stop()
                it._sel = 1.0
                it.update()

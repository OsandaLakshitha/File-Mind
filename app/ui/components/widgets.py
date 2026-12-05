"""Reusable building blocks that carry the FileMind visual language."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (QAbstractButton, QButtonGroup, QFrame, QHBoxLayout, QLabel, QLayout,
                               QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from app.ui import icons
from app.ui.theme import mix, qcolor, theme


def repolish(w: QWidget) -> None:
    w.style().unpolish(w)
    w.style().polish(w)
    w.update()


def label(text: str = "", role: str | None = None, wrap: bool = False) -> QLabel:
    lb = QLabel(text)
    if role:
        lb.setProperty("role", role)
    lb.setWordWrap(wrap)
    return lb


def clear_layout(layout: QLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            w = item.widget()
            w.hide()                 # deleteLater() alone leaves the old widget painted over the new content
            w.setParent(None)
            w.deleteLater()
        elif item.layout():
            clear_layout(item.layout())


def divider() -> QFrame:
    f = QFrame()
    f.setObjectName("divider")
    f.setFixedHeight(1)
    return f


class ElidedLabel(QLabel):
    """Single-line label that elides with an ellipsis instead of widening its layout."""

    def __init__(self, text: str = "", role: str | None = None) -> None:
        super().__init__()
        if role:
            self.setProperty("role", role)
        self._full = text
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(0)
        self._elide()

    def setText(self, text: str) -> None:  # noqa: N802
        self._full = text
        self._elide()

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self._elide()

    def _elide(self) -> None:
        w = self.width()
        shown = self.fontMetrics().elidedText(self._full, Qt.ElideRight, w) if w > 20 else self._full
        if shown != self.text():
            super().setText(shown)
        self.setToolTip(self._full if shown != self._full else "")


class IconLabel(QLabel):
    def __init__(self, name: str, role: str = "text2", size: int = 16) -> None:
        super().__init__()
        self._n, self._r, self._s = name, role, size
        self.setFixedSize(size, size)
        theme().changed.connect(self._refresh)
        self._refresh()

    def set_icon(self, name: str) -> None:
        self._n = name
        self._refresh()

    def _refresh(self) -> None:
        col = self._r if self._r.startswith("#") else theme().c[self._r]
        self.setPixmap(icons.pixmap(self._n, col, self._s))


class TintedIcon(QWidget):
    """Icon on a softly tinted rounded square (category colour language)."""

    def __init__(self, name: str, color: str, size: int = 32) -> None:
        super().__init__()
        self._n, self._c, self._s = name, color, size
        self.setFixedSize(size, size)

    def paintEvent(self, _e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor(self._c, 0.15))
        r = self._s * 0.26
        p.drawRoundedRect(QRectF(0, 0, self._s, self._s), r, r)
        isz = int(self._s * 0.54)
        p.drawPixmap((self._s - isz) // 2, (self._s - isz) // 2, icons.pixmap(self._n, self._c, isz))


class Button(QPushButton):
    def __init__(self, text: str = "", variant: str = "default", icon: str | None = None) -> None:
        super().__init__(text)
        self._variant, self._icon = variant, icon
        self.setProperty("variant", variant)
        self.setCursor(Qt.PointingHandCursor)
        self.setIconSize(QSize(16, 16))
        theme().changed.connect(self._refresh)
        self._refresh()

    def _refresh(self) -> None:
        if self._icon:
            c = theme().c
            col = c["on_accent"] if self._variant == "primary" else c["danger"] if self._variant == "danger" else c["text"]
            self.setIcon(icons.icon(self._icon, col, 16))

    def unavailable(self, until: str) -> "Button":
        """Mark a control whose feature is not built yet. Honest, never a fake button."""
        self.setEnabled(False)
        self.setCursor(Qt.ArrowCursor)
        self.setToolTip(f"Not implemented yet — arrives in {until}")
        return self


class Card(QFrame):
    def __init__(self, padding: int = 20) -> None:
        super().__init__()
        self.setObjectName("card")
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(padding, padding, padding, padding)
        self.lay.setSpacing(12)


class Notice(QFrame):
    def __init__(self, text: str) -> None:
        super().__init__()
        self.setObjectName("notice")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 14, 8)
        lay.setSpacing(10)
        lay.addWidget(IconLabel("info", "text2", 16), 0, Qt.AlignTop)
        lay.addWidget(label(text, "caption", wrap=True), 1)     # must wrap, or it widens the whole page


class Segmented(QFrame):
    changed = Signal(str)

    def __init__(self, options: list[tuple[str, str]], current: str) -> None:
        super().__init__()
        self.setObjectName("segmented")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(2)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[str, QPushButton] = {}
        for key, text in options:
            b = QPushButton(text)
            b.setCheckable(True)
            b.setProperty("segment", True)
            b.setCursor(Qt.PointingHandCursor)
            b.setChecked(key == current)
            b.clicked.connect(lambda _=False, k=key: self.changed.emit(k))
            self._group.addButton(b)
            lay.addWidget(b)
            self._buttons[key] = b

    def set_current(self, key: str) -> None:
        if key in self._buttons:
            self._buttons[key].setChecked(True)


class Switch(QAbstractButton):
    def __init__(self, checked: bool = False) -> None:
        super().__init__()
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(40, 24)
        self.setCursor(Qt.PointingHandCursor)
        self._t = 1.0 if checked else 0.0
        self._anim = QVariantAnimation(self, duration=150, easingCurve=QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._tick)
        self.toggled.connect(self._go)

    def _go(self, on: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._t)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def _tick(self, v) -> None:
        self._t = float(v)
        self.update()

    def paintEvent(self, _e) -> None:  # noqa: N802
        c = theme().c
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        col = mix(c["border_strong"], c["accent"], self._t)
        if not self.isEnabled():
            col.setAlphaF(0.45)
        p.setBrush(col)
        p.drawRoundedRect(QRectF(0, 2, 40, 20), 10, 10)
        p.setBrush(qcolor("#FFFFFF"))
        x = 3 + 16 * self._t
        p.drawEllipse(QRectF(x, 5, 14, 14))


class StatTile(QFrame):
    def __init__(self, title: str, value: str = "—", caption: str = "") -> None:
        super().__init__()
        self.setObjectName("card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(2)
        lay.addWidget(label(title, "caption"))
        self.value = label(value, "value")
        lay.addWidget(self.value)
        self.caption = label(caption, "faint")
        lay.addWidget(self.caption)

    def set(self, value: str, caption: str = "") -> None:
        self.value.setText(value)
        self.caption.setText(caption)


class ListRow(QFrame):
    clicked = Signal()

    def __init__(self, icon_name: str, color: str, title: str, subtitle: str = "", trailing: str = "",
                 clickable: bool = True, snippet_html: str = "") -> None:
        super().__init__()
        self.setObjectName("listRow")
        self.setProperty("clickable", clickable)
        if clickable:
            self.setCursor(Qt.PointingHandCursor)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 7, 10, 7)
        lay.setSpacing(12)
        lay.addWidget(TintedIcon(icon_name, color, 32))
        col = QVBoxLayout()
        col.setSpacing(0)
        col.addWidget(ElidedLabel(title, "rowTitle"))
        if subtitle:
            col.addWidget(ElidedLabel(subtitle, "caption"))
        if snippet_html:
            sn = label(snippet_html, "caption", wrap=True)
            sn.setTextFormat(Qt.RichText)
            col.addWidget(sn)
        lay.addLayout(col, 1)
        if trailing:
            t = label(trailing, "caption")
            t.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            lay.addWidget(t)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if self.property("clickable") and e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(e)


class EmptyState(QWidget):
    def __init__(self, icon_name: str, title: str, message: str, action_text: str | None = None,
                 on_action=None) -> None:
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignCenter)
        lay.setSpacing(6)
        lay.addWidget(TintedIcon(icon_name, "#8A8F99", 48), 0, Qt.AlignHCenter)
        lay.addSpacing(8)
        t = label(title, "section")
        t.setAlignment(Qt.AlignCenter)
        m = label(message, "caption", wrap=True)
        m.setAlignment(Qt.AlignCenter)
        m.setMaximumWidth(360)
        lay.addWidget(t)
        lay.addWidget(m, 0, Qt.AlignHCenter)
        if action_text and on_action:
            b = Button(action_text, "primary")
            b.clicked.connect(on_action)
            lay.addSpacing(10)
            lay.addWidget(b, 0, Qt.AlignHCenter)

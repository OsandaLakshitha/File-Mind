"""Restrained, hand-painted charts with gentle entrance animation and hover feedback."""
from __future__ import annotations

import math

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from app.ui.theme import qcolor, theme
from app.utils.helpers import format_size


class _Animated(QWidget):
    def __init__(self, duration: int = 650) -> None:
        super().__init__()
        self._p = 1.0
        self._anim = QVariantAnimation(self, duration=duration, startValue=0.0, endValue=1.0,
                                       easingCurve=QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._set_p)
        theme().changed.connect(self.update)

    def _set_p(self, v) -> None:
        self._p = float(v)
        self.update()

    def _play(self, animate: bool) -> None:
        self._anim.stop()
        if animate:
            self._p = 0.0
            self._anim.start()
        else:
            self._p = 1.0
        self.update()


class DonutChart(_Animated):
    def __init__(self) -> None:
        super().__init__(800)
        self.setMinimumSize(190, 190)
        self.setMouseTracking(True)
        self._data: list[tuple[str, float, str]] = []
        self._title, self._sub = "", ""
        self._hover = -1

    def set_data(self, data: list[tuple[str, float, str]], title: str, sub: str, animate: bool = True) -> None:
        self._data = [d for d in data if d[1] > 0]
        self._title, self._sub = title, sub
        self._play(animate)

    def _geometry(self) -> tuple[QRectF, float]:
        side = min(self.width(), self.height()) - 12
        return QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side), side * 0.13

    def paintEvent(self, _e) -> None:  # noqa: N802
        c = theme().c
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect, th = self._geometry()
        ring = rect.adjusted(th / 2 + 2, th / 2 + 2, -th / 2 - 2, -th / 2 - 2)
        p.setPen(QPen(qcolor(c["border"]), th, Qt.SolidLine, Qt.FlatCap))
        p.drawEllipse(ring)
        total = sum(d[1] for d in self._data) or 1
        start, gap = 90.0, 1.6 if len(self._data) > 1 else 0
        for i, (_, val, col) in enumerate(self._data):
            span = -(val / total) * 360 * self._p
            w = th + (4 if i == self._hover else 0)
            p.setPen(QPen(qcolor(col), w, Qt.SolidLine, Qt.FlatCap))
            sweep = span + gap * self._p if span < -gap else span
            p.drawArc(ring, int(start * 16), int(sweep * 16))
            start += span
        title, sub = self._title, self._sub
        if 0 <= self._hover < len(self._data):
            name, val, _ = self._data[self._hover]
            title, sub = format_size(val), name
        f = QFont(self.font())
        f.setPixelSize(22)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        p.setPen(qcolor(c["text"]))
        p.drawText(QRectF(rect.left(), rect.center().y() - 22, rect.width(), 28), Qt.AlignCenter, title)
        f.setPixelSize(12)
        f.setWeight(QFont.Normal)
        p.setFont(f)
        p.setPen(qcolor(c["text2"]))
        p.drawText(QRectF(rect.left(), rect.center().y() + 6, rect.width(), 18), Qt.AlignCenter, sub)

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        rect, th = self._geometry()
        d = e.position() - rect.center()
        r = math.hypot(d.x(), d.y())
        idx = -1
        if rect.width() / 2 - th - 8 <= r <= rect.width() / 2 + 4 and self._data:
            ang = (90 - math.degrees(math.atan2(-d.y(), d.x()))) % 360
            total, acc = sum(x[1] for x in self._data), 0.0
            for i, (_, v, _) in enumerate(self._data):
                acc += v / total * 360
                if ang <= acc:
                    idx = i
                    break
        if idx != self._hover:
            self._hover = idx
            self.update()

    def leaveEvent(self, _e) -> None:  # noqa: N802
        self._hover = -1
        self.update()


class HBarChart(_Animated):
    ROW = 30

    def __init__(self) -> None:
        super().__init__(600)
        self._rows: list[tuple[str, float, str, str]] = []

    def set_rows(self, rows: list[tuple[str, float, str, str]], animate: bool = True) -> None:
        """rows: (label, value, colour, value text)"""
        self._rows = rows
        self.setFixedHeight(max(1, len(rows)) * self.ROW)
        self._play(animate)

    def paintEvent(self, _e) -> None:  # noqa: N802
        c = theme().c
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self._rows:
            return
        lw, vw = min(190, int(self.width() * 0.42)), 78
        vmax = max(r[1] for r in self._rows) or 1
        track_l, track_r = lw + 10, self.width() - vw - 10
        for i, (name, val, col, text) in enumerate(self._rows):
            y = i * self.ROW
            p.setPen(qcolor(c["text"]))
            fm = p.fontMetrics()
            p.drawText(QRectF(0, y, lw, self.ROW), Qt.AlignVCenter | Qt.AlignLeft,
                       fm.elidedText(name, Qt.ElideMiddle, lw))
            track = QRectF(track_l, y + self.ROW / 2 - 4, max(track_r - track_l, 1), 8)
            p.setPen(Qt.NoPen)
            p.setBrush(qcolor(c["border"], 0.7))
            p.drawRoundedRect(track, 4, 4)
            w = max(track.width() * (val / vmax) * self._p, 0)
            if w > 0:
                p.setBrush(qcolor(col))
                p.drawRoundedRect(QRectF(track.left(), track.top(), max(w, 8), 8), 4, 4)
            p.setPen(qcolor(c["text2"]))
            p.drawText(QRectF(self.width() - vw, y, vw, self.ROW), Qt.AlignVCenter | Qt.AlignRight, text)


def _nice_max(v: float) -> float:
    if v <= 0:
        return 1
    mag = 10 ** math.floor(math.log10(v))
    for m in (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
        if m * mag >= v * 1.05:
            return m * mag
    return 10 * mag


class LineChart(_Animated):
    def __init__(self) -> None:
        super().__init__(900)
        self.setMinimumHeight(220)
        self.setMouseTracking(True)
        self._pts: list[tuple[str, float]] = []
        self._hover = -1

    def set_points(self, pts: list[tuple[str, float]], animate: bool = True) -> None:
        self._pts = pts
        self._play(animate)

    def _plot(self) -> QRectF:
        return QRectF(58, 14, self.width() - 58 - 16, self.height() - 14 - 28)

    def _xy(self, i: int, vmax: float, r: QRectF) -> QPointF:
        n = max(len(self._pts) - 1, 1)
        return QPointF(r.left() + i / n * r.width(), r.bottom() - self._pts[i][1] / vmax * r.height())

    def paintEvent(self, _e) -> None:  # noqa: N802
        if len(self._pts) < 2:
            return
        c = theme().c
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self._plot()
        vmax = _nice_max(max(v for _, v in self._pts))
        f = QFont(self.font())
        f.setPixelSize(11)
        p.setFont(f)
        for k in range(5):
            y = r.bottom() - k / 4 * r.height()
            p.setPen(QPen(qcolor(c["border"]), 1))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            p.setPen(qcolor(c["text3"]))
            p.drawText(QRectF(0, y - 9, r.left() - 8, 18), Qt.AlignRight | Qt.AlignVCenter, format_size(vmax * k / 4))
        step = max(1, math.ceil(len(self._pts) / 8))
        for i, (lab, _) in enumerate(self._pts):
            if i % step == 0 or i == len(self._pts) - 1:
                x = self._xy(i, vmax, r).x()
                p.drawText(QRectF(x - 24, r.bottom() + 6, 48, 16), Qt.AlignCenter, lab)
        line = QPainterPath(self._xy(0, vmax, r))
        for i in range(1, len(self._pts)):
            line.lineTo(self._xy(i, vmax, r))
        area = QPainterPath(line)
        area.lineTo(r.right(), r.bottom())
        area.lineTo(r.left(), r.bottom())
        area.closeSubpath()
        p.save()
        p.setClipRect(QRectF(0, 0, r.left() + r.width() * self._p + 2, self.height()))
        p.setPen(Qt.NoPen)
        p.setBrush(qcolor(c["accent"], 0.09))
        p.drawPath(area)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(qcolor(c["accent"]), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(line)
        p.restore()
        if self._hover >= 0 and self._p >= 1:
            pt = self._xy(self._hover, vmax, r)
            p.setPen(QPen(qcolor(c["border_strong"]), 1, Qt.DashLine))
            p.drawLine(QPointF(pt.x(), r.top()), QPointF(pt.x(), r.bottom()))
            p.setPen(QPen(qcolor(c["surface"]), 2))
            p.setBrush(qcolor(c["accent"]))
            p.drawEllipse(pt, 5, 5)
            lab, val = self._pts[self._hover]
            text = f"{lab}  ·  {format_size(val)}"
            tw = p.fontMetrics().horizontalAdvance(text) + 20
            box = QRectF(min(max(pt.x() - tw / 2, r.left()), r.right() - tw), max(pt.y() - 40, 2), tw, 26)
            p.setPen(QPen(qcolor(c["border_strong"]), 1))
            p.setBrush(qcolor(c["surface"]))
            p.drawRoundedRect(box, 7, 7)
            p.setPen(qcolor(c["text"]))
            p.drawText(box, Qt.AlignCenter, text)

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        if len(self._pts) < 2:
            return
        r = self._plot()
        n = len(self._pts) - 1
        idx = round((e.position().x() - r.left()) / r.width() * n)
        idx = idx if 0 <= idx <= n else -1
        if idx != self._hover:
            self._hover = idx
            self.update()

    def leaveEvent(self, _e) -> None:  # noqa: N802
        self._hover = -1
        self.update()

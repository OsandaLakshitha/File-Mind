"""Consistent page scaffold: header, optional scrolling body, shared signals."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

from app.ui.components.widgets import label


class Page(QWidget):
    navigate = Signal(str, object)   # (page key, optional payload)
    crumbs_changed = Signal()

    def __init__(self, title: str, subtitle: str = "", scroll: bool = True, actions: list[QWidget] | None = None) -> None:
        super().__init__()
        self.title_text = title
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header = QWidget()
        h = QHBoxLayout(header)
        h.setContentsMargins(32, 26, 32, 18)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(label(title, "title"))
        self.subtitle = label(subtitle, "subtitle", wrap=True)
        titles.addWidget(self.subtitle)
        h.addLayout(titles, 1)
        for a in actions or []:
            h.addWidget(a, 0, Qt.AlignTop)
        outer.addWidget(header)

        if scroll:
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setFrameShape(QScrollArea.NoFrame)
            host = QWidget()
            host.setObjectName("pageHost")
            self.body = QVBoxLayout(host)
            self.body.setContentsMargins(32, 0, 32, 32)
            self.body.setSpacing(16)
            area.setWidget(host)
            outer.addWidget(area, 1)
        else:
            host = QWidget()
            self.body = QVBoxLayout(host)
            self.body.setContentsMargins(32, 0, 32, 24)
            self.body.setSpacing(14)
            outer.addWidget(host, 1)

    def crumbs(self) -> list[str]:
        return [self.title_text]

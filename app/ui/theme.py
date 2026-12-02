"""Design tokens, theme manager and the global Qt style sheet."""
from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPalette

LIGHT = {
    "bg": "#FAFAFB", "sidebar": "#F1F1F4", "surface": "#FFFFFF", "surface_alt": "#F4F4F7",
    "border": "#E7E7EC", "border_strong": "#D6D6DD",
    "text": "#1C1C1E", "text2": "#6C6C72", "text3": "#A0A0A8",
    "accent": "#3478F6", "accent_hover": "#2A68DB", "on_accent": "#FFFFFF",
    "accent_soft": "rgba(52,120,246,0.12)", "accent_soft_solid": "#E3EDFE",
    "hover": "rgba(0,0,0,0.045)", "pressed": "rgba(0,0,0,0.08)", "scroll": "rgba(0,0,0,0.22)",
    "danger": "#D94A3D", "success": "#2FA66B", "warning": "#D99A2B",
}
DARK = {
    "bg": "#1B1B1D", "sidebar": "#232326", "surface": "#28282B", "surface_alt": "#313135",
    "border": "#38383D", "border_strong": "#48484E",
    "text": "#F2F2F4", "text2": "#A2A2AA", "text3": "#6E6E76",
    "accent": "#5E9BFF", "accent_hover": "#7AAEFF", "on_accent": "#0B1220",
    "accent_soft": "rgba(94,155,255,0.18)", "accent_soft_solid": "#2F3E5A",
    "hover": "rgba(255,255,255,0.06)", "pressed": "rgba(255,255,255,0.10)", "scroll": "rgba(255,255,255,0.25)",
    "danger": "#FF6B5E", "success": "#4CC38A", "warning": "#E8B04A",
}
# Muted, shared across themes. Keys are Category values.
CATEGORY_COLORS = {
    "documents": "#5B8DEF", "images": "#3FB68B", "videos": "#E0675A", "audio": "#E5A23C",
    "archives": "#9A7BD8", "applications": "#4DB5C9", "code": "#7F8CA3", "other": "#A3A7AE",
}

_RGBA = re.compile(r"rgba\((\d+),\s*(\d+),\s*(\d+),\s*([\d.]+)\)")


def qcolor(value: str, alpha: float | None = None) -> QColor:
    m = _RGBA.match(value)
    if m:
        c = QColor(int(m[1]), int(m[2]), int(m[3]))
        c.setAlphaF(float(m[4]))
    else:
        c = QColor(value)
    if alpha is not None:
        c.setAlphaF(alpha)
    return c


def mix(a: str, b: str, t: float) -> QColor:
    ca, cb = qcolor(a), qcolor(b)
    return QColor(
        round(ca.red() + (cb.red() - ca.red()) * t), round(ca.green() + (cb.green() - ca.green()) * t),
        round(ca.blue() + (cb.blue() - ca.blue()) * t), round(ca.alpha() + (cb.alpha() - ca.alpha()) * t),
    )


class ThemeManager(QObject):
    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.mode = "system"
        self.name = "light"
        self.c = LIGHT

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self.name = self._resolve(mode)
        self.c = DARK if self.name == "dark" else LIGHT
        self.changed.emit()

    @staticmethod
    def _resolve(mode: str) -> str:
        if mode in ("light", "dark"):
            return mode
        try:
            return "dark" if QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark else "light"
        except Exception:  # older Qt / no platform hint
            return "light"


_theme = ThemeManager()


def theme() -> ThemeManager:
    return _theme


def apply_palette(app) -> None:
    c = _theme.c
    p = QPalette()
    for role, key in ((QPalette.Window, "bg"), (QPalette.WindowText, "text"), (QPalette.Base, "surface"),
                      (QPalette.AlternateBase, "surface_alt"), (QPalette.Text, "text"), (QPalette.Button, "surface"),
                      (QPalette.ButtonText, "text"), (QPalette.Highlight, "accent"),
                      (QPalette.HighlightedText, "on_accent"), (QPalette.ToolTipBase, "surface"),
                      (QPalette.ToolTipText, "text")):
        p.setColor(role, qcolor(c[key]))
    p.setColor(QPalette.PlaceholderText, qcolor(c["text3"]))
    app.setPalette(p)


def _asset_dir() -> Path:
    from app.utils.config import data_dir
    d = data_dir() / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _build_assets() -> dict[str, str]:
    """Small PNGs referenced from the style sheet (checkmark, chevron)."""
    from app.ui import icons
    c = _theme.c
    out = {}
    for key, name, color, size in (("check", "check", c["on_accent"], 14), ("chevron", "chevron-down", c["text2"], 12)):
        path = _asset_dir() / f"{key}_{_theme.name}.png"
        icons.pixmap(name, color, size, sw=2.4).save(str(path))
        out[key] = path.as_posix()
    return out


def build_qss() -> str:
    c = _theme.c
    a = _build_assets()
    return f"""
* {{ font-family: "Segoe UI Variable Text","Segoe UI","SF Pro Text","Inter","Helvetica Neue","DejaVu Sans",sans-serif;
     font-size: 13px; color: {c['text']}; outline: 0; }}
QMainWindow, QDialog {{ background: {c['bg']}; }}
QWidget#content {{ background: {c['bg']}; }}
QWidget#sidebar {{ background: {c['sidebar']}; border-right: 1px solid {c['border']}; }}
QWidget#topbar {{ background: {c['bg']}; border-bottom: 1px solid {c['border']}; }}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QWidget#pageHost {{ background: transparent; }}
QToolTip {{ background: {c['surface']}; color: {c['text']}; border: 1px solid {c['border_strong']};
           border-radius: 6px; padding: 5px 8px; }}

QLabel {{ background: transparent; }}
QLabel[role="title"] {{ font-size: 22px; font-weight: 600; }}
QLabel[role="subtitle"] {{ color: {c['text2']}; font-size: 13px; }}
QLabel[role="section"] {{ font-size: 14px; font-weight: 600; }}
QLabel[role="caption"] {{ color: {c['text2']}; font-size: 12px; }}
QLabel[role="faint"] {{ color: {c['text3']}; font-size: 12px; }}
QLabel[role="overline"] {{ color: {c['text3']}; font-size: 11px; font-weight: 600; }}
QLabel[role="value"] {{ font-size: 24px; font-weight: 600; }}
QLabel[role="rowTitle"] {{ font-weight: 500; }}
QLabel[role="mono"] {{ font-family: "Cascadia Mono","Consolas","DejaVu Sans Mono",monospace; font-size: 12px; color: {c['text2']}; }}

QFrame#card {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: 12px; }}
QFrame#notice {{ background: {c['surface_alt']}; border: 1px solid {c['border']}; border-radius: 10px; }}
QFrame#tile {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: 12px; }}
QFrame#tile:hover {{ border-color: {c['border_strong']}; }}
QFrame#tile[selected="true"] {{ border: 1.5px solid {c['accent']}; }}
QFrame#listRow {{ background: transparent; border-radius: 8px; }}
QFrame#listRow[clickable="true"]:hover {{ background: {c['hover']}; }}
QFrame#scanStrip {{ background: {c['surface_alt']}; border-bottom: 1px solid {c['border']}; }}
QFrame#divider {{ background: {c['border']}; border: none; min-height: 1px; max-height: 1px; }}
QFrame#segmented {{ background: {c['surface_alt']}; border: 1px solid {c['border']}; border-radius: 9px; }}
QPushButton[segment="true"] {{ background: transparent; border: 1px solid transparent; border-radius: 7px;
                              padding: 4px 14px; color: {c['text2']}; font-weight: 500; }}
QPushButton[segment="true"]:hover:!checked {{ color: {c['text']}; }}
QPushButton[segment="true"]:checked {{ background: {c['surface']}; border: 1px solid {c['border_strong']}; color: {c['text']}; }}

QPushButton {{ background: {c['surface']}; border: 1px solid {c['border_strong']}; border-radius: 8px;
              padding: 6px 14px; font-weight: 500; }}
QPushButton:hover {{ background: {c['surface_alt']}; }}
QPushButton:pressed {{ background: {c['pressed']}; }}
QPushButton:disabled {{ color: {c['text3']}; background: transparent; border-color: {c['border']}; }}
QPushButton[variant="primary"] {{ background: {c['accent']}; border: 1px solid {c['accent']}; color: {c['on_accent']}; }}
QPushButton[variant="primary"]:hover {{ background: {c['accent_hover']}; border-color: {c['accent_hover']}; }}
QPushButton[variant="primary"]:disabled {{ background: {c['accent_soft']}; border-color: transparent; color: {c['text3']}; }}
QPushButton[variant="ghost"] {{ background: transparent; border: 1px solid transparent; }}
QPushButton[variant="ghost"]:hover {{ background: {c['hover']}; }}
QPushButton[variant="ghost"]:disabled {{ background: transparent; }}
QPushButton[variant="danger"] {{ color: {c['danger']}; }}

QLineEdit, QPlainTextEdit, QSpinBox {{ background: {c['surface']}; border: 1px solid {c['border_strong']};
    border-radius: 8px; padding: 6px 10px; selection-background-color: {c['accent_soft_solid']}; selection-color: {c['text']}; }}
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus {{ border: 1px solid {c['accent']}; }}
QLineEdit:disabled, QSpinBox:disabled {{ color: {c['text3']}; background: {c['surface_alt']}; }}
QLineEdit[large="true"] {{ font-size: 15px; padding: 10px 14px; border-radius: 10px; }}

QComboBox {{ background: {c['surface']}; border: 1px solid {c['border_strong']}; border-radius: 8px;
            padding: 5px 10px; min-height: 18px; }}
QComboBox:hover {{ background: {c['surface_alt']}; }}
QComboBox::drop-down {{ border: none; width: 24px; subcontrol-origin: padding; subcontrol-position: center right; }}
QComboBox::down-arrow {{ image: url({a['chevron']}); width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{ background: {c['surface']}; border: 1px solid {c['border_strong']}; border-radius: 8px;
    padding: 4px; selection-background-color: {c['accent_soft_solid']}; selection-color: {c['text']}; outline: 0; }}
QComboBox QAbstractItemView::item {{ min-height: 26px; padding: 2px 8px; border-radius: 6px; }}

QCheckBox::indicator, QTreeView::indicator, QTableView::indicator {{ width: 16px; height: 16px; border-radius: 5px;
    border: 1.5px solid {c['border_strong']}; background: {c['surface']}; }}
QCheckBox::indicator:checked, QTreeView::indicator:checked, QTableView::indicator:checked
    {{ background: {c['accent']}; border-color: {c['accent']}; image: url({a['check']}); }}

QTableView, QTreeView {{ background: transparent; border: none; gridline-color: transparent; outline: 0;
    selection-background-color: {c['accent_soft']}; selection-color: {c['text']}; }}
QTableView::item, QTreeView::item {{ padding: 0 8px; border: none; min-height: 32px; }}
QTableView::item:selected, QTreeView::item:selected {{ background: {c['accent_soft']}; color: {c['text']}; }}
QTableView::item:hover:!selected {{ background: {c['hover']}; }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{ background: transparent; border: none; border-bottom: 1px solid {c['border']};
    padding: 8px 8px; color: {c['text3']}; font-size: 12px; font-weight: 600; }}
QTableCornerButton::section {{ background: transparent; border: none; }}

QListWidget#settingsNav {{ background: transparent; border: none; }}
QListWidget#settingsNav::item {{ padding: 8px 12px; border-radius: 8px; margin-bottom: 2px; color: {c['text2']}; font-weight: 500; }}
QListWidget#settingsNav::item:hover {{ background: {c['hover']}; }}
QListWidget#settingsNav::item:selected {{ background: {c['accent_soft']}; color: {c['text']}; }}

QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {c['scroll']}; border-radius: 4px; min-height: 36px; margin: 0 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {c['scroll']}; border-radius: 4px; min-width: 36px; margin: 2px 0; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QMessageBox {{ background: {c['bg']}; }}
"""

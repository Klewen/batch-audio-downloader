"""Classic desktop look: Fusion style, a flat palette (dark or light) and a minimal style sheet.

The goal is a compact utility look (think qBittorrent, OBS Studio, VLC): native-looking widgets,
thin 1 px borders, small paddings, no rounded cards, no gradients.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

from ..core.models import Status
from ..paths import resource_path

THEMES = ("dark", "light")


@dataclass(frozen=True)
class Theme:
    name: str
    window: str
    base: str
    alt_base: str
    button: str
    border: str
    header: str
    text: str
    text_dim: str
    text_disabled: str
    highlight: str
    highlighted_text: str
    link: str
    icon: str
    icon_disabled: str
    info_bg: str
    info_border: str
    info_text: str
    status: dict = field(default_factory=dict)

    def status_color(self, status: Status) -> str:
        return self.status.get(status, self.text)


def _status_map(active, convert, done, failed, warn, muted) -> dict:
    return {
        Status.QUEUED: muted,
        Status.RESOLVING: active,
        Status.FETCHING: active,
        Status.DOWNLOADING: active,
        Status.CONVERTING: convert,
        Status.PAUSED: warn,
        Status.CANCELLING: warn,
        Status.RETRYING: warn,
        Status.WAITING_NETWORK: warn,
        Status.DONE: done,
        Status.SKIPPED: done,
        Status.FAILED: failed,
        Status.CANCELLED: muted,
    }


DARK = Theme(
    name="dark",
    window="#2b2b2b",
    base="#1f1f1f",
    alt_base="#252525",
    button="#383838",
    border="#4a4a4a",
    header="#323232",
    text="#dcdcdc",
    text_dim="#a0a0a0",
    text_disabled="#6e6e6e",
    highlight="#2d5a88",
    highlighted_text="#ffffff",
    link="#6ea8e6",
    icon="#d0d0d0",
    icon_disabled="#666666",
    info_bg="#3d3a2a",
    info_border="#6b6243",
    info_text="#ece3c4",
    status=_status_map("#6ea8e6", "#b39ddb", "#7cc47f", "#e57373", "#e0b050", "#a0a0a0"),
)

LIGHT = Theme(
    name="light",
    window="#f0f0f0",
    base="#ffffff",
    alt_base="#f6f6f6",
    button="#e6e6e6",
    border="#a9a9a9",
    header="#f3f3f3",
    text="#1a1a1a",
    text_dim="#5a5a5a",
    text_disabled="#a0a0a0",
    highlight="#cce4f7",
    highlighted_text="#000000",
    link="#0b5cad",
    icon="#3c3c3c",
    icon_disabled="#b0b0b0",
    info_bg="#fff4ce",
    info_border="#e0c463",
    info_text="#3d3000",
    status=_status_map("#0b5cad", "#6a3fb5", "#1d7a33", "#c62828", "#9a5b00", "#6a6a6a"),
)

_current: Theme = DARK


def current() -> Theme:
    return _current


def get(name: str) -> Theme:
    return LIGHT if name == "light" else DARK


def _url(name: str) -> str:
    return resource_path(name).as_posix()


def style_sheet(t: Theme) -> str:
    down = _url("chevron-down.svg")
    up = _url("chevron-up.svg")
    return f"""
QToolTip {{ background: {t.base}; color: {t.text}; border: 1px solid {t.border}; padding: 2px 4px; }}

QToolBar {{ background: {t.window}; border: none; border-bottom: 1px solid {t.border}; padding: 1px 3px; spacing: 1px; }}
QToolBar::separator {{ background: {t.border}; width: 1px; margin: 3px 4px; }}
QToolBar QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 2px; padding: 2px 5px; }}
QToolBar QToolButton:hover {{ background: {t.button}; border-color: {t.border}; }}
QToolBar QToolButton:pressed, QToolBar QToolButton:checked {{ background: {t.base}; border-color: {t.border}; }}
QToolBar QToolButton:disabled {{ color: {t.text_disabled}; }}

QGroupBox {{ border: 1px solid {t.border}; border-radius: 0; margin-top: 7px; padding: 6px 5px 5px 5px; }}
QGroupBox::title {{ subcontrol-origin: margin; subcontrol-position: top left; left: 6px; padding: 0 3px; }}

QLineEdit, QPlainTextEdit, QComboBox, QSpinBox {{
    background: {t.base}; border: 1px solid {t.border}; border-radius: 1px; padding: 1px 3px;
    selection-background-color: {t.highlight}; selection-color: {t.highlighted_text};
}}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus {{ border-color: {t.link}; }}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{ color: {t.text_disabled}; background: {t.window}; }}
QPlainTextEdit#LinksEdit {{ font-family: "Consolas", "Cascadia Mono", monospace; font-size: 9pt; }}
QComboBox {{ padding-right: 18px; }}
QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right; width: 16px; border: none; }}
QComboBox::down-arrow {{ image: url("{down}"); width: 11px; height: 11px; }}
QComboBox QAbstractItemView {{ background: {t.base}; border: 1px solid {t.border}; outline: 0;
    selection-background-color: {t.highlight}; selection-color: {t.highlighted_text}; }}
QSpinBox {{ padding-right: 16px; }}
QSpinBox::up-button, QSpinBox::down-button {{ subcontrol-origin: border; width: 15px; border: none; border-left: 1px solid {t.border}; background: {t.button}; }}
QSpinBox::up-button {{ subcontrol-position: top right; border-bottom: 1px solid {t.border}; }}
QSpinBox::down-button {{ subcontrol-position: bottom right; }}
QSpinBox::up-arrow {{ image: url("{up}"); width: 9px; height: 9px; }}
QSpinBox::down-arrow {{ image: url("{down}"); width: 9px; height: 9px; }}

QPushButton {{ background: {t.button}; border: 1px solid {t.border}; border-radius: 2px; padding: 2px 10px; min-height: 17px; }}
QPushButton:hover {{ border-color: {t.link}; }}
QPushButton:pressed {{ background: {t.base}; }}
QPushButton:default {{ border-color: {t.link}; }}
QPushButton:disabled {{ color: {t.text_disabled}; border-color: {t.border}; }}

QTableView {{ background: {t.base}; alternate-background-color: {t.alt_base}; border: 1px solid {t.border};
    gridline-color: {t.border}; selection-background-color: {t.highlight}; selection-color: {t.highlighted_text}; outline: 0; }}
QTableView::item {{ padding: 0 3px; border: none; }}
QHeaderView::section {{ background: {t.header}; color: {t.text}; border: none; border-right: 1px solid {t.border};
    border-bottom: 1px solid {t.border}; padding: 2px 5px; }}
QHeaderView::section:hover {{ background: {t.button}; }}
QTableCornerButton::section {{ background: {t.header}; border: none; border-bottom: 1px solid {t.border}; }}

QStatusBar {{ background: {t.window}; border-top: 1px solid {t.border}; }}
QStatusBar::item {{ border: none; }}
QStatusBar QLabel {{ padding: 0 4px; }}
QStatusBar QLabel#Segment {{ border: 1px solid {t.border}; border-top-color: {t.border}; padding: 0 6px; min-height: 16px; }}
QStatusBar QProgressBar {{ max-height: 14px; }}

QFrame#InfoBar {{ background: {t.info_bg}; border: 1px solid {t.info_border}; }}
QFrame#InfoBar QLabel {{ color: {t.info_text}; background: transparent; }}
QFrame#InfoBar QToolButton {{ background: transparent; border: none; color: {t.info_text}; padding: 0 4px; }}

QMenu::separator {{ height: 1px; background: {t.border}; margin: 3px 4px; }}
QLabel#Dim {{ color: {t.text_dim}; }}
QSplitter::handle {{ background: {t.window}; }}
QMessageBox QLabel#qt_msgbox_label {{ min-width: 280px; }}
"""


def palette_for(t: Theme) -> QPalette:
    palette = QPalette()
    roles = {
        QPalette.ColorRole.Window: t.window,
        QPalette.ColorRole.WindowText: t.text,
        QPalette.ColorRole.Base: t.base,
        QPalette.ColorRole.AlternateBase: t.alt_base,
        QPalette.ColorRole.ToolTipBase: t.base,
        QPalette.ColorRole.ToolTipText: t.text,
        QPalette.ColorRole.PlaceholderText: t.text_disabled,
        QPalette.ColorRole.Text: t.text,
        QPalette.ColorRole.Button: t.button,
        QPalette.ColorRole.ButtonText: t.text,
        QPalette.ColorRole.BrightText: "#ffffff",
        QPalette.ColorRole.Highlight: t.highlight if t.name == "dark" else "#0078d7",
        QPalette.ColorRole.HighlightedText: "#ffffff",
        QPalette.ColorRole.Link: t.link,
        QPalette.ColorRole.Light: "#4a4a4a" if t.name == "dark" else "#ffffff",
        QPalette.ColorRole.Midlight: "#3c3c3c" if t.name == "dark" else "#e3e3e3",
        QPalette.ColorRole.Mid: t.border,
        QPalette.ColorRole.Dark: "#191919" if t.name == "dark" else "#a0a0a0",
        QPalette.ColorRole.Shadow: "#000000" if t.name == "dark" else "#696969",
    }
    for role, color in roles.items():
        palette.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(t.text_disabled))
    return palette


def apply_theme(app: QApplication, name: str = "dark") -> Theme:
    global _current
    _current = get(name)
    # Native parts (Windows title bars) follow the chosen scheme even if Windows uses the other one.
    try:
        from PySide6.QtCore import Qt

        scheme = Qt.ColorScheme.Dark if _current.name == "dark" else Qt.ColorScheme.Light
        app.styleHints().setColorScheme(scheme)
    except AttributeError:  # Qt < 6.8
        pass
    app.setStyle("Fusion")
    font = QFont("Segoe UI", 9)
    app.setFont(font)
    app.setPalette(palette_for(_current))
    app.setStyleSheet(style_sheet(_current))
    return _current

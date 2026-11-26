"""Small monochrome line icons for the toolbar and menus, drawn in the theme's icon colour."""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from . import theme

# 24x24 viewBox, stroked paths (fill="none" unless stated otherwise).
_BODIES = {
    "paste": '<rect x="5.5" y="4.5" width="13" height="16" rx="1"/><path d="M9 4.5V3h6v1.5"/>'
             '<path d="M8.5 10h7M8.5 13.5h7M8.5 17h4"/>',
    "import": '<path d="M13.5 3.5H6.5v17h11V7.5z"/><path d="M13.5 3.5v4h4"/><path d="M12 10.5v6.5M9 14l3 3 3-3"/>',
    "clear": '<path d="M4.5 7h15M9.5 7V4.5h5V7M6.5 7l1 13h9l1-13M10 10.5v6M14 10.5v6"/>',
    "folder": '<path d="M3.5 6.5v12h17v-10h-8.5l-2-2z"/>',
    "download": '<path d="M12 4v11M7.5 10.5 12 15l4.5-4.5M5 19.5h14"/>',
    "pause": '<path d="M9 5.5v13M15 5.5v13" stroke-width="2.6"/>',
    "resume": '<path d="M8 5.5v13l10-6.5z" fill="{color}"/>',
    "cancel": '<rect x="6.5" y="6.5" width="11" height="11" fill="{color}"/>',
    "history": '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
    "settings": '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
    "retry": '<path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3"/><path d="M19.5 4.5v4.5H15"/>',
    "export": '<path d="M13.5 3.5H6.5v17h11V7.5z"/><path d="M13.5 3.5v4h4"/><path d="M12 17v-6.5M9 13.5l3-3 3 3"/>',
    "open": '<path d="M3.5 6.5v12h17v-10h-8.5l-2-2z"/><path d="M12 11v5M9.5 13.5h5"/>',
}

_cache: dict[tuple[str, str], QIcon] = {}


def _svg(name: str, color: str) -> bytes:
    body = _BODIES[name].replace("{color}", color)
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        f'stroke="{color}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
    ).encode()


def _pixmap(svg: bytes, size: int) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(QByteArray(svg)).render(painter, QRectF(0, 0, size, size))
    painter.end()
    return pixmap


def icon(name: str) -> QIcon:
    t = theme.current()
    key = (name, t.name)
    cached = _cache.get(key)
    if cached is not None:
        return cached
    result = QIcon()
    for size in (16, 20, 24, 32, 48):
        result.addPixmap(_pixmap(_svg(name, t.icon), size), QIcon.Mode.Normal)
        result.addPixmap(_pixmap(_svg(name, t.icon_disabled), size), QIcon.Mode.Disabled)
    _cache[key] = result
    return result


def names() -> list[str]:
    return list(_BODIES)

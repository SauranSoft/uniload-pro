"""Monochrome interface icons: one outline style, drawn in the current theme's colours.

Every icon is a small SVG on a 24 x 24 grid with a 2 px round stroke, so the set shares one
visual language and matches the weight of the text beside it (Apple HIG, icons.md). The
icons replace the colour emoji the interface used before 15.0.1: emoji came in several
styles, could not follow the theme, and screen readers announced their names.

Icons are decorative next to their text; buttons and items keep their own text and
accessible names. Colours come from the active palette, so call the helpers again (or
rebuild the items) when the theme changes.
"""

from __future__ import annotations

from functools import cache
from typing import Final

from PySide6.QtCore import QByteArray, QSize
from PySide6.QtGui import QIcon, QPixmap

from uniload_core.models import MediaCategory, TaskStatus
from uniload_ui.theme import active_palette, status_accent_color

# Path data on a 24 x 24 grid. Shapes are outlines unless the name ends in "_fill".
_SHAPES: Final[dict[str, str]] = {
    "link": (
        '<path d="M10 14a4.5 4.5 0 0 0 6.4 0l3-3a4.5 4.5 0 0 0-6.4-6.4l-1 1"/>'
        '<path d="M14 10a4.5 4.5 0 0 0-6.4 0l-3 3a4.5 4.5 0 0 0 6.4 6.4l1-1"/>'
    ),
    "search": '<circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/>',
    "folder": (
        '<path d="M3 7.5A1.5 1.5 0 0 1 4.5 6H9l2 2.5h8.5A1.5 1.5 0 0 1 21 10v8.5'
        'a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 18.5z"/>'
    ),
    "file": (
        '<path d="M14 3.5H7A1.5 1.5 0 0 0 5.5 5v14A1.5 1.5 0 0 0 7 20.5h10'
        'a1.5 1.5 0 0 0 1.5-1.5V8z"/><path d="M14 3.5V8h4.5"/>'
    ),
    "pause": '<path d="M9 5v14M15 5v14"/>',
    "play": '<path d="M7.5 4.8v14.4l11.5-7.2z"/>',
    "stop": '<rect x="5.5" y="5.5" width="13" height="13" rx="2"/>',
    "restart": '<path d="M4 12a8 8 0 1 0 2.4-5.7"/><path d="M4 4v4.5h4.5"/>',
    "clear": (
        '<path d="M8.5 20H20"/><path d="M5.6 14.4l7.8-7.8a2 2 0 0 1 2.8 0l2.2 2.2'
        'a2 2 0 0 1 0 2.8L11 19H8.6a2 2 0 0 1-1.4-.6l-1.6-1.6a2 2 0 0 1 0-2.4z"/>'
        '<path d="M9.5 10.5l5 5"/>'
    ),
    "network": (
        '<rect x="9" y="3" width="6" height="5" rx="1"/>'
        '<rect x="3" y="16" width="6" height="5" rx="1"/>'
        '<rect x="15" y="16" width="6" height="5" rx="1"/>'
        '<path d="M12 8v4M6 16v-2a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v2"/>'
    ),
    "download": '<path d="M12 4v11M7.5 10.5L12 15l4.5-4.5M5 19.5h14"/>',
    "clock": '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
    "layers": (
        '<path d="M12 3.5l8.5 4.5L12 12.5 3.5 8z"/>'
        '<path d="M3.5 12L12 16.5 20.5 12"/><path d="M3.5 16L12 20.5 20.5 16"/>'
    ),
    "check_circle": '<circle cx="12" cy="12" r="8.5"/><path d="M8 12.5l2.7 2.7 5.5-5.7"/>',
    "skip": '<path d="M5.5 5.5l9 6.5-9 6.5z"/><path d="M18.5 5.5v13"/>',
    "x_circle": '<circle cx="12" cy="12" r="8.5"/><path d="M9 9l6 6M15 9l-6 6"/>',
    "ban": '<circle cx="12" cy="12" r="8.5"/><path d="M6 6l12 12"/>',
    "inbox": (
        '<path d="M3.5 13.5l2.6-7.2A2 2 0 0 1 8 5h8a2 2 0 0 1 1.9 1.3l2.6 7.2V18'
        'a1.5 1.5 0 0 1-1.5 1.5H5A1.5 1.5 0 0 1 3.5 18z"/>'
        '<path d="M3.5 13.5H8l1.5 2.5h5l1.5-2.5h4.5"/>'
    ),
    "bolt": '<path d="M13 3L5 13.5h6L10 21l8-10.5h-6z"/>',
    "alert": (
        '<path d="M10.3 4.4L2.9 17.5A2 2 0 0 0 4.6 20.5h14.8a2 2 0 0 0 1.7-3L13.7 4.4'
        'a2 2 0 0 0-3.4 0z"/><path d="M12 9.5v4M12 17h.01"/>'
    ),
    "film": (
        '<rect x="3.5" y="4.5" width="17" height="15" rx="2"/>'
        '<path d="M8 4.5v15M16 4.5v15M3.5 9H8M3.5 15H8M16 9h4.5M16 15h4.5"/>'
    ),
    "headphones": (
        '<path d="M4 18v-5a8 8 0 0 1 16 0v5"/>'
        '<path d="M4 14.5h2.5A1.5 1.5 0 0 1 8 16v3a1.5 1.5 0 0 1-1.5 1.5h-1'
        'A1.5 1.5 0 0 1 4 19z"/>'
        '<path d="M20 14.5h-2.5A1.5 1.5 0 0 0 16 16v3a1.5 1.5 0 0 0 1.5 1.5h1'
        'A1.5 1.5 0 0 0 20 19z"/>'
    ),
    "package": '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z"/><path d="M4 7.5l8 4.5 8-4.5M12 12v9"/>',
    "trash": (
        '<path d="M4.5 7h15M9.5 7V4.5h5V7M6.5 7l1 12.5A1.5 1.5 0 0 0 9 21h6'
        'a1.5 1.5 0 0 0 1.5-1.5L17.5 7"/>'
    ),
    "copy": (
        '<rect x="8.5" y="8.5" width="12" height="12" rx="2"/>'
        '<path d="M15.5 8.5V5A1.5 1.5 0 0 0 14 3.5H5A1.5 1.5 0 0 0 3.5 5v9'
        'A1.5 1.5 0 0 0 5 15.5h3.5"/>'
    ),
    "shield": (
        '<path d="M12 3l7.5 3v5.5c0 4.5-3.2 8-7.5 9.5-4.3-1.5-7.5-5-7.5-9.5V6z"/>'
        '<path d="M8.8 12l2.2 2.2 4.2-4.4"/>'
    ),
    "info": '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5.5M12 7.8h.01"/>',
    "chevron_down": '<path d="M6 9.5l6 6 6-6"/>',
    "chevron_up": '<path d="M6 14.5l6-6 6 6"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "star": (
        '<path d="M12 3.5l2.6 5.4 5.9.8-4.3 4.1 1 5.8L12 16.8l-5.2 2.8 1-5.8'
        '-4.3-4.1 5.9-.8z"/>'
    ),
}

ICON_NAMES: Final[frozenset[str]] = frozenset(_SHAPES)

# Pixel sizes rendered into every icon; Qt picks the closest for the widget and screen
_SIZES: Final[tuple[int, ...]] = (16, 20, 24, 32, 40, 48)

STATUS_ICONS: Final[dict[TaskStatus, str]] = {
    TaskStatus.PENDING: "clock",
    TaskStatus.INSPECTING: "search",
    TaskStatus.DOWNLOADING: "download",
    TaskStatus.PAUSED: "pause",
    TaskStatus.ASSEMBLING: "layers",
    TaskStatus.COMPLETED: "check_circle",
    TaskStatus.SKIPPED: "skip",
    TaskStatus.CANCELLED: "ban",
    TaskStatus.FAILED: "x_circle",
}

CATEGORY_ICONS: Final[dict[MediaCategory, str]] = {
    MediaCategory.VIDEO: "film",
    MediaCategory.AUDIO: "headphones",
    MediaCategory.FILE: "package",
}


def svg_markup(name: str, color: str, size: int = 24) -> str:
    """Return the SVG document for one icon in one colour."""
    body = _SHAPES[name]
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
        f'viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="2" '
        f'stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
    )


@cache
def _icon(name: str, color: str) -> QIcon:
    icon = QIcon()
    for size in _SIZES:
        pixmap = QPixmap()
        if pixmap.loadFromData(QByteArray(svg_markup(name, color, size).encode()), "SVG"):
            icon.addPixmap(pixmap)
    return icon


def icon(name: str, color: str | None = None) -> QIcon:
    """Return an icon in color (default: the theme's secondary text colour)."""
    return _icon(name, color or active_palette().text_secondary)


def on_accent_icon(name: str) -> QIcon:
    """Return an icon for a primary (filled) button."""
    return icon(name, active_palette().on_accent)


def status_icon(status: TaskStatus) -> QIcon:
    """Return the icon of a task status in its status colour."""
    return icon(STATUS_ICONS.get(status, "clock"), status_accent_color(status))


def category_icon(category: MediaCategory) -> QIcon:
    """Return the icon of a file category (video, audio or other files)."""
    return icon(CATEGORY_ICONS.get(category, "package"))


ICON_SIZE: Final[QSize] = QSize(16, 16)

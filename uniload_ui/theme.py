"""Windows 11 design system for UniLoad Pro: dark and light palettes, fonts and QSS."""

from __future__ import annotations

import ctypes
import logging
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication, QWidget

from uniload_core.i18n import tr
from uniload_core.models import TaskStatus
from uniload_core.settings import THEME_DARK, THEME_LIGHT, THEME_SYSTEM, normalize_theme

logger = logging.getLogger(__name__)

@dataclass(frozen=True, slots=True)
class Palette:
    """Every colour the interface uses, for one theme."""

    name: str
    is_dark: bool
    # Surfaces
    window: str
    sidebar: str
    surface: str
    elevated: str
    input: str
    border_subtle: str
    border_strong: str  # Outline of fields and buttons: 3:1 or more on every surface
    alt_row: str
    button_hover: str
    selection: str
    selection_text: str
    # Text
    text_primary: str
    text_secondary: str
    text_muted: str
    on_accent: str
    # Accents (readable as text on this theme's surfaces)
    blue: str
    blue_hover: str
    focus: str
    emerald: str
    cyan: str
    turbo: str
    violet: str
    amber: str
    crimson: str
    crimson_hover: str
    # Fill behind on_accent text (primary button, selected menu or list item): 4.5:1 or more
    accent_fill: str
    accent_fill_hover: str
    # Status text in the table and details: 4.5:1 or more on surface and alternate rows
    status_info: str
    status_check: str
    status_error: str
    status_idle: str
    # Buttons with a meaning
    primary_focus: str
    primary_disabled: str
    danger_bg: str
    danger_fg: str
    danger_hover: str
    danger_focus: str
    warning_bg: str
    warning_fg: str
    warning_hover: str
    warning_focus: str
    # Badges in the "New download" window
    badge_blue_bg: str
    badge_blue_fg: str
    badge_violet_bg: str
    badge_violet_fg: str
    badge_emerald_bg: str
    badge_emerald_fg: str
    badge_amber_bg: str
    badge_amber_fg: str
    badge_crimson_bg: str
    badge_crimson_fg: str
    # Progress bar fill: progress text is drawn over it, so it must stay readable
    progress_fills: dict[TaskStatus, str] = field(default_factory=dict)


# Layered dark graphite surfaces (the look of every release before 14.2)
DARK: Final[Palette] = Palette(
    name="dark",
    is_dark=True,
    window="#111318",
    sidebar="#171A21",
    surface="#1E222B",
    elevated="#262B36",
    input="#13161D",
    border_subtle="#2E3440",
    border_strong="#737F94",
    alt_row="#1A1E26",
    button_hover="#303746",
    selection="#1E3A5F",
    selection_text="#FFFFFF",
    text_primary="#F3F4F6",
    text_secondary="#9CA3AF",
    text_muted="#6B7280",
    on_accent="#FFFFFF",
    blue="#3B82F6",
    blue_hover="#2563EB",
    focus="#60A5FA",
    emerald="#10B981",
    cyan="#06B6D4",
    turbo="#22D3EE",
    violet="#8B5CF6",
    amber="#F59E0B",
    crimson="#EF4444",
    crimson_hover="#DC2626",
    accent_fill="#2563EB",
    accent_fill_hover="#1D4ED8",
    status_info="#60A5FA",
    status_check="#A78BFA",
    status_error="#F87171",
    status_idle="#8B93A1",
    primary_focus="#BFDBFE",
    primary_disabled="#1E293B",
    danger_bg="#450A0A",
    danger_fg="#FECACA",
    danger_hover="#7F1D1D",
    danger_focus="#FCA5A5",
    warning_bg="#451A03",
    warning_fg="#FDE68A",
    warning_hover="#78350F",
    warning_focus="#FCD34D",
    badge_blue_bg="#172554",
    badge_blue_fg="#93C5FD",
    badge_violet_bg="#2E1065",
    badge_violet_fg="#DDD6FE",
    badge_emerald_bg="#064E3B",
    badge_emerald_fg="#6EE7B7",
    badge_amber_bg="#451A03",
    badge_amber_fg="#FCD34D",
    badge_crimson_bg="#450A0A",
    badge_crimson_fg="#FCA5A5",
    # The percentage is drawn in text_primary (near white) over the fill: 4.5:1 or more
    progress_fills={
        TaskStatus.PENDING: "#4B5563",
        TaskStatus.INSPECTING: "#6D28D9",
        TaskStatus.DOWNLOADING: "#1D4ED8",
        TaskStatus.PAUSED: "#B45309",
        TaskStatus.ASSEMBLING: "#0E7490",
        TaskStatus.COMPLETED: "#047857",
        TaskStatus.SKIPPED: "#0E7490",
        TaskStatus.CANCELLED: "#4B5563",
        TaskStatus.FAILED: "#B91C1C",
    },
)

# Light Windows 11 surfaces; accents darkened to keep text contrast of at least 4.5:1 on white
LIGHT: Final[Palette] = Palette(
    name="light",
    is_dark=False,
    window="#F5F6F8",
    sidebar="#EBEDF1",
    surface="#FFFFFF",
    elevated="#F0F2F5",
    input="#FFFFFF",
    border_subtle="#DDE1E7",
    border_strong="#768294",
    alt_row="#F8FAFC",
    button_hover="#E5E7EB",
    selection="#DBEAFE",
    selection_text="#111827",
    text_primary="#111827",
    text_secondary="#4B5563",
    text_muted="#6B7280",
    on_accent="#FFFFFF",
    blue="#2563EB",
    blue_hover="#1D4ED8",
    focus="#1D4ED8",
    emerald="#047857",
    cyan="#0E7490",
    turbo="#0369A1",
    violet="#7C3AED",
    amber="#B45309",
    crimson="#DC2626",
    crimson_hover="#B91C1C",
    accent_fill="#2563EB",
    accent_fill_hover="#1D4ED8",
    status_info="#2563EB",
    status_check="#7C3AED",
    status_error="#DC2626",
    status_idle="#6B7280",
    primary_focus="#1E3A8A",
    primary_disabled="#E5E7EB",
    danger_bg="#FEE2E2",
    danger_fg="#991B1B",
    danger_hover="#FECACA",
    danger_focus="#B91C1C",
    warning_bg="#FEF3C7",
    warning_fg="#92400E",
    warning_hover="#FDE68A",
    warning_focus="#B45309",
    badge_blue_bg="#DBEAFE",
    badge_blue_fg="#1E40AF",
    badge_violet_bg="#EDE9FE",
    badge_violet_fg="#5B21B6",
    badge_emerald_bg="#D1FAE5",
    badge_emerald_fg="#065F46",
    badge_amber_bg="#FEF3C7",
    badge_amber_fg="#92400E",
    badge_crimson_bg="#FEE2E2",
    badge_crimson_fg="#991B1B",
    progress_fills={
        TaskStatus.PENDING: "#D1D5DB",
        TaskStatus.INSPECTING: "#C4B5FD",
        TaskStatus.DOWNLOADING: "#93C5FD",
        TaskStatus.PAUSED: "#FCD34D",
        TaskStatus.ASSEMBLING: "#7DD3FC",
        TaskStatus.COMPLETED: "#6EE7B7",
        TaskStatus.SKIPPED: "#67E8F9",
        TaskStatus.CANCELLED: "#D1D5DB",
        TaskStatus.FAILED: "#FCA5A5",
    },
)

_active_palette: Palette = DARK
_active_mode: str = THEME_DARK

# Windows DWM attributes for a title bar that matches the theme
_DWMWA_USE_IMMERSIVE_DARK_MODE: Final[int] = 20
_DWMWA_CAPTION_COLOR: Final[int] = 35
_DWMWA_TEXT_COLOR: Final[int] = 36
_PERSONALIZE_KEY: Final[str] = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
# Settings > Accessibility > Text size: 100..225 (percent). Qt does not apply it by itself.
_ACCESSIBILITY_KEY: Final[str] = r"Software\Microsoft\Accessibility"
_TEXT_SCALE_VALUE: Final[str] = "TextScaleFactor"
MAX_TEXT_SCALE: Final[float] = 2.25
_FONT_SIZE_PX = re.compile(r"font-size:\s*(\d+)px")
_text_scale: float = 1.0


# Built by scripts/make_icon.py from assets/icon.svg; bundled next to the help files
APP_ICON_PATH: Final[Path] = Path(__file__).resolve().parent / "assets" / "uniload.ico"
# Groups our windows under one taskbar button with the program's own icon
# White check mark on it has contrast 5.7:1 in both themes
_CHECK_FILL: Final[str] = "#7C3AED"
_ASSETS_DIR: Final[Path] = APP_ICON_PATH.parent
APP_USER_MODEL_ID: Final[str] = "Sauransoft.UniLoadPro"


def app_icon() -> QIcon:
    """Return the program icon (an empty icon if the file is missing)."""
    if not APP_ICON_PATH.is_file():
        logger.warning("Program icon not found: %s", APP_ICON_PATH)
        return QIcon()
    return QIcon(str(APP_ICON_PATH))


def apply_app_icon(app: QApplication) -> None:
    """Set the icon for every window and, on Windows, the taskbar identity."""
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
        except (AttributeError, OSError) as exc:
            logger.debug("Taskbar identity not set: %s", exc)
    app.setWindowIcon(app_icon())


def active_palette() -> Palette:
    """Return the colours of the theme currently shown."""
    return _active_palette


def active_theme_mode() -> str:
    """Return the chosen mode: system, dark or light."""
    return _active_mode


def _colorref(hex_color: str) -> int:
    """Convert #RRGGBB to a Windows COLORREF (0x00BBGGRR)."""
    red, green, blue = (int(hex_color[i : i + 2], 16) for i in (1, 3, 5))
    return (blue << 16) | (green << 8) | red


def windows_prefers_dark() -> bool:
    """Return True when Windows is set to the dark app mode (Settings > Personalization)."""
    hints = QGuiApplication.styleHints() if QGuiApplication.instance() is not None else None
    if hints is not None:
        scheme = hints.colorScheme()
        if scheme == Qt.ColorScheme.Dark:
            return True
        if scheme == Qt.ColorScheme.Light:
            return False
    if sys.platform != "win32":
        return True
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _PERSONALIZE_KEY) as key:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return int(value) == 0
    except (OSError, ValueError):
        return True


def windows_text_scale() -> float:
    """Return the Windows text size setting as a factor (1.0 = 100 %, up to 2.25)."""
    if sys.platform != "win32":
        return 1.0
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _ACCESSIBILITY_KEY) as key:
            value, _ = winreg.QueryValueEx(key, _TEXT_SCALE_VALUE)
        percent = int(value)
    except (OSError, ValueError, TypeError):
        return 1.0
    return min(MAX_TEXT_SCALE, max(1.0, percent / 100.0))


def text_scale() -> float:
    """Return the text size factor the interface currently uses."""
    return _text_scale


def scaled(pixels: int) -> int:
    """Scale a size that holds text (row height, column width) by the text size factor."""
    return round(pixels * _text_scale)


def scale_stylesheet_fonts(qss: str, factor: float) -> str:
    """Multiply every "font-size: Npx" in a stylesheet by factor."""
    if factor == 1.0:
        return qss
    return _FONT_SIZE_PX.sub(lambda m: f"font-size: {round(int(m.group(1)) * factor)}px", qss)


def palette_for_mode(mode: str) -> Palette:
    """Return the palette a theme mode shows right now."""
    if mode == THEME_LIGHT:
        return LIGHT
    if mode == THEME_DARK:
        return DARK
    return DARK if windows_prefers_dark() else LIGHT


def select_ui_font_family() -> str:
    """Return Segoe UI Variable on Windows 11 with graceful fallback to Segoe UI."""
    families = set(QFontDatabase.families())
    for candidate in ("Segoe UI Variable", "Segoe UI Variable Text", "Segoe UI"):
        if candidate in families:
            return candidate
    return "Segoe UI"


def select_mono_font_family() -> str:
    """Return Cascadia Mono on Windows 11 with fallback to Consolas for numeric metrics."""
    families = set(QFontDatabase.families())
    for candidate in ("Cascadia Mono", "Cascadia Code", "Consolas"):
        if candidate in families:
            return candidate
    return "Consolas"


def create_ui_font(point_size: int = 10, *, bold: bool = False) -> QFont:
    """Create a configured UI font, enlarged by the Windows text size setting."""
    font = QFont(select_ui_font_family())
    font.setPointSizeF(point_size * _text_scale)
    if bold:
        font.setWeight(QFont.Weight.DemiBold)
    return font


def create_mono_font(point_size: int = 10, *, bold: bool = False) -> QFont:
    """Create a monospaced font so speeds, ETA, and SHA-256 hashes never jitter."""
    font = QFont(select_mono_font_family())
    font.setPointSizeF(point_size * _text_scale)
    if bold:
        font.setWeight(QFont.Weight.DemiBold)
    return font


def status_accent_color(status: TaskStatus) -> str:
    """Return the colour that marks a task status in the current theme."""
    p = _active_palette
    mapping = {
        TaskStatus.PENDING: p.text_secondary,
        TaskStatus.INSPECTING: p.status_check,
        TaskStatus.DOWNLOADING: p.status_info,
        TaskStatus.PAUSED: p.amber,
        TaskStatus.ASSEMBLING: p.turbo,
        TaskStatus.COMPLETED: p.emerald,
        TaskStatus.SKIPPED: p.cyan,
        TaskStatus.CANCELLED: p.status_idle,
        TaskStatus.FAILED: p.status_error,
    }
    return mapping.get(status, p.status_info)


def progress_fill_color(status: TaskStatus) -> str:
    """Return the progress bar fill for a status (lighter in the light theme)."""
    return _active_palette.progress_fills.get(status) or status_accent_color(status)


def status_display_label(status: TaskStatus) -> str:
    """Return the status label (with a single semantic emoji) in the interface language."""
    return tr(f"status.{status.value}")


def apply_windows_frame(widget: QWidget) -> None:
    """Colour the native Windows 11 title bar to match the current theme."""
    if sys.platform != "win32":
        return
    p = _active_palette
    try:
        hwnd = int(widget.winId())
        dwmapi = ctypes.windll.dwmapi
        for attribute, value in (
            (_DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.c_int(1 if p.is_dark else 0)),
            (_DWMWA_CAPTION_COLOR, ctypes.c_uint32(_colorref(p.sidebar))),
            (_DWMWA_TEXT_COLOR, ctypes.c_uint32(_colorref(p.text_primary))),
        ):
            dwmapi.DwmSetWindowAttribute(
                hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)
            )
    except (AttributeError, OSError, ValueError) as exc:
        logger.debug("Windows title bar colour skipped: %s", exc)


def build_stylesheet(ui_font: str, mono_font: str, p: Palette) -> str:
    """Build the WCAG 2.2 compliant QSS stylesheet for one theme."""
    # Qt draws no arrow of its own once a combo or spin box has a stylesheet
    arrow_down = (_ASSETS_DIR / f"arrow_down_{p.name}.svg").as_posix()
    check_mark = (_ASSETS_DIR / "check.svg").as_posix()
    arrow_up = (_ASSETS_DIR / f"arrow_up_{p.name}.svg").as_posix()
    arrow = scaled(12)
    return f"""
QWidget {{
    background-color: {p.window};
    color: {p.text_primary};
    font-family: '{ui_font}', 'Segoe UI', 'Segoe UI Emoji', sans-serif;
    font-size: 14px;
}}

QMainWindow, QDialog {{
    background-color: {p.window};
}}

/* Top Command Bar & Panels */
QFrame#CommandBar {{
    background-color: {p.sidebar};
    border-bottom: 1px solid {p.border_subtle};
}}

QFrame#UpdateBar {{
    background-color: {p.elevated};
    border-bottom: 1px solid {p.border_subtle};
}}

QFrame#CardSurface, QFrame#DetailsDrawer {{
    background-color: {p.surface};
    border: 1px solid {p.border_subtle};
    border-radius: 10px;
}}

QFrame#BottomStrip {{
    background-color: {p.sidebar};
    border-top: 1px solid {p.border_subtle};
}}

QLabel {{
    background-color: transparent;
}}

QLabel#DialogTitle {{
    font-size: 20px;
    font-weight: 600;
    color: {p.text_primary};
}}

QLabel#SectionHeading {{
    font-size: 15px;
    font-weight: 600;
    color: {p.text_primary};
}}

QLabel#MutedText {{
    color: {p.text_secondary};
    font-size: 13px;
}}

QLabel#WarningText {{
    color: {p.amber};
    font-size: 13px;
}}

QLabel#MonoMetric {{
    font-family: '{mono_font}', 'Consolas', monospace;
    font-size: 13px;
    color: {p.text_primary};
}}

QLabel#BadgeBlue {{
    background-color: {p.badge_blue_bg};
    color: {p.badge_blue_fg};
    border: 1px solid {p.blue};
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 12px;
    font-weight: 600;
}}

QLabel#BadgeViolet {{
    background-color: {p.badge_violet_bg};
    color: {p.badge_violet_fg};
    border: 1px solid {p.violet};
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 12px;
    font-weight: 600;
}}

QLabel#BadgeEmerald {{
    background-color: {p.badge_emerald_bg};
    color: {p.badge_emerald_fg};
    border: 1px solid {p.emerald};
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 12px;
    font-weight: 600;
}}

QLabel#BadgeAmber {{
    background-color: {p.badge_amber_bg};
    color: {p.badge_amber_fg};
    border: 1px solid {p.amber};
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 12px;
    font-weight: 600;
}}

QLabel#BadgeCrimson {{
    background-color: {p.badge_crimson_bg};
    color: {p.badge_crimson_fg};
    border: 1px solid {p.crimson};
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 12px;
    font-weight: 600;
}}

/* Inputs & ComboBoxes with WCAG 2.2 2px visible focus border */
QLineEdit, QComboBox, QSpinBox {{
    background-color: {p.input};
    color: {p.text_primary};
    border: 1px solid {p.border_strong};
    border-radius: 8px;
    padding: 8px 12px;
    min-height: {scaled(22)}px;
    placeholder-text-color: {p.text_secondary};
    selection-background-color: {p.accent_fill};
    selection-color: {p.on_accent};
}}

QLineEdit:hover, QComboBox:hover, QSpinBox:hover {{
    border: 1px solid {p.blue};
}}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{
    border: 2px solid {p.focus};
    padding: 7px 11px;
}}

QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{
    background-color: {p.sidebar};
    color: {p.text_muted};
    border: 1px solid {p.border_subtle};
}}

QComboBox::drop-down {{
    border: none;
    width: {scaled(28)}px;
}}

QComboBox::down-arrow {{
    image: url("{arrow_down}");
    width: {arrow}px;
    height: {arrow}px;
}}

QSpinBox {{
    padding-right: {scaled(28)}px;
}}

QSpinBox::up-button, QSpinBox::down-button {{
    subcontrol-origin: border;
    width: {scaled(24)}px;
    border: none;
    background-color: transparent;
}}

QSpinBox::up-button {{
    subcontrol-position: top right;
}}

QSpinBox::down-button {{
    subcontrol-position: bottom right;
}}

QSpinBox::up-button:hover, QSpinBox::down-button:hover {{
    background-color: {p.button_hover};
}}

QSpinBox::up-arrow {{
    image: url("{arrow_up}");
    width: {arrow}px;
    height: {arrow}px;
}}

QSpinBox::down-arrow {{
    image: url("{arrow_down}");
    width: {arrow}px;
    height: {arrow}px;
}}

QComboBox QAbstractItemView {{
    background-color: {p.surface};
    color: {p.text_primary};
    border: 1px solid {p.border_strong};
    selection-background-color: {p.accent_fill};
    selection-color: {p.on_accent};
    outline: 0;
    padding: 4px;
}}

/* Buttons: clean visual surface + clear 2px WCAG keyboard focus ring */
QPushButton {{
    background-color: {p.elevated};
    color: {p.text_primary};
    border: 1px solid {p.border_strong};
    border-radius: 8px;
    padding: 8px 14px;
    font-weight: 600;
    min-height: {scaled(20)}px;
}}

QPushButton:hover {{
    background-color: {p.button_hover};
    border: 1px solid {p.blue};
}}

QPushButton:focus {{
    border: 2px solid {p.focus};
}}

QPushButton:pressed {{
    background-color: {p.surface};
}}

QPushButton:disabled {{
    background-color: {p.sidebar};
    color: {p.text_muted};
    border: 1px solid {p.border_subtle};
}}

QPushButton#PrimaryButton {{
    background-color: {p.accent_fill};
    color: {p.on_accent};
    border: 1px solid {p.accent_fill};
}}

QPushButton#PrimaryButton:hover {{
    background-color: {p.accent_fill_hover};
    border: 1px solid {p.focus};
}}

QPushButton#PrimaryButton:focus {{
    border: 2px solid {p.primary_focus};
}}

QPushButton#PrimaryButton:disabled {{
    background-color: {p.primary_disabled};
    color: {p.text_muted};
    border: 1px solid {p.border_subtle};
}}

QPushButton#DangerButton {{
    background-color: {p.danger_bg};
    color: {p.danger_fg};
    border: 1px solid {p.crimson};
}}

QPushButton#DangerButton:hover {{
    background-color: {p.danger_hover};
    color: {p.danger_fg};
}}

QPushButton#DangerButton:focus {{
    border: 2px solid {p.danger_focus};
}}

QPushButton#WarningButton {{
    background-color: {p.warning_bg};
    color: {p.warning_fg};
    border: 1px solid {p.amber};
}}

QPushButton#WarningButton:hover {{
    background-color: {p.warning_hover};
    color: {p.warning_fg};
}}

QPushButton#WarningButton:focus {{
    border: 2px solid {p.warning_focus};
}}

/* Coloured buttons must look unavailable when disabled, like plain ones */
QPushButton#DangerButton:disabled, QPushButton#WarningButton:disabled {{
    background-color: {p.sidebar};
    color: {p.text_muted};
    border: 1px solid {p.border_subtle};
}}

/* Radio Buttons for Video / Audio Mode */
QRadioButton {{
    spacing: 8px;
    color: {p.text_primary};
    background-color: transparent;
    padding: 6px 10px;
    border-radius: 8px;
    border: 1px solid transparent;
    font-weight: 600;
}}

QRadioButton:hover {{
    background-color: {p.elevated};
}}

QRadioButton:focus {{
    border: 2px solid {p.focus};
    background-color: {p.elevated};
}}

QRadioButton::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 9px;
    border: 2px solid {p.border_strong};
    background-color: {p.input};
}}

QRadioButton::indicator:checked {{
    border: 2px solid {p.violet};
    background-color: {p.violet};
}}

QCheckBox {{
    spacing: 8px;
    color: {p.text_primary};
    background-color: transparent;
    padding: 6px 8px;
    border-radius: 8px;
    border: 2px solid transparent;
}}

QCheckBox:focus {{
    border: 2px solid {p.focus};
}}

QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 2px solid {p.border_strong};
    background-color: {p.input};
}}

QCheckBox::indicator:checked {{
    border: 2px solid {_CHECK_FILL};
    background-color: {_CHECK_FILL};
    image: url("{check_mark}");
}}

/* Explorer Tree & Downloads Table */
QTreeWidget, QTableView, QTableWidget {{
    background-color: {p.surface};
    alternate-background-color: {p.alt_row};
    border: 1px solid {p.border_subtle};
    border-radius: 8px;
    gridline-color: {p.border_subtle};
    selection-background-color: {p.selection};
    selection-color: {p.selection_text};
    outline: 0;
}}

QTreeWidget#ExplorerTree {{
    background-color: {p.sidebar};
    border: none;
    border-right: 1px solid {p.border_subtle};
    border-radius: 0px;
    padding: 8px 4px;
}}

QTreeWidget:focus, QTableView:focus, QTableWidget:focus {{
    border: 2px solid {p.focus};
}}

QTreeWidget::item {{
    padding: 7px 10px;
    border-radius: 6px;
    margin: 1px 4px;
}}

QTreeWidget::item:hover {{
    background-color: {p.elevated};
}}

QTreeWidget::item:selected {{
    background-color: {p.selection};
    color: {p.selection_text};
    border-left: 3px solid {p.focus};
}}

/* Without this the selection also fills a separate square left of the item */
QTreeWidget#ExplorerTree::branch:selected {{
    background-color: {p.sidebar};
}}

QHeaderView::section {{
    background-color: {p.sidebar};
    color: {p.text_secondary};
    border: none;
    border-bottom: 1px solid {p.border_subtle};
    border-right: 1px solid {p.border_subtle};
    padding: 8px 10px;
    font-size: 13px;
    font-weight: 600;
}}

/* Progress Bar */
QProgressBar {{
    background-color: {p.input};
    color: {p.text_primary};
    border: 1px solid {p.border_strong};
    border-radius: 6px;
    text-align: center;
    font-family: '{mono_font}', 'Consolas', monospace;
    font-size: 12px;
    font-weight: 600;
    min-height: {scaled(20)}px;
}}

QProgressBar::chunk {{
    background-color: {p.progress_fills.get(TaskStatus.DOWNLOADING, p.blue)};
    border-radius: 5px;
}}

/* Settings section list & read-only text blocks */
QListWidget#SettingsSections, QPlainTextEdit {{
    background-color: {p.surface};
    color: {p.text_primary};
    border: 1px solid {p.border_subtle};
    border-radius: 8px;
    padding: 6px;
    outline: 0;
}}

QListWidget#SettingsSections:focus, QPlainTextEdit:focus {{
    border: 2px solid {p.focus};
}}

QListWidget#SettingsSections::item {{
    padding: 8px 10px;
    border-radius: 6px;
}}

QListWidget#SettingsSections::item:hover {{
    background-color: {p.elevated};
}}

QListWidget#SettingsSections::item:selected {{
    background-color: {p.selection};
    color: {p.selection_text};
    border-left: 3px solid {p.focus};
}}

/* Menu bar */
QMenuBar {{
    background-color: {p.sidebar};
    color: {p.text_primary};
    border-bottom: 1px solid {p.border_subtle};
    padding: 2px 6px;
}}

QMenuBar::item {{
    background: transparent;
    padding: 5px 10px;
    border-radius: 6px;
}}

QMenuBar::item:selected, QMenuBar::item:pressed {{
    background-color: {p.elevated};
}}

/* Context Menus & Splitters */
QMenu {{
    background-color: {p.surface};
    color: {p.text_primary};
    border: 1px solid {p.border_strong};
    border-radius: 8px;
    padding: 6px;
}}

QMenu::item {{
    padding: 7px 20px;
    border-radius: 6px;
}}

QMenu::item:selected {{
    background-color: {p.accent_fill};
    color: {p.on_accent};
}}

QMenu::separator {{
    height: 1px;
    background-color: {p.border_subtle};
    margin: 4px 8px;
}}

QScrollArea#PageScroll {{
    border: none;
}}

QSplitter::handle {{
    background-color: {p.border_subtle};
    width: 2px;
}}

QSplitter::handle:hover {{
    background-color: {p.blue};
}}

QStatusBar {{
    background-color: {p.window};
    color: {p.text_secondary};
    border-top: 1px solid {p.border_subtle};
    font-size: 12px;
}}

/* Subtle dark scrollbars */
QScrollBar:vertical {{
    background-color: {p.sidebar};
    width: 10px;
    margin: 0px;
}}

QScrollBar::handle:vertical {{
    background-color: {p.border_strong};
    min-height: 24px;
    border-radius: 5px;
}}

QScrollBar::handle:vertical:hover {{
    background-color: {p.blue};
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}

QScrollBar:horizontal {{
    background-color: {p.sidebar};
    height: 10px;
    margin: 0px;
}}

QScrollBar::handle:horizontal {{
    background-color: {p.border_strong};
    min-width: 24px;
    border-radius: 5px;
}}

QScrollBar::handle:horizontal:hover {{
    background-color: {p.blue};
}}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0px;
}}
"""


class ThemeNotifier(QObject):
    """Tells widgets that draw their own colours to repaint after a theme change."""

    changed = Signal()


_notifier: ThemeNotifier | None = None


def theme_notifier() -> ThemeNotifier:
    """Return the application-wide theme change notifier."""
    global _notifier
    if _notifier is None:
        _notifier = ThemeNotifier()
    return _notifier


def apply_app_theme(app: QApplication, mode: str = THEME_SYSTEM) -> Palette:
    """Show a theme mode (system, dark or light) in every open window."""
    global _active_palette, _active_mode, _text_scale
    _active_mode = normalize_theme(mode)
    _active_palette = palette_for_mode(_active_mode)
    _text_scale = windows_text_scale()
    app.setFont(create_ui_font(10))
    app.setStyleSheet(
        scale_stylesheet_fonts(
            build_stylesheet(select_ui_font_family(), select_mono_font_family(), _active_palette),
            _text_scale,
        )
    )
    for widget in app.topLevelWidgets():
        if widget.isWindow() and widget.testAttribute(Qt.WidgetAttribute.WA_WState_Created):
            apply_windows_frame(widget)
    theme_notifier().changed.emit()
    return _active_palette


def follow_windows_theme(app: QApplication) -> None:
    """Re-apply the "as in Windows" theme when the user switches Windows dark/light mode."""
    hints = app.styleHints()

    def _on_scheme_changed(_scheme: Qt.ColorScheme) -> None:
        if _active_mode == THEME_SYSTEM:
            apply_app_theme(app, THEME_SYSTEM)

    hints.colorSchemeChanged.connect(_on_scheme_changed)


def progress_bar_qss_for_status(status: TaskStatus) -> str:
    """Return a targeted QProgressBar stylesheet matching the task's semantic color."""
    p = _active_palette
    return scale_stylesheet_fonts(
        f"QProgressBar {{ background-color: {p.input}; color: {p.text_primary}; "
        f"border: 1px solid {p.border_strong}; border-radius: 6px; text-align: center; "
        f"font-size: 12px; font-weight: 600; min-height: {scaled(20)}px; }}"
        f"QProgressBar::chunk {{ background-color: {progress_fill_color(status)}; "
        f"border-radius: 5px; }}",
        _text_scale,
    )

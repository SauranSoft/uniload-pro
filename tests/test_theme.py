"""Dark, light and "as in Windows" themes (14.2)."""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from uniload_core.database import TaskDatabase
from uniload_core.manager import DownloadManager
from uniload_core.models import TaskStatus
from uniload_core.settings import (
    THEME_DARK,
    THEME_LIGHT,
    THEME_MODES,
    THEME_SYSTEM,
    AppSettings,
    load_settings,
    normalize_theme,
    save_settings,
)
from uniload_ui import theme
from uniload_ui.settings_dialog import SettingsDialog
from uniload_ui.theme import (
    DARK,
    LIGHT,
    Palette,
    active_palette,
    apply_app_theme,
    build_stylesheet,
    palette_for_mode,
    progress_fill_color,
    status_accent_color,
    theme_notifier,
)
from uniload_ui.v13_app import UniLoadV13Window


@pytest.fixture
def qapp() -> Iterator[QApplication]:
    existing = QApplication.instance()
    app = existing if isinstance(existing, QApplication) else QApplication([])
    yield app
    apply_app_theme(app, THEME_DARK)  # Leave other tests the historical dark look


def _luminance(hex_color: str) -> float:
    def channel(value: int) -> float:
        c = value / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (int(hex_color[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast(first: str, second: str) -> float:
    light, dark = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


# --- Setting ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("dark", "dark"), ("LIGHT", "light"), (" system ", "system"), ("blue", "system"),
     ("", "system"), (None, "system")],
)  # fmt: skip
def test_normalize_theme(raw: str | None, expected: str) -> None:
    assert normalize_theme(raw) == expected


def test_theme_setting_round_trip(tmp_path: Path) -> None:
    db = TaskDatabase(tmp_path / "state.db")
    try:
        assert load_settings(db).theme == THEME_SYSTEM
        save_settings(db, AppSettings(theme=THEME_LIGHT))
        assert load_settings(db).theme == THEME_LIGHT
        db.set_settings({"ui_theme": "neon"})
        assert load_settings(db).theme == THEME_SYSTEM
    finally:
        db.close()


# --- Palettes ---------------------------------------------------------------------------


@pytest.mark.parametrize("palette", [DARK, LIGHT], ids=["dark", "light"])
def test_palettes_define_every_colour(palette: Palette) -> None:
    for item in dataclasses.fields(palette):
        value = getattr(palette, item.name)
        if isinstance(value, str) and item.name != "name":
            assert len(value) == 7 and value.startswith("#"), item.name


@pytest.mark.parametrize("palette", [DARK, LIGHT], ids=["dark", "light"])
def test_main_text_is_readable(palette: Palette) -> None:
    """WCAG 2.2 AA: 4.5:1 for normal text on every surface it is drawn on."""
    for surface in (palette.window, palette.sidebar, palette.surface, palette.input):
        assert contrast(palette.text_primary, surface) >= 4.5
        assert contrast(palette.text_secondary, surface) >= 4.5


def test_light_status_colours_are_readable_on_white() -> None:
    for name in ("blue", "emerald", "cyan", "turbo", "violet", "amber", "crimson", "text_muted"):
        assert contrast(getattr(LIGHT, name), LIGHT.surface) >= 4.5, name


def test_light_badges_and_buttons_are_readable() -> None:
    for fg, bg in (
        (LIGHT.badge_blue_fg, LIGHT.badge_blue_bg),
        (LIGHT.badge_violet_fg, LIGHT.badge_violet_bg),
        (LIGHT.badge_emerald_fg, LIGHT.badge_emerald_bg),
        (LIGHT.badge_amber_fg, LIGHT.badge_amber_bg),
        (LIGHT.badge_crimson_fg, LIGHT.badge_crimson_bg),
        (LIGHT.danger_fg, LIGHT.danger_bg),
        (LIGHT.warning_fg, LIGHT.warning_bg),
        (LIGHT.on_accent, LIGHT.blue),
        (LIGHT.selection_text, LIGHT.selection),
    ):
        assert contrast(fg, bg) >= 4.5, (fg, bg)


def test_light_progress_percent_stays_readable(qapp: QApplication) -> None:
    apply_app_theme(qapp, THEME_LIGHT)
    for status in TaskStatus:
        assert contrast(LIGHT.text_primary, progress_fill_color(status)) >= 4.5, status


@pytest.mark.parametrize("palette", [DARK, LIGHT], ids=["dark", "light"])
def test_stylesheet_has_no_unfilled_colours(palette: Palette) -> None:
    qss = build_stylesheet("Segoe UI", "Consolas", palette)
    assert "{" in qss and "p." not in qss
    assert palette.window in qss
    # Disabled Pause/Cancel buttons must not look clickable
    assert "QPushButton#DangerButton:disabled" in qss
    assert "QPushButton#WarningButton:disabled" in qss


def test_dark_palette_keeps_the_previous_look() -> None:
    assert (DARK.window, DARK.surface, DARK.blue) == ("#111318", "#1E222B", "#3B82F6")


# --- Choosing and applying ----------------------------------------------------------------


def test_system_mode_follows_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(theme, "windows_prefers_dark", lambda: False)
    assert palette_for_mode(THEME_SYSTEM) is LIGHT
    monkeypatch.setattr(theme, "windows_prefers_dark", lambda: True)
    assert palette_for_mode(THEME_SYSTEM) is DARK
    assert palette_for_mode(THEME_LIGHT) is LIGHT
    assert palette_for_mode(THEME_DARK) is DARK


def test_applying_a_theme_repaints_and_notifies(qapp: QApplication) -> None:
    events: list[str] = []
    theme_notifier().changed.connect(lambda: events.append("changed"))
    apply_app_theme(qapp, THEME_LIGHT)
    assert active_palette() is LIGHT
    assert LIGHT.window in qapp.styleSheet()
    assert status_accent_color(TaskStatus.FAILED) == LIGHT.status_error
    apply_app_theme(qapp, THEME_DARK)
    assert active_palette() is DARK
    assert status_accent_color(TaskStatus.FAILED) == DARK.status_error
    assert len(events) >= 2


def test_colorref_byte_order() -> None:
    assert theme._colorref("#171A21") == 0x00211A17
    assert theme._colorref("#F3F4F6") == 0x00F6F4F3


def test_settings_dialog_returns_theme(qapp: QApplication, tmp_path: Path) -> None:
    del qapp
    with DownloadManager(base_data_dir=tmp_path / "appdata") as manager:
        dialog = SettingsDialog(manager.settings, default_paths=manager.default_paths)
        assert [dialog.combo_theme.itemData(i) for i in range(3)] == list(THEME_MODES)
        assert dialog.combo_theme.currentData() == THEME_SYSTEM
        dialog.combo_theme.setCurrentIndex(dialog.combo_theme.findData(THEME_LIGHT))
        dialog._accept()
        assert dialog.result_settings is not None
        assert dialog.result_settings.theme == THEME_LIGHT


def test_open_window_recolours_live(qapp: QApplication, tmp_path: Path) -> None:
    with DownloadManager(base_data_dir=tmp_path / "appdata") as manager:
        window = UniLoadV13Window(manager, owns_manager=False)
        try:
            apply_app_theme(qapp, THEME_LIGHT)
            assert LIGHT.input in window.details_panel.progress_bar.styleSheet()
            apply_app_theme(qapp, THEME_DARK)
            assert DARK.input in window.details_panel.progress_bar.styleSheet()
        finally:
            window.close()

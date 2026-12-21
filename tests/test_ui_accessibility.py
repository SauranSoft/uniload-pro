"""15.0.1 fixes from the Apple HIG audit: contrast, text size, icons, menu bar, safe cancel."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Self

import pytest
from PySide6.QtWidgets import QApplication

from uniload_core.manager import DownloadManager
from uniload_core.models import MediaCategory, TaskStatus
from uniload_core.settings import THEME_DARK, THEME_LIGHT
from uniload_ui import icons, theme
from uniload_ui.theme import DARK, LIGHT, Palette, apply_app_theme

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    existing: object = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    return QApplication([])


def _luminance(hex_color: str) -> float:
    channels = [int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(foreground: str, background: str) -> float:
    high, low = sorted((_luminance(foreground), _luminance(background)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize("palette", [LIGHT, DARK], ids=["light", "dark"])
def test_status_text_meets_contrast_on_rows(palette: Palette) -> None:
    # accessibility.md > Vision: text up to 17 pt needs 4.5:1, in both appearances
    theme._active_palette = palette  # noqa: SLF001
    try:
        for status in TaskStatus:
            color = theme.status_accent_color(status)
            for row in (palette.surface, palette.alt_row):
                assert contrast(color, row) >= 4.5, (palette.name, status, color, row)
    finally:
        theme._active_palette = DARK  # noqa: SLF001


@pytest.mark.parametrize("palette", [LIGHT, DARK], ids=["light", "dark"])
def test_white_text_on_accent_fills(palette: Palette) -> None:
    assert contrast(palette.on_accent, palette.accent_fill) >= 4.5
    assert contrast(palette.on_accent, palette.accent_fill_hover) >= 4.5


@pytest.mark.parametrize("palette", [LIGHT, DARK], ids=["light", "dark"])
def test_progress_percentage_readable_over_fills(palette: Palette) -> None:
    for status in TaskStatus:
        fill = palette.progress_fills[status]
        assert contrast(palette.text_primary, fill) >= 4.5, (palette.name, status, fill)


def test_primary_button_uses_the_accent_fill(qapp: QApplication) -> None:
    apply_app_theme(qapp, THEME_DARK)
    sheet = qapp.styleSheet()
    primary = sheet.split("QPushButton#PrimaryButton {", 1)[1].split("}", 1)[0]
    assert f"background-color: {DARK.accent_fill}" in primary


def test_stylesheet_fonts_scale() -> None:
    qss = "a { font-size: 14px; } b { font-size: 20px; }"
    assert theme.scale_stylesheet_fonts(qss, 1.0) == qss
    assert theme.scale_stylesheet_fonts(qss, 1.5) == "a { font-size: 21px; } b { font-size: 30px; }"


def test_windows_text_size_enlarges_the_interface(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    # accessibility.md > Vision: "Support larger text sizes", ideally up to 200 percent
    monkeypatch.setattr(theme, "windows_text_scale", lambda: 2.0)
    try:
        apply_app_theme(qapp, THEME_LIGHT)
        assert theme.text_scale() == 2.0
        assert "font-size: 28px" in qapp.styleSheet()  # base text, 14 px at 100 %
        assert qapp.font().pointSizeF() == pytest.approx(20.0)
        assert theme.scaled(36) == 72
        assert "font-size: 24px" in theme.progress_bar_qss_for_status(TaskStatus.PENDING)
    finally:
        monkeypatch.setattr(theme, "windows_text_scale", lambda: 1.0)
        apply_app_theme(qapp, THEME_DARK)
    assert theme.text_scale() == 1.0


def test_text_scale_is_clamped(monkeypatch: pytest.MonkeyPatch) -> None:
    if theme.sys.platform != "win32":
        assert theme.windows_text_scale() == 1.0
        return
    import winreg  # noqa: PLC0415

    class _Key:
        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

    for raw, expected in ((300, theme.MAX_TEXT_SCALE), (150, 1.5), (50, 1.0)):
        monkeypatch.setattr(winreg, "OpenKey", lambda *_a, **_k: _Key())
        monkeypatch.setattr(winreg, "QueryValueEx", lambda _k, _n, v=raw: (v, 4))
        assert theme.windows_text_scale() == expected


def test_every_icon_renders(qapp: QApplication) -> None:
    del qapp
    for name in icons.ICON_NAMES:
        assert not icons.icon(name, "#123456").isNull(), name
    assert set(icons.STATUS_ICONS) == set(TaskStatus)
    assert set(icons.CATEGORY_ICONS) == set(MediaCategory)
    assert set(icons.STATUS_ICONS.values()) <= icons.ICON_NAMES
    assert set(icons.CATEGORY_ICONS.values()) <= icons.ICON_NAMES


def test_interface_code_has_no_emoji() -> None:
    emoji = re.compile("[\U0001f000-\U0001faff\u2600-\u27bf\u2b00-\u2bff\u23e9-\u23ff\ufe0f]")
    for path in sorted((PROJECT_ROOT / "uniload_ui").glob("*.py")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            assert not emoji.search(line), f"{path.name}:{number}: {line.strip()}"


class _FakeWorker:
    def __init__(self) -> None:
        self.cancelled: list[bool] = []
        self.is_paused = False

    def isRunning(self) -> bool:  # noqa: N802 - mirrors QThread
        return True

    def cancel(self, *, wipe: bool) -> None:
        self.cancelled.append(wipe)


def test_every_command_button_is_in_the_menu_bar(qapp: QApplication, tmp_path: Path) -> None:
    del qapp
    from uniload_ui.v13_app import UniLoadV13Window  # noqa: PLC0415

    with DownloadManager(base_data_dir=tmp_path / "appdata") as manager:
        window = UniLoadV13Window(manager, owns_manager=False)
        try:
            pairs = {
                window.action_pause: window.btn_pause,
                window.action_cancel: window.btn_cancel,
                window.action_restart: window.btn_restart,
                window.action_clear: window.btn_clear,
                window.action_lan: window.btn_lan,
            }
            window._sync_menu_actions()  # noqa: SLF001
            for action, button in pairs.items():
                assert action.isEnabled() == button.isEnabled(), action.text()
            # Nothing selected yet: the selection commands are unavailable but still listed
            assert window.action_copy_url.isEnabled() is False
            assert window.action_copy_url.isVisible() is True

            before = window.btn_lan.isChecked()
            window.action_lan.trigger()
            assert window.btn_lan.isChecked() is not before
            window.action_lan.trigger()
            assert window.btn_lan.isChecked() is before

            window.action_details.trigger()
            assert window.details_panel.btn_toggle.isChecked() is True
        finally:
            window.close()


@pytest.mark.parametrize("restart", [False, True])
def test_cancel_asks_before_discarding_a_large_download(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restart: bool
) -> None:
    del qapp
    import uniload_ui.v13_app as app_module  # noqa: PLC0415

    asked: list[str] = []
    answer = {"value": False}

    def fake_confirm(_parent: object, title: str, _text: str, **_kw: str) -> bool:
        asked.append(title)
        return answer["value"]

    monkeypatch.setattr(app_module.messages, "confirm_destructive", fake_confirm)
    with DownloadManager(base_data_dir=tmp_path / "appdata") as manager:
        window = app_module.UniLoadV13Window(manager, owns_manager=False)
        worker = _FakeWorker()
        window._active_worker = worker  # type: ignore[assignment]  # noqa: SLF001
        action = window.restart_active_download if restart else window.cancel_active_download
        try:
            # A small part goes without a question
            window._active_downloaded = app_module.CONFIRM_DISCARD_BYTES - 1  # noqa: SLF001
            action()
            assert asked == [] and worker.cancelled == [True]

            # A large part: "Keep downloading" keeps it
            worker.cancelled.clear()
            window._active_downloaded = app_module.CONFIRM_DISCARD_BYTES  # noqa: SLF001
            action()
            assert len(asked) == 1 and worker.cancelled == []

            # Confirmed: the part is discarded
            answer["value"] = True
            action()
            assert worker.cancelled == [True]
        finally:
            window._active_worker = None  # noqa: SLF001
            window.close()


def test_confirm_destructive_defaults_to_the_safe_button(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    del qapp
    from PySide6.QtWidgets import QMessageBox  # noqa: PLC0415

    from uniload_ui import messages  # noqa: PLC0415

    seen: dict[str, object] = {}

    def fake_exec(box: QMessageBox) -> int:
        default = box.defaultButton()
        escape = box.escapeButton()
        seen["default"] = default.text() if default is not None else None
        seen["escape"] = escape.text() if escape is not None else None
        seen["buttons"] = [b.text() for b in box.buttons()]
        return 0

    monkeypatch.setattr(QMessageBox, "exec", fake_exec)
    confirmed = messages.confirm_destructive(
        None, "Cancel?", "Text", confirm_label="Delete", keep_label="Keep"
    )
    assert confirmed is False
    assert seen["default"] == "Keep" and seen["escape"] == "Keep"
    assert "Yes" not in seen["buttons"] and "No" not in seen["buttons"]

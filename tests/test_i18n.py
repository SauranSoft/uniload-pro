"""Interface languages: catalog completeness, language choice and translated widgets."""

from __future__ import annotations

import ast
import dataclasses
import re
import string
from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from uniload_core import i18n
from uniload_core.config import QUALITY_BEST, CoreConfig
from uniload_core.database import TaskDatabase
from uniload_core.engines.base import format_eta, format_speed
from uniload_core.manager import DownloadManager
from uniload_core.models import EngineKind, MediaCategory, ProbeResult, TaskStatus
from uniload_core.settings import AppSettings, load_settings, save_settings
from uniload_ui import add_dialog
from uniload_ui.add_dialog import expected_turbo_threads
from uniload_ui.theme import status_display_label
from uniload_ui.v13_app import UniLoadV13Window, install_qt_translator, resolve_interface_language
from uniload_ui.workers import format_bytes

PROJECT_ROOT = Path(__file__).resolve().parents[1]
_CYRILLIC = re.compile(r"[А-Яа-яЁёӘәҒғҚқҢңӨөҰұҮүҺһІі]")


@pytest.fixture(autouse=True)
def _restore_language() -> Iterator[None]:
    """Every test starts and ends in the reference language (Russian)."""
    i18n.set_language(i18n.REFERENCE_LANGUAGE)
    yield
    i18n.set_language(i18n.REFERENCE_LANGUAGE)


@pytest.fixture
def qapp() -> QApplication:
    app = QApplication.instance()
    return app if isinstance(app, QApplication) else QApplication([])


def _fields(text: str) -> list[tuple[str, str]]:
    return sorted(
        (name, spec) for _, name, spec, _ in string.Formatter().parse(text) if name is not None
    )


# --- Catalogs ---------------------------------------------------------------------------


@pytest.mark.parametrize("code", ["kk", "en"])
def test_catalog_has_every_reference_key(code: str) -> None:
    reference = i18n.catalog(i18n.REFERENCE_LANGUAGE)
    translated = i18n.catalog(code)
    assert set(translated) == set(reference)


@pytest.mark.parametrize("code", ["kk", "en"])
def test_catalog_keeps_placeholders_and_shortcuts(code: str) -> None:
    reference = i18n.catalog(i18n.REFERENCE_LANGUAGE)
    translated = i18n.catalog(code)
    for key, text in reference.items():
        assert _fields(translated[key]) == _fields(text), key
        # Menu shortcuts follow a tab: "Settings…\tCtrl+,"
        assert translated[key].partition("\t")[2] == text.partition("\t")[2], key
        assert translated[key].strip(), key


def test_every_language_formats_every_key() -> None:
    sample = {
        "path": "C:/x", "name": "a", "min": 1, "max": 2, "default": 8, "threshold": 16,
        "media_max": 16, "version": "14.1", "developer": "D", "year": 2026, "status": 404,
        "error": "e", "arch": "x64", "bitrate": "128k", "ext": "m4a", "max_mb": 5,
        "index": 1, "count": 2, "error_type": "E", "reason": "r", "free_mb": 1,
        "required_mb": 2, "ip": "10.0.0.1", "host": "h", "port": 80, "hours": 1,
        "minutes": 2, "seconds": 3, "actual": 1, "expected": 2, "algo": "md5",
        "threads": 4, "size": 1, "total": 2, "downloaded": 1, "free": "1 MB",
        "success": 1, "skipped": 0, "failed": 0, "source": "s", "value": "1.0", "code": 7,
        "limit": 9, "number": 1, "device": "d", "percent": 100, "container": "MP4",
        "order": "o", "folder": "f", "ffmpeg": "yes", "deno": "yes",
    }  # fmt: skip
    for code in i18n.supported_languages():
        i18n.set_language(code)
        for key in i18n.catalog(code):
            assert i18n.tr(key, **sample) != key


def test_kazakh_catalog_is_kazakh_cyrillic() -> None:
    kazakh_letters = re.compile(r"[ӘәҒғҚқҢңӨөҰұҮүІі]")
    catalog = i18n.catalog("kk")
    assert sum(1 for text in catalog.values() if kazakh_letters.search(text)) > len(catalog) // 2


def test_developer_name_per_language() -> None:
    assert i18n.catalog("ru")["about.developer_name"] == "Саурансофт"
    assert i18n.catalog("kk")["about.developer_name"] == "Саурансофт"
    assert i18n.catalog("en")["about.developer_name"] == "Sauransoft"


def test_no_cyrillic_text_left_in_code() -> None:
    """Interface text lives in uniload_core/locales; code may only hold it in comments."""
    allowed = {"APP_DEVELOPER", "LANGUAGE_NATIVE_NAMES"}
    offenders: list[str] = []
    for package in ("uniload_core", "uniload_ui"):
        for path in (PROJECT_ROOT / package).rglob("*.py"):
            if path.parent.name == "locales":
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            docstrings = {
                id(node.body[0].value)
                for node in ast.walk(tree)
                if isinstance(
                    node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
                )
                and node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
            }
            allowed_values = {
                id(sub)
                for node in ast.walk(tree)
                if isinstance(node, ast.Assign | ast.AnnAssign)
                for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
                if isinstance(target, ast.Name) and target.id in allowed
                for sub in ast.walk(node)
            }
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and _CYRILLIC.search(node.value)
                    and id(node) not in docstrings
                    and id(node) not in allowed_values
                ):
                    offenders.append(f"{path.relative_to(PROJECT_ROOT)}:{node.lineno}")
    assert offenders == []


# --- Choosing the language --------------------------------------------------------------


@pytest.mark.parametrize(
    ("langid", "expected"),
    [(0x043F, "kk"), (0x0419, "ru"), (0x0819, "ru"), (0x0409, "en"), (0x0809, "en"),
     (0x0407, "en"), (0x0422, "en"), (0, "en")],
)  # fmt: skip
def test_windows_language_mapping(langid: int, expected: str) -> None:
    assert i18n.language_from_windows_langid(langid) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("kk", "kk"), ("RU", "ru"), (" en ", "en"), ("de", None), ("", None), (None, None)],
)
def test_normalize_language(raw: str | None, expected: str | None) -> None:
    assert i18n.normalize_language(raw) == expected


def test_unknown_language_falls_back_to_english() -> None:
    assert i18n.set_language("de") == "en"
    assert i18n.tr("settings.ok") == "OK"


def test_language_setting_round_trip(tmp_path: Path) -> None:
    db = TaskDatabase(tmp_path / "state.db")
    try:
        assert load_settings(db).language is None
        save_settings(db, AppSettings(language="kk"))
        assert load_settings(db).language == "kk"
        db.set_settings({"ui_language": "xx"})
        assert load_settings(db).language is None
    finally:
        db.close()


def test_first_launch_stores_windows_language(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # On a computer with UniLoad Pro installed the registry holds the installer's language
    monkeypatch.setattr("uniload_ui.v13_app.installer_language", lambda: None)
    monkeypatch.setattr("uniload_ui.v13_app.detect_windows_language", lambda: "kk")
    with DownloadManager(base_data_dir=tmp_path / "appdata") as manager:
        assert resolve_interface_language(manager) == "kk"
        assert manager.settings.language == "kk"
    with DownloadManager(base_data_dir=tmp_path / "appdata") as manager:
        # The stored choice wins over the Windows language from now on
        monkeypatch.setattr("uniload_ui.v13_app.detect_windows_language", lambda: "en")
        assert resolve_interface_language(manager) == "kk"
        assert i18n.active_language() == "kk"


@pytest.mark.parametrize("code", ["kk", "ru"])
def test_qt_translation_is_available(qapp: QApplication, code: str) -> None:
    translator = install_qt_translator(qapp, code)
    assert translator is not None
    qapp.removeTranslator(translator)


def test_english_needs_no_qt_translation(qapp: QApplication) -> None:
    assert install_qt_translator(qapp, "en") is None


# --- Translated text in use -------------------------------------------------------------


def test_units_follow_the_language() -> None:
    i18n.set_language("en")
    assert format_bytes(2048) == "2.0 KB"
    assert format_speed(3 * 1024 * 1024) == "3.00 MB/s"
    assert format_eta(3725) == "1 h 02 min"
    i18n.set_language("kk")
    assert format_bytes(2048) == "2.0 КБ"
    assert format_eta(65) == "1 мин 05 с"


def test_status_labels_follow_the_language() -> None:
    i18n.set_language("en")
    assert status_display_label(TaskStatus.COMPLETED) == "Done"
    i18n.set_language("kk")
    assert status_display_label(TaskStatus.PAUSED) == "Үзіліс"


def test_interface_text_has_no_emoji() -> None:
    # Icons come from uniload_ui/icons.py: emoji were read aloud by screen readers
    # and could not follow the theme (Apple HIG audit, 15.0.1)
    emoji = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u23E9-\u23FF\uFE0F]")
    for code in i18n.supported_languages():
        for key, text in i18n.catalog(code).items():
            assert not emoji.search(text), (code, key, text)


def test_quality_presets_keep_the_tokens_the_core_parses() -> None:
    video = [label for label in add_dialog._FALLBACK_VIDEO_QUALITIES if label is not None]
    assert any("2160" in label or "4K" in label for label in video)
    assert any("1080" in label for label in video)
    assert QUALITY_BEST == "best"
    for code in i18n.supported_languages():
        assert not re.search(r"\d", i18n.catalog(code)["add.quality.best"])


@pytest.mark.parametrize("code", ["kk", "ru", "en"])
def test_main_window_builds_in_every_language(
    qapp: QApplication, tmp_path: Path, code: str
) -> None:
    del qapp
    i18n.set_language(code)
    with DownloadManager(base_data_dir=tmp_path / "appdata") as manager:
        window = UniLoadV13Window(manager, owns_manager=False)
        try:
            assert window.btn_pause.text() == i18n.catalog(code)["main.pause"]
            assert window.restart_requested is False
        finally:
            window.close()


def test_link_field_has_its_own_row(qapp: QApplication, tmp_path: Path) -> None:
    """The quick link field must not share its row with the download control buttons."""
    del qapp
    with DownloadManager(base_data_dir=tmp_path / "appdata") as manager:
        window = UniLoadV13Window(manager, owns_manager=False)
        try:
            window.resize(1000, 700)
            window.show()
            QApplication.processEvents()
            url_y = window.quick_url_input.mapTo(window, window.quick_url_input.rect().center()).y()
            add_y = window.btn_add.mapTo(window, window.btn_add.rect().center()).y()
            assert add_y == pytest.approx(url_y, abs=4)
            for button in (window.btn_pause, window.btn_cancel, window.btn_clear):
                url_bottom = window.quick_url_input.mapTo(
                    window, window.quick_url_input.rect().bottomLeft()
                ).y()
                assert button.mapTo(window, button.rect().topLeft()).y() > url_bottom
            # The first row holds only the link field and its three buttons, so the field
            # takes all the width they leave
            row_width = (
                window.quick_url_input.width()
                + window.btn_add.width()
                + window.btn_browser.width()
                + window.btn_import.width()
            )
            assert row_width >= window.width() - 70
        finally:
            window.close()


# --- New download window ----------------------------------------------------------------


def _probe(total: int | None, *, single: bool = False, ranges: bool = True) -> ProbeResult:
    return ProbeResult(
        source_url="https://example.com/a.zip",
        final_url="https://example.com/a.zip",
        filename="a.zip",
        total_bytes=total,
        supports_ranges=ranges,
        engine=EngineKind.TURBO,
        category=MediaCategory.FILE,
        site_key="example.com",
        requires_single_thread=single,
    )


@pytest.mark.parametrize(
    ("threads", "total_mb", "single", "ranges", "expected"),
    [
        (8, 1000, False, True, 8),
        (32, 1000, False, True, 32),
        (32, 20, False, True, 2),
        (8, 4, False, True, 1),
        (8, 1000, True, True, 1),
        (8, 1000, False, False, 1),
        (1, 1000, False, True, 1),
    ],
)
def test_new_download_window_shows_real_thread_count(
    threads: int, total_mb: int, single: bool, ranges: bool, expected: int
) -> None:
    config = dataclasses.replace(CoreConfig(), threads=threads)
    probe = _probe(total_mb * 1024 * 1024, single=single, ranges=ranges)
    assert expected_turbo_threads(config, probe) == expected


def test_new_download_window_shows_configured_folder(tmp_path: Path) -> None:
    with DownloadManager(base_data_dir=tmp_path / "appdata") as manager:
        custom = tmp_path / "MyFiles"
        manager.apply_settings(dataclasses.replace(manager.settings, files_dir=custom))
        label = add_dialog._category_destination_label(
            manager.paths, MediaCategory.FILE, "example.com"
        )
        assert str(custom / "example.com") in label

"""Tests for 14.0 settings: storage, validation, application, and the new windows."""

from __future__ import annotations

import string
from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from uniload_core import i18n
from uniload_core.config import (
    APP_FULL_VERSION,
    DEFAULT_THREADS,
    MAX_MEDIA_FRAGMENT_THREADS,
    MAX_THREADS,
    THREADS_WARNING_THRESHOLD,
)
from uniload_core.database import TaskDatabase
from uniload_core.locales import ru
from uniload_core.manager import DownloadManager
from uniload_core.models import MediaCategory
from uniload_core.settings import (
    KEY_FOLDER_VIDEO,
    KEY_THREADS,
    AppSettings,
    SettingsError,
    clamp_threads,
    load_settings,
    save_settings,
    validate_download_folder,
)
from uniload_core.storage import (
    StorageError,
    ensure_category_root_dir,
    get_category_root_dir,
)
from uniload_ui.about_dialog import AboutDialog, find_licenses_dir, release_series
from uniload_ui.settings_dialog import SettingsDialog
from uniload_ui.theme import apply_app_theme
from uniload_ui.v13_app import UniLoadV13Window


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    existing: object = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    app = QApplication([])
    apply_app_theme(app)
    return app


@pytest.fixture()
def db(tmp_path: Path) -> Iterator[TaskDatabase]:
    database = TaskDatabase(tmp_path / "state.db")
    yield database
    database.close()


# --- Storage and validation of stored values -------------------------------------------


def test_empty_database_gives_defaults(db: TaskDatabase) -> None:
    settings = load_settings(db)
    assert settings == AppSettings()
    assert settings.threads == DEFAULT_THREADS == 8
    assert settings.video_dir is None and settings.files_dir is None


def test_settings_round_trip(db: TaskDatabase, tmp_path: Path) -> None:
    original = AppSettings(
        threads=24,
        video_dir=tmp_path / "Видео",
        music_dir=None,
        files_dir=tmp_path / "Files",
        check_updates=False,
    )
    save_settings(db, original)
    assert load_settings(db) == original


@pytest.mark.parametrize(
    ("stored", "expected"),
    [("1000", MAX_THREADS), ("0", 1), ("-5", 1), ("abc", DEFAULT_THREADS), (" 12 ", 12)],
)
def test_damaged_thread_values_are_clamped(db: TaskDatabase, stored: str, expected: int) -> None:
    db.set_setting(KEY_THREADS, stored)
    assert load_settings(db).threads == expected


def test_relative_stored_folder_is_ignored(db: TaskDatabase) -> None:
    db.set_setting(KEY_FOLDER_VIDEO, "relative\\folder")
    assert load_settings(db).video_dir is None


def test_lan_switch_of_older_versions_is_removed(tmp_path: Path) -> None:
    with DownloadManager(base_data_dir=tmp_path / "appdata") as manager:
        manager.db.set_setting("allow_private_ips", "1")
    with DownloadManager(base_data_dir=tmp_path / "appdata") as manager:
        assert manager.config.allow_private_ips is False
        assert manager.db.get_setting("allow_private_ips") is None


def test_missing_values_fall_back_to_given_defaults(db: TaskDatabase) -> None:
    defaults = AppSettings(threads=4, check_updates=False)
    assert load_settings(db, defaults) == defaults


def test_clamp_threads_limits() -> None:
    assert MAX_THREADS == 32
    assert clamp_threads(32) == 32
    assert clamp_threads(33) == 32
    assert clamp_threads(0) == 1
    assert MAX_MEDIA_FRAGMENT_THREADS == THREADS_WARNING_THRESHOLD == 16


# --- Folder validation -------------------------------------------------------------------


def test_valid_folder_is_created_and_accepted(tmp_path: Path) -> None:
    target = tmp_path / "Мои загрузки" / "Видео"
    resolved = validate_download_folder(target, data_dir=tmp_path / "appdata")
    assert resolved.is_dir()
    assert list(resolved.iterdir()) == []  # write test file removed


def test_relative_folder_is_refused(tmp_path: Path) -> None:
    with pytest.raises(SettingsError):
        validate_download_folder(Path("downloads"), data_dir=tmp_path)


def test_app_data_folder_is_refused(tmp_path: Path) -> None:
    data_dir = tmp_path / "appdata"
    data_dir.mkdir()
    with pytest.raises(SettingsError, match="служебные"):
        validate_download_folder(data_dir / "staging", data_dir=data_dir)


def test_system_folder_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_windows = tmp_path / "Windows"
    fake_windows.mkdir()
    monkeypatch.setenv("SystemRoot", str(fake_windows))
    with pytest.raises(SettingsError, match="системная"):
        validate_download_folder(fake_windows / "Temp", data_dir=tmp_path / "appdata")


def test_folder_under_a_file_is_refused(tmp_path: Path) -> None:
    blocker = tmp_path / "file.txt"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(SettingsError):
        validate_download_folder(blocker / "sub", data_dir=tmp_path / "appdata")


def test_unreachable_download_root_has_readable_error(tmp_path: Path) -> None:
    blocker = tmp_path / "file.txt"
    blocker.write_text("x", encoding="utf-8")
    with DownloadManager(base_data_dir=tmp_path / "appdata") as manager:
        manager.apply_settings(AppSettings(files_dir=blocker / "Files"))
        with pytest.raises(StorageError, match="недоступна"):
            ensure_category_root_dir(manager.paths, MediaCategory.FILE)


# --- Applying settings in the manager ------------------------------------------------------


def test_manager_applies_and_persists_settings(tmp_path: Path) -> None:
    data_dir = tmp_path / "appdata"
    video = tmp_path / "MyVideo"
    files = tmp_path / "MyFiles"
    with DownloadManager(base_data_dir=data_dir) as manager:
        default_files_root = get_category_root_dir(manager.paths, MediaCategory.FILE)
        assert default_files_root.name == "UniLoad"  # classic Downloads\UniLoad default
        assert manager.config.threads == 8

        manager.apply_settings(AppSettings(threads=20, video_dir=video, files_dir=files))
        assert manager.config.threads == 20
        assert get_category_root_dir(manager.paths, MediaCategory.VIDEO) == video
        assert get_category_root_dir(manager.paths, MediaCategory.FILE) == files
        assert get_category_root_dir(
            manager.paths, MediaCategory.AUDIO
        ) == get_category_root_dir(manager.default_paths, MediaCategory.AUDIO)

    with DownloadManager(base_data_dir=data_dir) as manager:
        assert manager.settings.threads == 20
        assert get_category_root_dir(manager.paths, MediaCategory.VIDEO) == video

        manager.apply_settings(AppSettings())
        assert get_category_root_dir(manager.paths, MediaCategory.FILE) == default_files_root
        assert manager.config.threads == 8


# --- Text catalog ------------------------------------------------------------------------


def test_tr_formats_and_reports_missing_keys() -> None:
    assert i18n.tr("about.version", version="14.0.0") == "Версия 14.0.0"
    assert i18n.tr("no.such.key") == "no.such.key"
    assert i18n.active_language() == "ru"


def test_catalog_placeholders_are_well_formed() -> None:
    for key, text in ru.MESSAGES.items():
        try:
            list(string.Formatter().parse(text))
        except ValueError as exc:  # a broken "{...}" would crash a window at runtime
            pytest.fail(f"{key}: {exc}")


# --- Windows ------------------------------------------------------------------------------


def test_settings_dialog_returns_edited_settings(qapp: QApplication, tmp_path: Path) -> None:
    del qapp
    with DownloadManager(base_data_dir=tmp_path / "appdata") as manager:
        dialog = SettingsDialog(manager.settings, default_paths=manager.default_paths)
        assert dialog.section_list.count() == 5  # Language, Appearance, Downloads, Folders, Updates
        assert dialog.combo_language.count() == 3
        assert dialog.spin_threads.maximum() == MAX_THREADS
        assert dialog.spin_threads.value() == 8
        assert dialog.lbl_threads_warning.isHidden()

        dialog.spin_threads.setValue(THREADS_WARNING_THRESHOLD + 1)
        assert not dialog.lbl_threads_warning.isHidden()
        assert dialog.spin_threads.accessibleDescription()

        video_row = dialog.folder_rows[0]
        assert video_row.path_edit.text() == str(manager.default_paths.videos_dir)
        assert not video_row.btn_reset.isEnabled()
        video_row.value = tmp_path / "Custom"
        video_row.refresh()
        assert video_row.btn_reset.isEnabled()

        dialog.combo_language.setCurrentIndex(dialog.combo_language.findData("kk"))
        assert dialog.check_updates.isChecked()
        dialog.check_updates.setChecked(False)
        dialog._accept()
        result = dialog.result_settings
        assert result is not None
        assert result.language == "kk"
        assert result.threads == THREADS_WARNING_THRESHOLD + 1
        assert result.video_dir == tmp_path / "Custom"
        assert result.files_dir is None
        assert result.check_updates is False


def test_about_dialog_shows_version_developer_and_news(qapp: QApplication) -> None:
    del qapp
    dialog = AboutDialog()
    assert dialog.lbl_version.text() == f"Версия {APP_FULL_VERSION}"
    assert release_series("14.0.0") == "14.0"
    texts = [label.text() for label in dialog.findChildren(type(dialog.lbl_version))]
    assert any("Саурансофт" in text for text in texts)
    assert any("LGPL-3.0" in text for text in texts)
    assert "«Загрузка»" in dialog.whats_new.toPlainText()
    assert (find_licenses_dir() / "QT_LGPL_NOTICE.txt").is_file()


def test_main_window_has_menus_and_blocks_settings_while_busy(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    del qapp
    with DownloadManager(base_data_dir=tmp_path / "appdata") as manager:
        window = UniLoadV13Window(manager, owns_manager=False)
        titles = [action.text() for action in window.menuBar().actions()]
        assert titles == ["&Файл", "&Загрузка", "&Вид", "С&ервис", "&Справка"]

        shown: list[str] = []
        monkeypatch.setattr(
            "uniload_ui.v13_app.messages.info",
            lambda _parent, title, _text: shown.append(title),
        )
        monkeypatch.setattr(UniLoadV13Window, "is_downloading", property(lambda _self: True))
        window.open_settings()
        assert shown == ["Идёт загрузка"]
        window.close()

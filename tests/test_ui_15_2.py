"""15.2 in the window: playlist report, history recovery notice, version number, link field."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QToolButton

import uniload_ui.v13_app as app_module
from uniload_core import i18n
from uniload_core.config import APP_FULL_VERSION
from uniload_core.i18n import tr
from uniload_core.manager import DownloadManager
from uniload_core.models import BatchSummary, DownloadTask, TaskStatus
from uniload_ui.theme import THEME_DARK, apply_app_theme
from uniload_ui.v13_app import UniLoadV13Window

REPORT = "Не скачано видео из плейлиста: 1\n2. <b>Клип</b>: закрытое видео"


@pytest.fixture
def qapp() -> QApplication:
    existing: object = QApplication.instance()
    app = existing if isinstance(existing, QApplication) else QApplication([])
    i18n.set_language("ru")
    apply_app_theme(app, THEME_DARK)
    return app


@pytest.fixture
def shown(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    texts: list[tuple[str, str]] = []
    for name in ("info", "warning", "critical"):
        monkeypatch.setattr(
            app_module.messages, name, lambda _parent, title, text: texts.append((title, text))
        )
    monkeypatch.setattr(app_module, "play_ui_sound", lambda _name: None)
    return texts


@pytest.fixture
def window(
    qapp: QApplication, tmp_path: Path, shown: list[tuple[str, str]]
) -> Iterator[UniLoadV13Window]:
    del qapp, shown
    with DownloadManager(base_data_dir=tmp_path) as manager:
        view = UniLoadV13Window(manager, owns_manager=False)
        yield view
        view.close()


def test_playlist_report_is_shown_and_stays_in_the_details(
    window: UniLoadV13Window, shown: list[tuple[str, str]]
) -> None:
    task = DownloadTask(
        url="https://example.com/list",
        status=TaskStatus.COMPLETED,
        filename="clip.mp4",
        error_message=REPORT,
    )
    window.manager.db.upsert_task(task)
    window._on_single_finished(task)
    assert shown == [(tr("main.playlist.partial"), REPORT)]
    assert window.details_panel.val_url_or_error.text() == REPORT


def test_complete_download_shows_no_message(
    window: UniLoadV13Window, shown: list[tuple[str, str]]
) -> None:
    task = DownloadTask(url="https://example.com/a", status=TaskStatus.COMPLETED, filename="a")
    window.manager.db.upsert_task(task)
    window._on_single_finished(task)
    assert shown == []


def test_batch_report_names_playlists_with_gaps(
    window: UniLoadV13Window, shown: list[tuple[str, str]]
) -> None:
    window._on_batch_finished(BatchSummary(success=2, partial=1))
    ((title, text),) = shown
    assert title == tr("main.batch.with_errors")
    assert text.endswith(tr("main.batch.partial", count=1))


def test_recovered_history_is_announced(
    qapp: QApplication, tmp_path: Path, shown: list[tuple[str, str]]
) -> None:
    del qapp
    with DownloadManager(base_data_dir=tmp_path) as manager:
        path = manager.paths.db_path
    path.write_bytes(b"broken" * 1000)
    with DownloadManager(base_data_dir=tmp_path) as manager:
        view = UniLoadV13Window(manager, owns_manager=False)
        view.report_history_recovery()
        copy = manager.db.damaged_copy
        view.close()
    assert shown == [
        (tr("main.recovery.title"), tr("main.recovery.from_backup", path=copy or "")),
    ]


def test_window_title_names_the_version(window: UniLoadV13Window) -> None:
    assert window.windowTitle().endswith(f"v{APP_FULL_VERSION}")


def test_icon_of_the_link_field_is_not_a_button(window: UniLoadV13Window) -> None:
    field = window.quick_url_input
    assert field.findChildren(QToolButton) == []
    window.resize(1100, 700)
    window.show()
    QApplication.processEvents()
    margin = field.textMargins().left()
    assert margin > 16
    # The icon is painted, and the text starts after it
    image = field.grab().toImage()
    field.set_icon(QIcon())
    assert field.grab().toImage() != image
    assert field.cursorRect().left() >= margin - 4

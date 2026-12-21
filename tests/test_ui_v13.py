"""Automated smoke and behavioral tests for the UniLoad Pro v13.0 UI and launcher."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

import uniload
from uniload_core.config import APP_VERSION_NUMBER
from uniload_core.manager import DownloadManager
from uniload_core.models import (
    DownloadTask,
    EngineKind,
    MediaCategory,
    ProgressSnapshot,
    TaskStatus,
)
from uniload_ui.details_panel import DetailsPanel
from uniload_ui.explorer_tree import TreeFilterKey, task_matches_filter
from uniload_ui.theme import apply_app_theme, status_accent_color, status_display_label
from uniload_ui.v13_app import UniLoadV13Window
from uniload_ui.workers import format_bytes


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    existing: object = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    app = QApplication([])
    apply_app_theme(app)
    return app


def test_launcher_delegates_to_v13_and_legacy_ui_removed() -> None:
    assert APP_VERSION_NUMBER == "15.0.0"
    assert hasattr(uniload, "main")
    assert not hasattr(uniload, "MainWindow")
    assert not hasattr(uniload, "STYLESHEET")


def test_theme_and_formatting_helpers() -> None:
    assert status_accent_color(TaskStatus.DOWNLOADING).startswith("#")
    assert "Готово" in status_display_label(TaskStatus.COMPLETED)
    assert format_bytes(None) == "Неизвестно"
    assert format_bytes(512) == "512 Б"
    assert format_bytes(2048) == "2.0 КБ"
    assert format_bytes(5 * 1024 * 1024) == "5.0 МБ"


def test_tree_filter_matching() -> None:
    video_done = DownloadTask(
        url="https://youtube.com/watch?v=1",
        engine=EngineKind.MEDIA,
        category=MediaCategory.VIDEO,
        status=TaskStatus.COMPLETED,
        filename="clip.mp4",
    )
    audio_err = DownloadTask(
        url="https://example.com/song.mp3",
        engine=EngineKind.TURBO,
        category=MediaCategory.AUDIO,
        status=TaskStatus.FAILED,
        filename="song.mp3",
    )

    assert task_matches_filter(video_done, TreeFilterKey.ALL) is True
    assert task_matches_filter(video_done, TreeFilterKey.COMPLETED) is True
    assert task_matches_filter(video_done, TreeFilterKey.VIDEO) is True
    assert task_matches_filter(video_done, TreeFilterKey.AUDIO) is False
    assert task_matches_filter(audio_err, TreeFilterKey.ERRORS) is True
    assert task_matches_filter(audio_err, TreeFilterKey.AUDIO) is True


def test_v13_window_renders_history_filters_and_details_drawer(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    del qapp
    with DownloadManager(base_data_dir=tmp_path / "appdata") as manager:
        t_video = DownloadTask(
            url="https://youtube.com/watch?v=abc",
            engine=EngineKind.MEDIA,
            category=MediaCategory.VIDEO,
            status=TaskStatus.COMPLETED,
            filename="demo.mp4",
            site_key="Youtube",
            total_bytes=20 * 1024 * 1024,
            downloaded_bytes=20 * 1024 * 1024,
            sha256="a" * 64,
        )
        t_file = DownloadTask(
            url="https://example.com/setup.exe",
            engine=EngineKind.TURBO,
            category=MediaCategory.FILE,
            status=TaskStatus.FAILED,
            filename="setup.exe",
            site_key="example.com",
            error_message="HTTP 404",
        )
        manager.db.upsert_task(t_video)
        manager.db.upsert_task(t_file)

        window = UniLoadV13Window(manager, owns_manager=False)
        assert window.downloads_table.rowCount() == 2

        window.explorer_tree.select_filter(TreeFilterKey.VIDEO)
        assert window.downloads_table.rowCount() == 1

        window.explorer_tree.select_filter(TreeFilterKey.ERRORS)
        assert window.downloads_table.rowCount() == 1

        # Use isHidden() because top-level window is not shown during headless tests
        assert window.details_panel.drawer.isHidden() is True
        window.details_panel.btn_toggle.setChecked(True)
        assert window.details_panel.drawer.isHidden() is False
        assert "Скрыть детали" in window.details_panel.btn_toggle.text()
        assert "HTTP 404" in window.details_panel.val_url_or_error.text()

        snap = ProgressSnapshot(
            task_id=t_file.task_id,
            status=TaskStatus.DOWNLOADING,
            message="setup.exe",
            percent=45,
            downloaded_bytes=4500,
            total_bytes=10000,
            speed_bps=2.5 * 1024 * 1024,
            eta_seconds=12,
            active_threads=8,
        )
        window.details_panel.apply_live_snapshot(snap, t_file)
        assert window.details_panel.progress_bar.value() == 45
        assert "8 пот." in window.details_panel.lbl_metrics.text()

        window.close()


def test_details_panel_empty_state(qapp: QApplication) -> None:
    del qapp
    panel = DetailsPanel()
    panel.show_task(None)
    assert panel.progress_bar.value() == 0
    assert panel.btn_open_folder.isEnabled() is False
    assert panel.btn_copy_sha.isEnabled() is False

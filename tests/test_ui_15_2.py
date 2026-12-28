"""15.2 in the window: playlist report, history recovery notice, version number, link field,
and the buttons of a download that really runs."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QToolButton

import uniload_ui.v13_app as app_module
from uniload_core import i18n
from uniload_core.config import APP_FULL_VERSION, CoreConfig
from uniload_core.i18n import tr
from uniload_core.manager import DownloadManager
from uniload_core.models import BatchSummary, DownloadTask, EngineKind, TaskStatus
from uniload_core.settings import AppSettings
from uniload_ui import messages
from uniload_ui.theme import THEME_DARK, apply_app_theme
from uniload_ui.v13_app import UniLoadV13Window
from uniload_ui.workers import DownloadRequest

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
        engine=EngineKind.MEDIA,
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
    window._summary = BatchSummary(success=2, partial=1)
    window._report_queue(None)
    ((title, text),) = shown
    assert title == tr("main.queue.with_errors")
    assert text.endswith(tr("main.queue.partial", count=1))


def test_recovered_history_is_announced(
    qapp: QApplication, tmp_path: Path, shown: list[tuple[str, str]]
) -> None:
    del qapp
    with DownloadManager(base_data_dir=tmp_path) as manager:
        path = manager.paths.db_path
        manager.apply_settings(manager.settings)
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


# --- Buttons while a real download runs -------------------------------------------------

PIECE = b"x" * 16_384
PIECES = 60


class _SlowHandler(BaseHTTPRequestHandler):
    """Sends about a megabyte in small pieces, so that there is time to press buttons."""

    def log_message(self, *_args: object) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Length", str(len(PIECE) * PIECES))
        self.end_headers()
        try:
            for _ in range(PIECES):
                self.wfile.write(PIECE)
                time.sleep(0.03)
        except OSError:
            return


@pytest.fixture
def slow_site() -> Iterator[str]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _SlowHandler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def live(
    qapp: QApplication, tmp_path: Path, shown: list[tuple[str, str]]
) -> Iterator[UniLoadV13Window]:
    del qapp, shown
    config = CoreConfig(allow_private_ips=True, min_disk_space_mb=1)
    with DownloadManager(base_data_dir=tmp_path / "data", config=config) as manager:
        manager.apply_settings(AppSettings(threads=1, files_dir=tmp_path / "files"))
        view = UniLoadV13Window(manager, owns_manager=False)
        view.show()
        yield view
        if view.is_downloading:
            view._active_worker.cancel()  # type: ignore[union-attr]
        _until(lambda: not view.is_downloading)
        view.close()


def _until(ready: Callable[[], bool], timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while not ready():
        assert time.monotonic() < deadline, "Timed out"
        QApplication.processEvents()
        time.sleep(0.01)


def _states(window: UniLoadV13Window) -> dict[str, bool]:
    return {
        "link": window.quick_url_input.isEnabled(),
        "add": window.btn_add.isEnabled(),
        "import": window.btn_import.isEnabled(),
        "clear": window.btn_clear.isEnabled(),
        "pause": window.btn_pause.isEnabled(),
        "cancel": window.btn_cancel.isEnabled(),
        "restart": window.btn_restart.isEnabled(),
        "menu pause": window.action_pause.isEnabled(),
        "menu cancel": window.action_cancel.isEnabled(),
    }


IDLE = {
    "link": True, "add": True, "import": True, "clear": True,
    "pause": False, "cancel": False, "restart": False,
    "menu pause": False, "menu cancel": False,
}
# Links can be added at any time
BUSY = {name: not state or name in {"link", "add", "import"} for name, state in IDLE.items()}


def _start(window: UniLoadV13Window, site: str, kind: str) -> None:
    if kind == "single":
        window.start_single_download(DownloadRequest(url=f"{site}/a.zip"))
    else:
        window.start_batch_download([f"{site}/a.zip", f"{site}/b.zip"])


@pytest.mark.parametrize("kind", ["single", "batch"])
def test_a_running_download_can_be_paused_and_cancelled(
    live: UniLoadV13Window, slow_site: str, kind: str
) -> None:
    assert _states(live) == IDLE
    _start(live, slow_site, kind)
    assert _states(live) == BUSY
    assert live.focusWidget() is live.btn_pause

    _until(lambda: live._active_downloaded > 0)
    live.btn_pause.click()
    assert live.btn_pause.text() == tr("main.resume")
    time.sleep(0.3)  # What was already on its way
    QApplication.processEvents()
    before = live._active_downloaded
    time.sleep(0.5)
    QApplication.processEvents()
    assert live._active_downloaded == before
    live.btn_pause.click()
    assert live.btn_pause.text() == tr("main.pause")
    _until(lambda: live._active_downloaded > before)

    live.btn_cancel.click()
    if kind == "batch":
        first = live._active_task_id
        _until(lambda: live._active_task_id != first)
        assert _states(live) == BUSY
        live.btn_cancel.click()
    _until(lambda: not live.is_downloading and live._active_worker is None)
    assert _states(live) == IDLE
    assert {task.status for task in live.manager.list_history()} == {TaskStatus.CANCELLED}


def test_a_download_can_be_started_over_and_ends_with_idle_buttons(
    live: UniLoadV13Window, slow_site: str
) -> None:
    _start(live, slow_site, "single")
    _until(lambda: live._active_downloaded > 0)
    first = live._active_worker
    live.btn_restart.click()
    _until(lambda: live._active_worker is not None and live._active_worker is not first)
    assert _states(live) == BUSY
    _until(lambda: live._active_worker is None)
    assert _states(live) == IDLE
    (task,) = live.manager.list_history()
    assert task.status == TaskStatus.COMPLETED
    assert task.target_path is not None
    assert task.target_path.stat().st_size == len(PIECE) * PIECES


def test_a_file_of_unknown_size_is_no_error(
    window: UniLoadV13Window, shown: list[tuple[str, str]]
) -> None:
    note = tr("core.turbo.size_unknown")
    task = DownloadTask(
        url="https://example.com/a.zip",
        engine=EngineKind.TURBO,
        status=TaskStatus.COMPLETED,
        filename="a.zip",
        error_message=note,
    )
    window.manager.db.upsert_task(task)
    window._on_single_finished(task)
    assert shown == []
    window._summary = BatchSummary(success=1, unverified=1)
    window._report_queue(None)
    assert [title for title, _text in shown] == [tr("main.queue.done")]
    assert shown[0][1].endswith(tr("main.queue.unverified", count=1))


def test_closed_windows_leave_the_memory(
    window: UniLoadV13Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(QDialog, "exec", lambda _self: 0)
    monkeypatch.setattr(QMessageBox, "exec", lambda _self: 0)
    before = set(map(id, window.findChildren(QDialog)))
    window.open_about()
    window.open_settings()
    window.open_components()
    window._launch_add_dialog(initial_url="", auto_inspect=False)
    messages.show_message(window, QMessageBox.Icon.Information, "title", "text")
    messages.confirm_destructive(window, "title", "text", confirm_label="a", keep_label="b")
    assert len(window.findChildren(QDialog)) >= 6
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
    assert set(map(id, window.findChildren(QDialog))) <= before

"""The queue: it is in the history at once, goes on by itself and outlives the program."""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QWidget

import uniload_ui.v13_app as app_module
from uniload_core import i18n
from uniload_core.config import CoreConfig
from uniload_core.database import TaskDatabase
from uniload_core.i18n import tr
from uniload_core.manager import DownloadManager
from uniload_core.models import DownloadTask, TaskStatus
from uniload_core.settings import AppSettings
from uniload_ui.theme import THEME_DARK, apply_app_theme
from uniload_ui.v13_app import UniLoadV13Window
from uniload_ui.workers import DownloadRequest

PIECE = b"x" * 16_384


class _Handler(BaseHTTPRequestHandler):
    """/slow... takes a second, /missing... does not exist, the rest comes at once."""

    def log_message(self, *_args: object) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/missing"):
            self.send_error(404)
            return
        is_slow = self.path.startswith("/slow")
        pieces = 40 if is_slow else 1
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Length", str(len(PIECE) * pieces))
        self.end_headers()
        try:
            for _ in range(pieces):
                self.wfile.write(PIECE)
                time.sleep(0.03 if is_slow else 0)
        except OSError:
            return


@pytest.fixture
def site() -> Iterator[str]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def shown(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    existing: object = QApplication.instance()
    app = existing if isinstance(existing, QApplication) else QApplication([])
    i18n.set_language("ru")
    apply_app_theme(app, THEME_DARK)
    texts: list[tuple[str, str]] = []
    for name in ("info", "warning", "critical"):
        monkeypatch.setattr(
            app_module.messages, name, lambda _parent, title, text: texts.append((title, text))
        )
    monkeypatch.setattr(app_module, "play_ui_sound", lambda _name: None)
    return texts


def _open_manager(tmp_path: Path) -> DownloadManager:
    config = CoreConfig(allow_private_ips=True, min_disk_space_mb=1)
    manager = DownloadManager(base_data_dir=tmp_path / "data", config=config)
    manager.apply_settings(AppSettings(threads=1, files_dir=tmp_path / "files"))
    return manager


@pytest.fixture
def window(tmp_path: Path, shown: list[tuple[str, str]]) -> Iterator[UniLoadV13Window]:
    del shown
    with _open_manager(tmp_path) as manager:
        view = UniLoadV13Window(manager, owns_manager=False)
        view.show()
        yield view
        view._queue.clear()
        if view._active_worker is not None:
            view._active_worker.cancel()
        _until(lambda: view._active_worker is None)
        view.close()


def _until(ready: Callable[[], bool], timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while not ready():
        assert time.monotonic() < deadline, "Timed out"
        QApplication.processEvents()
        time.sleep(0.01)


def _is_idle(window: UniLoadV13Window) -> bool:
    return window._active_worker is None


def _by_name(manager: DownloadManager) -> dict[str, TaskStatus]:
    return {task.url.rpartition("/")[2]: task.status for task in manager.list_history(limit=None)}


def _answer(monkeypatch: pytest.MonkeyPatch, name: str, *, value: bool) -> list[str]:
    asked: list[str] = []

    def answer(_parent: QWidget, _title: str, text: str, **_kw: object) -> bool:
        asked.append(text)
        return value

    monkeypatch.setattr(app_module.messages, name, answer)
    return asked


# --- In the history -----------------------------------------------------------------------


def test_a_database_of_an_older_version_gets_the_queue(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    with TaskDatabase(path) as db:
        db.upsert_task(DownloadTask(url="https://example.com/old", status=TaskStatus.COMPLETED))
    raw = sqlite3.connect(path)
    raw.execute("ALTER TABLE tasks DROP COLUMN queue_order")
    raw.execute("PRAGMA user_version = 2")
    raw.commit()
    raw.close()
    with TaskDatabase(path) as db:
        (old,) = db.list_tasks()
        assert old.queue_order is None and old.status is TaskStatus.COMPLETED
        db.enqueue([DownloadTask(url="https://example.com/new")])
    with TaskDatabase(path) as db:
        assert [task.url for task in db.list_waiting()] == ["https://example.com/new"]


def test_waiting_downloads_keep_their_order_after_a_crash(tmp_path: Path) -> None:
    links = [f"https://example.com/{n}.zip" for n in range(12)]
    manager = _open_manager(tmp_path)
    tasks = manager.enqueue(links)
    tasks[0].status = TaskStatus.DOWNLOADING
    manager.db.upsert_task(tasks[0])
    manager.close()  # Nothing has told the history that the first one has stopped

    with _open_manager(tmp_path) as manager:
        assert [task.url for task in manager.waiting_tasks()] == links[1:]
        assert manager.interrupted_task_ids == [tasks[0].task_id]
        first = manager.get_task(tasks[0].task_id)
        assert first is not None and first.status is TaskStatus.FAILED
        manager.return_to_queue(manager.interrupted_task_ids)
        assert [task.url for task in manager.waiting_tasks()] == links
        manager.enqueue(["https://example.com/last.zip"])
        assert manager.waiting_tasks()[-1].url.endswith("last.zip")


def test_clearing_the_history_leaves_the_queue_alone(tmp_path: Path) -> None:
    with _open_manager(tmp_path) as manager:
        manager.enqueue(["https://example.com/a.zip"])
        manager.db.upsert_task(DownloadTask(url="https://x.org/b", status=TaskStatus.FAILED))
        assert manager.clear_finished() == 1
        assert len(manager.waiting_tasks()) == 1


def test_the_whole_history_can_be_read(tmp_path: Path) -> None:
    with _open_manager(tmp_path) as manager:
        manager.enqueue([f"https://example.com/{n}" for n in range(5200)])
        assert len(manager.list_history(limit=None)) == 5200


# --- In the window ------------------------------------------------------------------------


def test_links_are_added_while_a_download_runs(
    window: UniLoadV13Window, site: str, shown: list[tuple[str, str]]
) -> None:
    window.start_single_download(DownloadRequest(url=f"{site}/slow1.zip"))
    window.quick_url_input.setFocus()
    window.start_single_download(DownloadRequest(url=f"{site}/a.zip"))
    window.start_batch_download([f"{site}/missing.zip", f"{site}/b.zip"])
    assert window.focusWidget() is window.quick_url_input
    states = _by_name(window.manager)
    assert len(states) == 4 and states["b.zip"] is TaskStatus.PENDING

    _until(lambda: _is_idle(window))
    states = _by_name(window.manager)
    assert states.pop("missing.zip") is TaskStatus.FAILED
    assert set(states.values()) == {TaskStatus.COMPLETED}
    assert window.focusWidget() is window.quick_url_input
    # One report at the end, nothing in between
    ((title, text),) = shown
    assert title == tr("main.queue.with_errors")
    assert text == tr("main.queue.report", total=4, success=3, skipped=0, failed=1)


def test_cancel_and_start_over_are_for_the_current_file_only(
    window: UniLoadV13Window, site: str
) -> None:
    window.start_batch_download([f"{site}/slow1.zip", f"{site}/slow2.zip", f"{site}/a.zip"])
    _until(lambda: window._active_downloaded > 0)
    first, worker = window._active_task_id, window._active_worker
    window.btn_restart.click()
    _until(lambda: window._active_worker is not None and window._active_worker is not worker)
    assert window._active_task_id == first
    _until(lambda: window._active_downloaded > 0)
    window.btn_cancel.click()
    _until(lambda: _is_idle(window))
    assert _by_name(window.manager) == {
        "slow1.zip": TaskStatus.CANCELLED,
        "slow2.zip": TaskStatus.COMPLETED,
        "a.zip": TaskStatus.COMPLETED,
    }


def test_an_answer_that_comes_late_does_not_cancel_the_next_file(
    window: UniLoadV13Window, site: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.start_batch_download([f"{site}/slow1.zip", f"{site}/slow2.zip"])
    first = window._active_task_id

    def answer_late(*, restart: bool) -> bool:
        del restart
        _until(lambda: window._active_task_id != first)
        return True

    monkeypatch.setattr(window, "_confirm_discard", answer_late)
    window.cancel_active_download()
    _until(lambda: _is_idle(window))
    assert set(_by_name(window.manager).values()) == {TaskStatus.COMPLETED}


def test_waiting_downloads_can_be_removed(
    window: UniLoadV13Window, site: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.start_batch_download([f"{site}/slow{n}.zip" for n in range(4)])
    _answer(monkeypatch, "confirm_destructive", value=True)
    window.delete_task_by_id(window._queue[0])
    assert len(window._queue) == 2 and len(_by_name(window.manager)) == 3

    asked = _answer(monkeypatch, "confirm_destructive", value=False)
    window.cancel_waiting_downloads()
    assert len(window._queue) == 2 and "2" in asked[0]
    _answer(monkeypatch, "confirm_destructive", value=True)
    window._sync_menu_actions()
    assert window.action_cancel_waiting.isEnabled()
    window.action_cancel_waiting.trigger()
    assert window.is_downloading
    window._sync_menu_actions()
    assert not window.action_cancel_waiting.isEnabled()
    _until(lambda: _is_idle(window))
    states = list(_by_name(window.manager).values())
    assert states.count(TaskStatus.CANCELLED) == 2 and states.count(TaskStatus.COMPLETED) == 1


def test_the_selection_of_the_user_stays(window: UniLoadV13Window, site: str) -> None:
    old = DownloadTask(url="https://example.com/old", status=TaskStatus.COMPLETED)
    window.manager.db.upsert_task(old)
    window.refresh_history()
    window.start_batch_download([f"{site}/slow1.zip", f"{site}/slow2.zip"])
    first = window._active_task_id
    assert window.downloads_table.selected_task_id == first
    window.downloads_table.select_task(old.task_id)
    _until(lambda: window._active_task_id != first)
    assert window.downloads_table.selected_task_id == old.task_id


@pytest.mark.parametrize("is_yes", [True, False])
def test_the_next_start_asks_whether_to_go_on(
    tmp_path: Path,
    site: str,
    shown: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    is_yes: bool,
) -> None:
    del shown
    _answer(monkeypatch, "confirm_destructive", value=True)
    with _open_manager(tmp_path) as manager:
        view = UniLoadV13Window(manager, owns_manager=False)
        view.start_batch_download([f"{site}/slow1.zip", f"{site}/a.zip"])
        _until(lambda: view._active_downloaded > 0)
        view.close()
        _until(lambda: _is_idle(view))
        assert set(_by_name(manager).values()) == {TaskStatus.PENDING}

    asked = _answer(monkeypatch, "ask_yes_no", value=is_yes)
    with _open_manager(tmp_path) as manager:
        view = UniLoadV13Window(manager, owns_manager=False)
        view.offer_to_continue()
        assert asked == [tr("main.continue.text", count=2)]
        if not is_yes:
            assert _is_idle(view) and set(_by_name(manager).values()) == {TaskStatus.PENDING}
            assert view.btn_pause.text() == tr("main.resume")
            # A new link does not start the old ones
            view.start_single_download(DownloadRequest(url=f"{site}/new.zip"))
            _until(lambda: _is_idle(view))
            assert _by_name(manager)["a.zip"] is TaskStatus.PENDING
            view.btn_pause.click()
        _until(lambda: _is_idle(view))
        assert set(_by_name(manager).values()) == {TaskStatus.COMPLETED}
        view.close()


def test_nothing_is_asked_without_a_queue(
    window: UniLoadV13Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = _answer(monkeypatch, "ask_yes_no", value=True)
    window.offer_to_continue()
    assert asked == []


def test_a_cancelled_download_does_not_come_back_after_closing(
    window: UniLoadV13Window, site: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.start_single_download(DownloadRequest(url=f"{site}/slow1.zip"))
    _until(lambda: window._active_downloaded > 0)
    _answer(monkeypatch, "confirm_destructive", value=True)
    window.btn_cancel.click()
    window.close()
    _until(lambda: _is_idle(window))
    assert _by_name(window.manager) == {"slow1.zip": TaskStatus.CANCELLED}

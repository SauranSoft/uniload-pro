"""15.2.1 in the window: commands that go on with an unfinished download."""

from __future__ import annotations

import dataclasses
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QMenu

import uniload_ui.downloads_table as table_module
import uniload_ui.v13_app as app_module
from tests.file_site import (
    OLD,
    SIZE,
    Folder,
    Site,
    content_of,
    download,
    files_of,
    history_is_held,
    interrupted_download,
    not_moved,
    open_manager,
    running_site,
    saved_bytes,
)
from uniload_core import database, i18n, storage
from uniload_core.i18n import tr
from uniload_core.manager import DownloadManager
from uniload_core.models import DownloadTask, ProgressSnapshot, TaskStatus
from uniload_ui.new_link_dialog import NewLinkDialog
from uniload_ui.theme import THEME_DARK, apply_app_theme
from uniload_ui.v13_app import UniLoadV13Window
from uniload_ui.workers import format_bytes


@pytest.fixture
def qapp() -> QApplication:
    existing: object = QApplication.instance()
    app = existing if isinstance(existing, QApplication) else QApplication([])
    i18n.set_language("ru")
    apply_app_theme(app, THEME_DARK)
    app.clipboard().clear()
    return app


@pytest.fixture
def site() -> Iterator[Site]:
    with running_site() as value:
        yield value


@pytest.fixture
def folder(monkeypatch: pytest.MonkeyPatch) -> Folder:
    return Folder(monkeypatch)


@pytest.fixture
def spoken(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What the window says to a screen reader, and what its message boxes tell."""
    texts: list[str] = []
    monkeypatch.setattr(app_module, "announce", lambda _widget, text: texts.append(text))
    monkeypatch.setattr(app_module, "play_ui_sound", lambda _name: None)
    for name in ("info", "warning", "critical"):
        monkeypatch.setattr(
            app_module.messages, name, lambda _parent, _title, text: texts.append(text)
        )
    return texts


@pytest.fixture
def questions(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Texts of the questions; the first one is answered with No, all others with Yes."""
    texts: list[str] = []

    def ask(_parent: object, _title: str, text: str, **_options: object) -> bool:
        texts.append(text)
        return len(texts) > 1

    monkeypatch.setattr(app_module.messages, "confirm_destructive", ask)
    return texts


@pytest.fixture
def window(qapp: QApplication, tmp_path: Path, spoken: list[str]) -> Iterator[UniLoadV13Window]:
    del qapp, spoken
    with open_manager(tmp_path) as manager:
        view = UniLoadV13Window(manager, owns_manager=False)
        view.show()
        yield view
        if view.is_downloading:
            view._active_worker.cancel()  # type: ignore[union-attr]
        wait(lambda: not view.is_downloading)
        view.close()


def wait(ready: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 15
    while not ready():
        assert time.monotonic() < deadline, "Timed out"
        QApplication.processEvents()
        time.sleep(0.01)


def choose(window: UniLoadV13Window, action: QAction) -> None:
    """Choose a command of the Download menu as the user does."""
    window._sync_menu_actions()  # The menu does that when it opens
    action.trigger()


def finish(window: UniLoadV13Window) -> DownloadTask:
    """Wait until the running download ends and return the selected row."""
    wait(lambda: window._active_worker is None)
    task = window._selected_task()
    assert task is not None
    return task


def table_menu(window: UniLoadV13Window, monkeypatch: pytest.MonkeyPatch) -> dict[str, bool]:
    """Open the context menu of the selected row and return its commands."""
    commands: dict[str, bool] = {}

    class Menu(QMenu):
        def exec(self, _pos: QPoint) -> None:  # type: ignore[override]
            commands.update({action.text(): action.isEnabled() for action in self.actions()})

    monkeypatch.setattr(table_module, "QMenu", Menu)
    window.downloads_table._on_context_menu(QPoint(5, 5))
    commands.pop("", None)
    return commands


def download_menu(window: UniLoadV13Window) -> dict[str, bool]:
    window._sync_menu_actions()
    actions = (window.action_retry, window.action_save_elsewhere, window.action_new_link)
    return {action.text(): action.isEnabled() for action in actions}


AGAIN, MOVE = "Скачать заново", "Повторить перенос"
ELSEWHERE, NEW_LINK = "Сохранить в другую папку…", "Указать новую ссылку…"


@pytest.mark.parametrize("left", ["nothing", "part", "finished"])
def test_commands_fit_what_is_downloaded(
    window: UniLoadV13Window,
    site: Site,
    folder: Folder,
    monkeypatch: pytest.MonkeyPatch,
    left: str,
) -> None:
    if left == "nothing":
        download(window.manager, site.url)
        menu, commands = {AGAIN: True}, {AGAIN: True, ELSEWHERE: False, NEW_LINK: False}
    elif left == "part":
        interrupted_download(window.manager, site)
        menu = {AGAIN: True, NEW_LINK: True}
        commands = {AGAIN: True, ELSEWHERE: False, NEW_LINK: True}
    else:
        not_moved(window.manager, site, folder)
        menu = {MOVE: True, ELSEWHERE: True}
        commands = {MOVE: True, ELSEWHERE: True, NEW_LINK: False}
    window.refresh_history()
    assert download_menu(window) == commands

    ours = {AGAIN, MOVE, ELSEWHERE, NEW_LINK}
    shown = table_menu(window, monkeypatch)
    assert {name: state for name, state in shown.items() if name in ours} == menu

    window.downloads_table.busy = True
    shown = table_menu(window, monkeypatch)
    # Only this one can wait in the queue: it needs neither a folder nor a link
    assert {name for name in ours & shown.keys() if shown[name]} <= {AGAIN, MOVE}
    assert shown[MOVE if left == "finished" else AGAIN]


def test_the_text_of_the_error_names_the_commands(
    window: UniLoadV13Window, site: Site, folder: Folder
) -> None:
    for language in ("ru", "kk", "en"):
        i18n.set_language(language)
        for key in ("storage.error.move_failed", "core.db.move_interrupted"):
            text = tr(key, folder="", error="")
            assert tr("table.menu.move_again") in text
            assert tr("table.menu.save_elsewhere").rstrip("…") in text
        text = tr("core.part_kept")
        assert tr("table.menu.retry") in text
        assert tr("table.menu.new_link").rstrip("…") in text
    i18n.set_language("ru")
    not_moved(window.manager, site, folder)
    window.refresh_history()
    assert MOVE in window.details_panel.val_url_or_error.text()


def test_a_finished_file_is_moved_without_a_new_download(
    window: UniLoadV13Window, site: Site, folder: Folder, spoken: list[str]
) -> None:
    task = not_moved(window.manager, site, folder)
    window.refresh_history()
    choose(window, window.action_retry)
    assert spoken[-1] == tr("main.moving")
    done = finish(window)
    assert done.task_id == task.task_id
    assert content_of(done) == OLD
    assert spoken[-1] == tr("main.done", name="data.bin")
    assert site.paths == []


def test_a_finished_file_is_saved_to_another_folder(
    window: UniLoadV13Window,
    tmp_path: Path,
    site: Site,
    folder: Folder,
    spoken: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    not_moved(window.manager, site, folder)
    window.refresh_history()
    chosen = [""]
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_args: chosen[0])
    choose(window, window.action_save_elsewhere)  # The user has closed the window for folders
    assert not window.is_downloading

    chosen[0] = str(window.manager.paths.staging_dir)
    choose(window, window.action_save_elsewhere)
    assert not window.is_downloading
    assert spoken[-1] == tr("settings.folder.error.app_data", path=chosen[0])

    other = tmp_path / "other"
    other.mkdir()
    chosen[0] = str(other)
    choose(window, window.action_save_elsewhere)
    done = finish(window)
    assert content_of(done) == OLD
    assert done.target_path == other / "data.bin"


def test_cancelling_a_move_asks_nothing_and_keeps_the_file(
    window: UniLoadV13Window,
    site: Site,
    folder: Folder,
    questions: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    not_moved(window.manager, site, folder)
    window.refresh_history()
    monkeypatch.setattr(app_module, "CONFIRM_DISCARD_BYTES", 1)
    monkeypatch.setattr(storage, "_BUSY_POLL_SEC", 0.05)
    error = PermissionError(13, "The process cannot access the file")
    error.winerror = 32  # type: ignore[attr-defined]
    folder.answers = [error] * 1000
    choose(window, window.action_retry)
    wait(lambda: folder.tries > 3)
    window.btn_cancel.click()
    assert finish(window).status == TaskStatus.CANCELLED
    assert questions == []
    folder.answers = []
    choose(window, window.action_retry)
    assert content_of(finish(window)) == OLD


def test_the_window_tells_that_a_file_is_open_elsewhere(
    window: UniLoadV13Window, site: Site, folder: Folder, spoken: list[str]
) -> None:
    not_moved(window.manager, site, folder)
    window.refresh_history()
    error = PermissionError(13, "The process cannot access the file")
    error.winerror = 32  # type: ignore[attr-defined]
    folder.answers = [error] * 3
    choose(window, window.action_retry)
    finish(window)
    notice = tr("core.turbo.file_busy", name="data.bin")
    assert spoken == [tr("main.moving"), notice, tr("main.done", name="data.bin")]


# --- The list during a download ---------------------------------------------------------


def first_row(window: UniLoadV13Window) -> list[str]:
    table = window.downloads_table
    cells = [table.item(0, column) for column in range(table.columnCount())]
    return [cell.text() for cell in cells if cell is not None]


def hold_answers(site: Site) -> threading.Event:
    """Make the server wait with its answers until the event is set."""
    may_answer = threading.Event()
    site.on_request = lambda _number: None if may_answer.wait(10) else (500, {}, b"")
    return may_answer


def test_the_row_names_the_file_while_it_is_downloaded(
    window: UniLoadV13Window, site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows: list[list[str]] = []
    show = window.downloads_table.apply_live_snapshot

    def look(snapshot: ProgressSnapshot, task: DownloadTask | None) -> None:
        show(snapshot, task)
        if snapshot.status == TaskStatus.DOWNLOADING:
            rows.append(first_row(window))

    monkeypatch.setattr(window.downloads_table, "apply_live_snapshot", look)
    may_answer = hold_answers(site)
    window.start_single_download(app_module.DownloadRequest(url=site.url))
    wait(lambda: window._active_task_id is not None)
    may_answer.set()
    finish(window)
    assert {(name, source) for name, *_, source in rows} == {("data.bin", "127.0.0.1")}


def test_a_pause_during_the_check_of_the_link_is_shown(
    window: UniLoadV13Window, site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    may_answer = hold_answers(site)
    window.start_single_download(app_module.DownloadRequest(url=site.url))
    wait(lambda: window._active_task_id is not None)
    window.toggle_pause_active()
    may_answer.set()
    # The engine still tells that it begins, and the row gets its name with that
    wait(lambda: first_row(window)[0] == "data.bin")
    assert first_row(window)[1] == "Пауза"
    assert "Продолжить" in table_menu(window, monkeypatch)
    window.refresh_history()
    assert first_row(window)[:2] == ["data.bin", "Пауза"]
    window.toggle_pause_active()
    assert first_row(window)[1] == "Загрузка"
    assert content_of(finish(window)) == OLD


# --- A new link -------------------------------------------------------------------------


def answer_dialog(monkeypatch: pytest.MonkeyPatch, link: str | None) -> list[NewLinkDialog]:
    """Enter a link into the window that asks for it and press the main button."""
    opened: list[NewLinkDialog] = []

    def execute(dialog: NewLinkDialog) -> int:
        opened.append(dialog)
        if link is None:
            dialog.reject()
        else:
            dialog.link_input.setText(link)
            dialog.btn_continue.click()
        return dialog.result()

    monkeypatch.setattr(NewLinkDialog, "exec", execute)
    return opened


def test_a_download_goes_on_from_a_new_link(
    window: UniLoadV13Window, site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = interrupted_download(window.manager, site)
    kept = saved_bytes(window.manager)
    window.refresh_history()
    answer_dialog(monkeypatch, None)
    choose(window, window.action_new_link)
    assert not window.is_downloading

    answer_dialog(monkeypatch, f"  {site.url}?key=2 ")
    choose(window, window.action_new_link)
    done = finish(window)
    assert content_of(done) == OLD
    assert (done.task_id, done.url) == (task.task_id, f"{site.url}?key=2")
    assert site.sent < SIZE - kept + 200_000


def test_a_wrong_new_link_leaves_everything_as_it_was(
    window: UniLoadV13Window, site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    interrupted_download(window.manager, site)
    kept = saved_bytes(window.manager)
    window.refresh_history()
    answer_dialog(monkeypatch, "not a link")
    choose(window, window.action_new_link)
    row = finish(window)
    assert (row.status, row.url) == (TaskStatus.FAILED, site.url)
    assert saved_bytes(window.manager) == kept
    assert download_menu(window) == {AGAIN: True, ELSEWHERE: False, NEW_LINK: True}


@pytest.mark.parametrize(
    ("copied", "offered"),
    [
        ("https://example.com/new.zip?a=1", True),
        ("  HTTPS://example.com/new.zip\n", True),
        ("https://example.com/old.zip", False),
        ("some text", False),
        ("", False),
    ],
)
def test_the_window_for_a_new_link(qapp: QApplication, copied: str, offered: bool) -> None:
    """A link to another file is offered, the link that no longer works is not."""
    qapp.clipboard().setText(copied)
    task = DownloadTask(
        url="https://example.com/old.zip", filename="<b>old</b>.zip", total_bytes=10_000_000
    )
    dialog = NewLinkDialog(task, 2_000_000)
    dialog.show()
    try:
        assert dialog.link == (copied.strip() if offered else "")
        assert dialog.btn_continue.isEnabled() is offered
        wait(lambda: dialog.focusWidget() is dialog.link_input)
        label = next(w for w in dialog.findChildren(QLabel) if w.buddy() is dialog.link_input)
        assert label.text() == tr("new_link.label")
        # The name of the file is shown as it is and is not taken for formatting
        text = dialog.link_input.accessibleDescription()
        assert "<b>old</b>.zip" in text
        assert format_bytes(2_000_000) in text
        assert format_bytes(10_000_000) in text
        shown = [label.text() for label in dialog.findChildren(QLabel)]
        assert all(line in shown for line in text.splitlines())
        dialog.link_input.setText(" ")
        assert not dialog.btn_continue.isEnabled()
    finally:
        dialog.close()


@pytest.mark.parametrize("name", ["a" * 176 + ".zip", "Очень длинное имя " * 10 + ".mkv"])
def test_a_long_name_does_not_push_anything_out_of_the_window(
    qapp: QApplication, name: str
) -> None:
    dialog = NewLinkDialog(DownloadTask(url="https://example.com/a", filename=name), 1)
    dialog.show()
    qapp.processEvents()
    try:
        assert dialog.minimumSizeHint().width() <= dialog.width()
        for label in dialog.findChildren(QLabel):
            assert dialog.rect().contains(label.geometry()), label.text()
            assert label.height() >= label.heightForWidth(label.width())
    finally:
        dialog.close()


# --- Removing rows ----------------------------------------------------------------------


@pytest.mark.parametrize("way", ["delete", "clear"])
def test_the_question_tells_how_much_is_deleted_with_a_row(
    window: UniLoadV13Window,
    site: Site,
    questions: list[str],
    way: str,
) -> None:
    interrupted_download(window.manager, site)
    window.refresh_history()
    size = format_bytes(saved_bytes(window.manager))
    button = window.action_delete if way == "delete" else window.action_clear
    choose(window, button)
    if way == "delete":
        assert questions == [tr("main.delete_text_saved", name="data.bin", size=size)]
    else:
        assert questions == [tr("main.clear_text_saved", size=size)]
    assert len(window.manager.list_history()) == 1
    assert saved_bytes(window.manager) > 0

    choose(window, button)
    assert window.manager.list_history() == []
    assert window.downloads_table.rowCount() == 0
    wait(lambda: not any(window.manager.paths.staging_dir.iterdir()))


def test_the_question_about_a_finished_row_is_the_usual_one(
    window: UniLoadV13Window, site: Site, questions: list[str]
) -> None:
    download(window.manager, site.url)
    window.refresh_history()
    choose(window, window.action_delete)
    choose(window, window.action_clear)
    assert questions == [tr("main.delete_text", name="data.bin"), tr("main.clear_text")]
    assert [path.read_bytes() for path in files_of(window.manager)] == [OLD]


# --- The history cannot be changed ------------------------------------------------------


@pytest.fixture
def impatient(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(database, "_BUSY_TIMEOUT_MS", 20)


@pytest.mark.parametrize("command", ["delete", "clear", "settings"])
def test_a_held_history_is_explained_and_nothing_is_lost(
    impatient: None,
    window: UniLoadV13Window,
    site: Site,
    spoken: list[str],
    monkeypatch: pytest.MonkeyPatch,
    command: str,
) -> None:
    task = download(window.manager, site.url)
    window.refresh_history(select_task_id=task.task_id)
    before = window.manager.settings
    changed = dataclasses.replace(before, threads=before.threads + 1)
    accepted = app_module.SettingsDialog.DialogCode.Accepted
    monkeypatch.setattr(app_module.SettingsDialog, "exec", lambda _self: accepted)
    monkeypatch.setattr(app_module.SettingsDialog, "result_settings", changed, raising=False)
    monkeypatch.setattr(app_module.messages, "confirm_destructive", lambda *_a, **_k: True)
    commands: dict[str, tuple[Callable[[], None], str]] = {
        "delete": (lambda: window.delete_task_by_id(task.task_id), tr("main.deleted")),
        "clear": (window.clear_finished_history, tr("main.cleared", count=1)),
        "settings": (window.open_settings, tr("settings.saved_status")),
    }
    run, done = commands[command]
    with history_is_held(window.manager):
        run()
        assert spoken == [tr("core.db.locked")]
        assert window._selected_task() is not None
        assert window.manager.settings == before
    run()
    assert spoken == [tr("core.db.locked"), done]
    if command == "settings":
        assert window.manager.settings == changed
    else:
        assert window._selected_task() is None


def test_pause_works_while_the_history_is_held(
    impatient: None, window: UniLoadV13Window, site: Site
) -> None:
    site.on_request = lambda _number: time.sleep(0.1)
    window.start_single_download(app_module.DownloadRequest(url=site.url))
    wait(lambda: window._active_task_id is not None)
    with history_is_held(window.manager):
        window.toggle_pause_active()
        window.refresh_history(select_task_id=window._active_task_id)
        task = window._selected_task()
        assert task is not None and task.status == TaskStatus.PAUSED
        window.toggle_pause_active()
        assert content_of(finish(window)) == OLD


def test_a_history_that_came_back_is_announced(
    qapp: QApplication, tmp_path: Path, spoken: list[str]
) -> None:
    del qapp
    with DownloadManager(base_data_dir=tmp_path) as manager:
        manager.apply_settings(manager.settings)
    manager.paths.db_path.write_bytes(b"")
    with DownloadManager(base_data_dir=tmp_path) as manager:
        view = UniLoadV13Window(manager, owns_manager=False)
        view.report_history_recovery()
        view.close()
    assert spoken == [tr("main.recovery.lost")]


def test_the_first_launch_does_not_depend_on_the_history(
    impatient: None, qapp: QApplication, tmp_path: Path
) -> None:
    del qapp
    with DownloadManager(base_data_dir=tmp_path) as manager:
        with history_is_held(manager):
            assert app_module.resolve_interface_language(manager) in {"ru", "kk", "en"}
            assert manager.settings.language is None
        app_module.resolve_interface_language(manager)
        assert manager.settings.language is not None
    i18n.set_language("ru")


@pytest.mark.parametrize("code", [sqlite3.SQLITE_FULL, sqlite3.SQLITE_IOERR_SHMSIZE, None])
def test_the_program_tells_why_it_does_not_start(
    qapp: QApplication, spoken: list[str], monkeypatch: pytest.MonkeyPatch, code: int | None
) -> None:
    error: Exception = PermissionError("Access is denied")
    if code is not None:
        error = sqlite3.OperationalError("disk I/O error")
        error.sqlite_errorcode = code  # type: ignore[attr-defined]

    def refuse() -> DownloadManager:
        raise error

    monkeypatch.setattr(app_module, "DownloadManager", refuse)
    assert app_module._open_manager(qapp) is None
    reason = tr("core.db.disk_full") if code is not None else "Access is denied"
    assert spoken == [tr("main.start_failed", reason=reason)]

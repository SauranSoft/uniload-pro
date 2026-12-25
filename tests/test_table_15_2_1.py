"""15.2.1: a long list is shown at once, and reading it is not interrupted."""

from __future__ import annotations

import random
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import QModelIndex
from PySide6.QtWidgets import QApplication, QTableWidgetItem

import uniload_ui.v13_app as app_module
from tests.file_site import Site, open_manager, running_site
from uniload_core import i18n
from uniload_core.models import DownloadTask, MediaCategory, ProgressSnapshot, TaskStatus
from uniload_ui.downloads_table import (
    COL_NAME,
    COL_PROGRESS,
    COL_SIZE,
    COL_SOURCE,
    COL_SPEED,
    COL_STATUS,
    DownloadsTable,
)
from uniload_ui.explorer_tree import TreeFilterKey
from uniload_ui.theme import THEME_DARK, THEME_LIGHT, apply_app_theme, status_accent_color
from uniload_ui.v13_app import UniLoadV13Window
from uniload_ui.workers import DownloadRequest

CONTENT_COLUMNS = (COL_STATUS, COL_SIZE, COL_SPEED, COL_SOURCE)


@pytest.fixture
def qapp() -> QApplication:
    existing: object = QApplication.instance()
    app = existing if isinstance(existing, QApplication) else QApplication([])
    i18n.set_language("ru")
    apply_app_theme(app, THEME_DARK)
    return app


@pytest.fixture
def table(qapp: QApplication) -> Iterator[DownloadsTable]:
    del qapp
    view = DownloadsTable()
    view.resize(800, 300)
    view.show()
    yield view
    view.close()


def rows(count: int, first: int = 0) -> list[DownloadTask]:
    """A history, newest first."""
    history = [
        DownloadTask(
            url=f"https://example.com/{number}.zip",
            task_id=f"t{number}",
            filename=f"file{number}.zip",
            status=TaskStatus.FAILED if number % 5 == 0 else TaskStatus.COMPLETED,
            total_bytes=1000 + number,
            downloaded_bytes=1000 + number,
            site_key="example.com",
        )
        for number in range(first, first + count)
    ]
    return history[::-1]


def names(table: DownloadsTable) -> list[str]:
    return [text(table, row, COL_NAME) for row in range(table.rowCount())]


def text(table: DownloadsTable, row: int, column: int) -> str:
    item = table.item(row, column)
    assert isinstance(item, QTableWidgetItem)
    return item.text()


def top_row(table: DownloadsTable) -> str:
    return text(table, table.rowAt(1), COL_NAME)


# --- The table itself -------------------------------------------------------------------


def test_a_long_history_is_shown_at_once(table: DownloadsTable) -> None:
    table.set_tasks(rows(500))
    QApplication.processEvents()
    started = time.monotonic()
    table.set_tasks(rows(500))  # The same rows once more, as at the end of a download
    table.set_tasks(rows(501))
    table.set_filter(TreeFilterKey.ERRORS)
    table.set_filter(TreeFilterKey.ALL)
    QApplication.processEvents()
    assert time.monotonic() - started < 3  # 15.2.0 needed 20 seconds
    assert names(table) == [f"file{number}.zip" for number in range(500, -1, -1)]


def test_only_what_has_changed_is_written(table: DownloadsTable) -> None:
    before = rows(50)
    table.set_tasks(before)
    written: set[tuple[int, int]] = set()

    def note(first: QModelIndex, _last: QModelIndex) -> None:
        written.add((first.row(), first.column()))

    table.model().dataChanged.connect(note)
    table.set_tasks(rows(50))
    assert written == set()
    after = rows(50)
    after[7] = replace(after[7], status=TaskStatus.CANCELLED)
    table.set_tasks(after)
    assert written == {(7, COL_STATUS), (7, COL_PROGRESS)}


def test_rows_always_match_the_list(table: DownloadsTable) -> None:
    """Rows are inserted and removed, not made anew; any change must give the right list."""
    chance = random.Random(15)
    history = rows(40)
    for step in range(60):
        chosen = [task for task in history if chance.random() < 0.7]
        if step % 4 == 0:
            chance.shuffle(chosen)
        if step % 7 == 0:
            chosen = []
        chosen = [replace(task, site_key=f"site{chance.randrange(3)}") for task in chosen]
        table.set_tasks(chosen)
        assert names(table) == [task.filename for task in chosen]
        shown = [text(table, row, COL_SOURCE) for row in range(table.rowCount())]
        assert shown == [task.site_key for task in chosen]
        if chosen:
            task = chance.choice(chosen)
            snapshot = ProgressSnapshot(
                task_id=task.task_id,
                status=TaskStatus.DOWNLOADING,
                message="",
                percent=33,
                downloaded_bytes=330,
                total_bytes=1000,
            )
            table.apply_live_snapshot(snapshot, table.get_task(task.task_id))
            assert text(table, chosen.index(task), COL_PROGRESS) == "33%"


def test_columns_are_as_wide_as_their_contents(table: DownloadsTable) -> None:
    def check() -> None:
        QApplication.processEvents()
        header = table.horizontalHeader()
        for column in CONTENT_COLUMNS:
            needed = max(header.sectionSizeHint(column), table.sizeHintForColumn(column))
            assert table.columnWidth(column) == needed

    table.set_tasks(rows(20))
    check()
    long_source = replace(rows(20)[3], site_key="a-very-long-name-of-a-site.example.com")
    table.set_tasks([long_source, *rows(3, first=30)])
    check()
    table.set_tasks(rows(3))
    check()
    running = replace(rows(1, first=50)[0], status=TaskStatus.DOWNLOADING)
    snapshot = ProgressSnapshot(
        task_id=running.task_id,
        status=TaskStatus.DOWNLOADING,
        message="",
        percent=5,
        speed_bps=123_456_789.0,
        eta_seconds=359_999,
        active_threads=32,
    )
    table.apply_live_snapshot(snapshot, running)
    check()
    paused = replace(snapshot, status=TaskStatus.PAUSED)
    longer = replace(snapshot, speed_bps=1_023_456_789.0, active_threads=128)
    for state in (paused, longer):
        table.apply_live_snapshot(state, table.get_task(running.task_id))
    check()


def test_a_download_joins_its_folder_when_its_kind_is_known(table: DownloadsTable) -> None:
    table.set_tasks(rows(3))
    table.set_filter(TreeFilterKey.VIDEO)
    unknown = replace(rows(1, first=50)[0], status=TaskStatus.INSPECTING)
    snapshot = ProgressSnapshot(
        task_id=unknown.task_id, status=TaskStatus.INSPECTING, message="", percent=0
    )
    table.apply_live_snapshot(snapshot, unknown)
    assert table.rowCount() == 0
    known = replace(unknown, category=MediaCategory.VIDEO, filename="film.mp4")
    table.apply_live_snapshot(replace(snapshot, status=TaskStatus.DOWNLOADING), known)
    assert table.rowCount() == 1
    assert table.get_task(unknown.task_id) is known


def test_the_history_does_not_bring_back_an_old_state(table: DownloadsTable) -> None:
    saved = replace(rows(1)[0], status=TaskStatus.INSPECTING)
    snapshot = ProgressSnapshot(
        task_id=saved.task_id,
        status=TaskStatus.PAUSED,
        message="",
        percent=40,
        downloaded_bytes=400,
        total_bytes=1000,
    )
    table.set_tasks([replace(saved)])
    table.apply_live_snapshot(snapshot, table.get_task(saved.task_id))
    table.set_tasks([replace(saved)])
    task = table.get_task(saved.task_id)
    assert task is not None
    assert (task.status, task.downloaded_bytes, task.total_bytes) == (
        TaskStatus.PAUSED,
        400,
        1000,
    )
    # A finished download has nothing to tell about the next one in the same row
    table.set_tasks([replace(saved, status=TaskStatus.CANCELLED)])
    table.set_tasks([replace(saved)])
    task = table.get_task(saved.task_id)
    assert task is not None and task.status == TaskStatus.INSPECTING


def test_columns_fit_when_the_table_is_filled_before_it_is_shown(qapp: QApplication) -> None:
    del qapp
    view = DownloadsTable()
    view.set_tasks(rows(20))
    view.resize(900, 300)
    view.show()
    QApplication.processEvents()
    for column in CONTENT_COLUMNS:
        assert view.columnWidth(column) >= view.sizeHintForColumn(column)
        assert view.columnWidth(column) >= view.horizontalHeader().sectionSizeHint(column)
    view.close()


def test_new_rows_do_not_move_the_reader(table: DownloadsTable) -> None:
    table.set_tasks(rows(100))
    table.setCurrentCell(40, COL_SIZE)
    QApplication.processEvents()
    reading, top = table.selected_task_id, top_row(table)
    table.set_tasks(rows(103))
    QApplication.processEvents()
    assert table.selected_task_id == reading
    assert (table.currentRow(), table.currentColumn()) == (43, COL_SIZE)
    assert top_row(table) == top
    assert [index.row() for index in table.selectionModel().selectedRows()] == [43]


def test_new_rows_are_seen_at_the_top_of_the_list(table: DownloadsTable) -> None:
    table.set_tasks(rows(100))
    table.set_tasks(rows(101))
    QApplication.processEvents()
    assert top_row(table) == "file100.zip"


@pytest.mark.parametrize(("removed", "selected"), [(0, 0), (3, 3), (9, 8)])
def test_the_neighbour_of_a_deleted_row_is_selected(
    table: DownloadsTable, removed: int, selected: int
) -> None:
    history = rows(10)
    table.set_tasks(history)
    table.setCurrentCell(removed, COL_STATUS)
    chosen: list[str] = []
    table.task_selected.connect(chosen.append)
    del history[removed]
    table.set_tasks(history)
    assert table.currentRow() == selected
    assert table.selected_task_id == history[selected].task_id
    assert chosen[-1] == history[selected].task_id
    assert table.currentColumn() == COL_STATUS


def test_another_filter_keeps_the_row_or_starts_from_the_top(table: DownloadsTable) -> None:
    table.set_tasks(rows(20))
    table.setCurrentCell(4, COL_NAME)
    assert text(table, 4, COL_NAME) == "file15.zip"  # Every fifth one has failed
    table.set_filter(TreeFilterKey.ERRORS)
    assert names(table) == ["file15.zip", "file10.zip", "file5.zip", "file0.zip"]
    assert table.currentRow() == 0
    table.setCurrentCell(2, COL_NAME)
    table.set_filter(TreeFilterKey.COMPLETED)
    assert table.currentRow() == 0
    assert table.selected_task_id == "t19"


def test_a_failed_row_shows_how_much_is_downloaded(table: DownloadsTable) -> None:
    task = replace(rows(1)[0], total_bytes=1000, downloaded_bytes=660)
    table.set_tasks([replace(task, status=TaskStatus.DOWNLOADING)])
    snapshot = ProgressSnapshot(
        task_id=task.task_id, status=TaskStatus.FAILED, message="", percent=0
    )
    table.apply_live_snapshot(snapshot, table.get_task(task.task_id))
    table.set_tasks([task])
    assert text(table, 0, COL_PROGRESS) == "66%"


def test_another_theme_recolours_the_rows(qapp: QApplication, table: DownloadsTable) -> None:
    table.set_tasks(rows(3))
    colours = []
    for mode in (THEME_LIGHT, THEME_DARK):
        apply_app_theme(qapp, mode)
        item = table.item(0, COL_STATUS)
        assert item is not None
        colours.append(item.foreground().color().name())
        assert colours[-1] == status_accent_color(TaskStatus.COMPLETED).lower()
    assert colours[0] != colours[1]


# --- The window while downloads run -----------------------------------------------------


@pytest.fixture
def site() -> Iterator[Site]:
    with running_site() as value:
        # Long enough to go somewhere else in the window
        value.on_request = lambda _number: time.sleep(0.25)
        yield value


@pytest.fixture
def window(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[UniLoadV13Window]:
    del qapp
    monkeypatch.setattr(app_module, "play_ui_sound", lambda _name: None)
    for name in ("info", "warning", "critical"):
        monkeypatch.setattr(app_module.messages, name, lambda *_args: None)
    monkeypatch.setattr(app_module.messages, "confirm_destructive", lambda *_a, **_k: True)
    with open_manager(tmp_path) as manager:
        for task in rows(8):
            manager.db.upsert_task(task)
        view = UniLoadV13Window(manager, owns_manager=False)
        view.show()
        view.activateWindow()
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


def finish(window: UniLoadV13Window) -> None:
    wait(lambda: window._active_worker is None)
    QApplication.processEvents()


def start(window: UniLoadV13Window, *links: str) -> None:
    """Start a download, or a list of them, and wait until its first row is there."""
    known = window.downloads_table.rowCount()
    if len(links) == 1:
        window.start_single_download(DownloadRequest(url=links[0]))
    else:
        window.start_batch_download(list(links))
    wait(lambda: window.downloads_table.rowCount() > known)


def read_row(window: UniLoadV13Window, name: str) -> tuple[str | None, int]:
    """Go to a row of the table, as with the arrow keys, and return the place."""
    table = window.downloads_table
    table.setFocus()
    table.setCurrentCell(names(table).index(name), COL_SIZE)
    return table.selected_task_id, table.currentColumn()


@pytest.mark.parametrize("fails", [False, True])
def test_the_end_of_a_download_does_not_interrupt_reading(
    window: UniLoadV13Window, site: Site, fails: bool
) -> None:
    table = window.downloads_table
    if fails:
        site.on_request = lambda _number: time.sleep(0.25) or (404, {}, b"")  # type: ignore[func-returns-value]
    window.details_panel.set_expanded(False)
    start(window, site.url)
    place = read_row(window, "file3.zip")
    finish(window)
    assert table.rowCount() == 9
    assert text(table, 0, COL_STATUS) != text(table, 1, COL_STATUS) or not fails
    assert window.focusWidget() is table
    assert (table.selected_task_id, table.currentColumn()) == place
    assert not window.details_panel.btn_toggle.isChecked()


def test_a_list_of_links_does_not_interrupt_reading(
    window: UniLoadV13Window, site: Site
) -> None:
    table = window.downloads_table
    start(window, *(f"{site.url}?{number}" for number in range(3)))
    place = read_row(window, "file3.zip")
    seen = set()

    def is_done() -> bool:
        seen.add((window.focusWidget() is table, table.selected_task_id, table.currentColumn()))
        return window._active_worker is None

    wait(is_done)
    QApplication.processEvents()
    assert table.rowCount() == 11
    assert seen == {(True, *place)}
    assert (table.selected_task_id, table.currentColumn()) == place


@pytest.mark.parametrize("button", ["btn_pause", "btn_cancel", "btn_restart"])
def test_the_link_field_gets_the_focus_of_a_button_that_is_switched_off(
    window: UniLoadV13Window, site: Site, button: str
) -> None:
    start(window, site.url)
    getattr(window, button).setFocus()
    finish(window)
    assert window.focusWidget() is window.quick_url_input
    # Nobody was reading, so the new download is selected
    assert window.downloads_table.currentRow() == 0


def test_cancel_leads_to_the_link_field(window: UniLoadV13Window, site: Site) -> None:
    start(window, site.url)
    window.btn_cancel.setFocus()
    window.btn_cancel.click()
    finish(window)
    assert window.focusWidget() is window.quick_url_input


def test_the_focus_stays_if_the_user_has_moved_on_after_cancel(
    window: UniLoadV13Window, site: Site
) -> None:
    for place in (window.downloads_table, window.details_panel.btn_toggle):
        start(window, site.url)
        assert window.focusWidget() is window.btn_pause
        window.cancel_active_download()
        assert window.focusWidget() not in (window.btn_pause, place)
        place.setFocus()
        finish(window)
        assert window.focusWidget() is place


def test_a_failure_is_shown_if_nobody_reads_the_list(
    window: UniLoadV13Window, site: Site
) -> None:
    window.details_panel.set_expanded(False)
    site.on_request = lambda _number: time.sleep(0.25) or (404, {}, b"")  # type: ignore[func-returns-value]
    start(window, site.url)
    finish(window)
    assert window.downloads_table.currentRow() == 0
    assert window.details_panel.btn_toggle.isChecked()


def test_the_next_row_is_selected_after_deleting(window: UniLoadV13Window) -> None:
    read_row(window, "file3.zip")
    window.delete_task_by_id("t3")
    assert names(window.downloads_table).count("file3.zip") == 0
    assert window.downloads_table.selected_task_id == "t2"
    assert window.focusWidget() is window.downloads_table


def test_a_row_says_that_it_waits_for_the_internet(table: DownloadsTable) -> None:
    running = replace(rows(1)[0], status=TaskStatus.DOWNLOADING)
    table.set_tasks([running])
    snapshot = ProgressSnapshot(
        task_id=running.task_id,
        status=TaskStatus.DOWNLOADING,
        message="",
        downloaded_bytes=5,
        is_offline=True,
    )
    table.apply_live_snapshot(snapshot, running)
    assert table.item(0, COL_SPEED).text() == i18n.tr("table.offline")

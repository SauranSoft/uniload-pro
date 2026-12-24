"""15.2.1: a lost history comes back, and its errors never stop a download."""

from __future__ import annotations

import errno
import os
import shutil
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path

import pytest

from tests.file_site import (
    NEW,
    OLD,
    SIZE,
    Site,
    content_of,
    data_files,
    download,
    files_of,
    history_is_held,
    interrupted_download,
    open_manager,
    running_site,
    wait_until,
)
from uniload_core import database
from uniload_core.database import DatabaseRecovery, TaskDatabase
from uniload_core.error_text import describe_error
from uniload_core.i18n import active_language, set_language, tr
from uniload_core.manager import DownloadManager
from uniload_core.models import DownloadTask, TaskStatus


@pytest.fixture
def site() -> Iterator[Site]:
    with running_site() as value:
        yield value


@pytest.fixture(autouse=True)
def russian() -> Iterator[None]:
    before = active_language()
    set_language("ru")
    yield
    set_language(before)


@pytest.fixture(autouse=True)
def impatient(monkeypatch: pytest.MonkeyPatch) -> None:
    """A test does not wait for another program as long as the real program does."""
    monkeypatch.setattr(database, "_BUSY_TIMEOUT_MS", 20, raising=False)
    monkeypatch.setattr(database, "_RETRY_SEC", 60.0, raising=False)


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "state.db"


def fill(path: Path, *names: str) -> None:
    """Run the program once: it adds records and is closed."""
    with TaskDatabase(path) as db:
        for name in names:
            db.upsert_task(_task(name))
        db.set_setting("ui_theme", "dark")


def _task(name: str, status: TaskStatus = TaskStatus.COMPLETED) -> DownloadTask:
    return DownloadTask(url=f"https://example.com/{name}", task_id=name, status=status)


def names_in(path: Path) -> list[str]:
    """Read the names of the records past the program."""
    with closing(sqlite3.connect(path)) as raw:
        return sorted(row[0] for row in raw.execute("SELECT task_id FROM tasks"))


def damage(path: Path) -> None:
    path.write_bytes(b"this is not a database" * 500)


def _empty_history(path: Path) -> None:
    other = path.parent / "other"
    TaskDatabase(other / "state.db").close()
    shutil.copyfile(other / "state.db", path)
    shutil.rmtree(other)


LOSSES: dict[str, Callable[[Path], object]] = {
    "missing": Path.unlink,
    "zero bytes": lambda path: path.write_bytes(b""),
    "no records": _empty_history,
}


# --- Lost and damaged files ------------------------------------------------------------


@pytest.mark.parametrize("loss", LOSSES)
def test_a_lost_history_comes_back_from_the_copy(path: Path, loss: str) -> None:
    fill(path, "a", "b")
    LOSSES[loss](path)
    with TaskDatabase(path) as db:
        assert db.recovery is DatabaseRecovery.FROM_BACKUP
        assert db.damaged_copy is None
        assert {task.task_id for task in db.list_tasks()} == {"a", "b"}
        assert db.get_setting("ui_theme") == "dark"
    with TaskDatabase(path) as db:
        assert db.recovery is None
        assert len(db.list_tasks()) == 2


def test_the_first_start_reports_nothing(path: Path) -> None:
    with TaskDatabase(path) as db:
        assert db.recovery is None
        assert db.list_tasks() == []


@pytest.mark.parametrize("loss", LOSSES)
def test_the_copy_survives_a_start_that_cannot_use_it(
    path: Path, loss: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    fill(path, "a", "b")
    LOSSES[loss](path)

    def no_space(*_args: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(database.shutil, "copyfile", no_space)
        TaskDatabase(path).close()
    with TaskDatabase(path) as db:
        assert {task.task_id for task in db.list_tasks()} == {"a", "b"}


@pytest.mark.parametrize("newest", ["damaged", "zero bytes", "missing"])
def test_the_older_copy_helps_if_the_newest_is_lost(path: Path, newest: str) -> None:
    fill(path, "a")
    fill(path, "b")
    damage(path)
    copy = path.with_name("state.backup.db")
    {"damaged": damage, **LOSSES}[newest](copy)
    with TaskDatabase(path) as db:
        assert db.recovery is DatabaseRecovery.FROM_BACKUP
        assert [task.task_id for task in db.list_tasks()] == ["a"]
        assert db.damaged_copy is not None


def test_the_older_copy_is_renewed_once_a_day(path: Path) -> None:
    older = path.with_name("state.backup-old.db")
    fill(path, "a")
    fill(path, "b")
    fill(path, "c")
    assert names_in(older) == ["a"]
    yesterday = time.time() - 25 * 60 * 60
    os.utime(older, (yesterday, yesterday))
    fill(path, "d")
    assert names_in(older) == ["a", "b", "c"]
    assert names_in(path.with_name("state.backup.db")) == ["a", "b", "c", "d"]


@pytest.mark.parametrize("way", ["delete", "clear"])
def test_a_removed_record_leaves_the_copies_too(path: Path, way: str) -> None:
    fill(path, "a")
    fill(path, "b")
    with TaskDatabase(path) as db:
        if way == "delete":
            db.delete_task("a")
        else:
            db.upsert_task(_task("b", TaskStatus.DOWNLOADING))
            assert db.clear_finished() == 1
        for copy in path.parent.glob("state.backup*.db"):
            assert names_in(copy) == ["b"]


def test_a_cleared_history_does_not_come_back(path: Path) -> None:
    with TaskDatabase(path) as db:
        db.upsert_task(_task("a"))
    with TaskDatabase(path) as db:
        db.clear_finished()
        db._conn.close()  # The program is killed
    for _ in range(2):
        with TaskDatabase(path) as db:
            assert db.recovery is None
            assert db.list_tasks() == []


def test_only_the_last_damaged_files_are_kept(path: Path) -> None:
    seen: list[Path] = []
    for _ in range(5):
        fill(path, "a")
        damage(path)
        with TaskDatabase(path) as db:
            assert db.damaged_copy is not None
            seen.append(db.damaged_copy)
    assert sorted(path.parent.glob("state.damaged-*.db")) == seen[-3:]


# --- The file cannot be written for a while --------------------------------------------


def fill_disk(db: TaskDatabase) -> None:
    """The file of the history cannot grow any more; SQLite reports a full disk."""
    db._conn.execute("PRAGMA max_page_count=1")
    with pytest.raises(sqlite3.OperationalError, match="full"):
        for number in range(10_000):
            db._conn.execute(
                "INSERT INTO tasks (task_id, url, engine, category, status, created_at,"
                " updated_at) VALUES (?, '', 'turbo', 'file', 'completed', '2025', '2025')",
                (f"{number:032}",),
            )
            db._conn.commit()
    db._conn.rollback()


def test_a_download_goes_on_while_another_program_holds_the_history(
    tmp_path: Path, site: Site
) -> None:
    with open_manager(tmp_path) as manager, history_is_held(manager):
        task = download(manager, site.url)
        assert content_of(task) == OLD
        (row,) = manager.list_history()
        assert (row.status, row.sha256) == (TaskStatus.COMPLETED, task.sha256)
        assert row.target_path == task.target_path
        assert manager.list_history(status=TaskStatus.COMPLETED) == [row]
        assert manager.list_history(status=TaskStatus.FAILED) == []
        assert names_in(manager.paths.db_path) == []
    assert names_in(tmp_path / "data" / "state.db") == [task.task_id]


def test_a_download_goes_on_while_the_disk_of_the_history_is_full(
    tmp_path: Path, site: Site
) -> None:
    with open_manager(tmp_path) as manager:
        fill_disk(manager.db)
        task = download(manager, site.url)
        assert content_of(task) == OLD
        assert manager.list_history()[0].status == TaskStatus.COMPLETED
        assert task.task_id not in names_in(manager.paths.db_path)
        manager.db._conn.execute("PRAGMA max_page_count=1000000")
        manager.db.set_setting("ui_theme", "dark")  # Any change brings the record along
        assert task.task_id in names_in(manager.paths.db_path)


def test_a_waiting_record_is_written_without_another_download(
    path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(database, "_RETRY_SEC", 0.05, raising=False)
    with TaskDatabase(path) as db:
        with history_is_held(path):
            db.upsert_task(_task("a"))
            time.sleep(0.2)
            assert names_in(path) == []
        wait_until(lambda: names_in(path) == ["a"])


def test_a_waiting_record_can_be_changed_and_removed(path: Path) -> None:
    fill(path, "a", "b")
    with TaskDatabase(path) as db:
        with history_is_held(path):
            db.upsert_task(_task("a", TaskStatus.DOWNLOADING))
            db.upsert_task(_task("c", TaskStatus.DOWNLOADING))
            assert db.get_active_task_ids() == {"a", "c"}
            db.update_status("a", TaskStatus.PAUSED)
            task = db.get_task("a")
            assert task is not None and task.status == TaskStatus.PAUSED
            assert [task.task_id for task in db.list_tasks(limit=2)] == ["c", "a"]
            db.upsert_task(_task("c", TaskStatus.FAILED))
            with pytest.raises(sqlite3.OperationalError):
                db.clear_finished()
            assert len(db.list_tasks()) == 3
        assert db.clear_finished() == 2
        assert [task.task_id for task in db.list_tasks()] == ["a"]
        assert names_in(path) == ["a"]


def test_removing_fails_as_a_whole(tmp_path: Path, site: Site) -> None:
    with open_manager(tmp_path) as manager:
        task = interrupted_download(manager, site)
        saved = manager.saved_bytes()
        with history_is_held(manager):
            with pytest.raises(sqlite3.OperationalError):
                manager.delete_task(task.task_id)
            with pytest.raises(sqlite3.OperationalError):
                manager.clear_finished()
            assert [row.task_id for row in manager.list_history()] == [task.task_id]
        time.sleep(0.1)
        assert manager.saved_bytes() == saved
        assert content_of(download(manager, site.url, task_id=task.task_id)) == OLD


def test_the_program_starts_while_another_one_holds_the_history(
    tmp_path: Path, site: Site
) -> None:
    with open_manager(tmp_path) as manager:
        task = interrupted_download(manager, site)
        manager.db.update_status(task.task_id, TaskStatus.DOWNLOADING)  # As after a crash
    data_dir = tmp_path / "data"
    with history_is_held(data_dir / "state.db"), DownloadManager(base_data_dir=data_dir) as manager:
        (row,) = manager.list_history()
        assert row.status == TaskStatus.FAILED
        assert row.error_message == tr("core.db.interrupted")
        assert manager.saved_bytes() > 0
    with DownloadManager(base_data_dir=data_dir) as manager:
        assert manager.list_history()[0].status == TaskStatus.FAILED
        assert manager.saved_bytes() > 0


def test_after_a_crash_the_list_shows_how_much_is_downloaded(tmp_path: Path, site: Site) -> None:
    with open_manager(tmp_path) as manager:
        task = interrupted_download(manager, site)
        saved = manager.saved_bytes()
        # The last bytes were not confirmed yet, so they are downloaded again
        with data_files(manager)[0].open("ab") as part:
            part.write(b"?" * 5000)
        # What the history has while a download is running
        task.status, task.downloaded_bytes, task.error_message = TaskStatus.DOWNLOADING, 0, None
        manager.db.upsert_task(task)
    with open_manager(tmp_path) as manager:
        (row,) = manager.list_history()
        assert row.status == TaskStatus.FAILED
        assert row.downloaded_bytes == saved > 0
        assert row.total_bytes == SIZE
        assert content_of(download(manager, site.url, task_id=row.task_id)) == OLD


def test_after_a_crash_an_old_progress_is_not_shown(tmp_path: Path, site: Site) -> None:
    with open_manager(tmp_path) as manager:
        task = interrupted_download(manager, site)
        assert task.downloaded_bytes > 0
        # The next attempt found another file on the server and has just begun from zero
        for path in data_files(manager):
            path.unlink()
        task.status, task.error_message = TaskStatus.DOWNLOADING, None
        manager.db.upsert_task(task)
    with open_manager(tmp_path) as manager:
        (row,) = manager.list_history()
        assert (row.status, row.downloaded_bytes) == (TaskStatus.FAILED, 0)


def test_a_new_attempt_without_a_network_leaves_the_row_as_it_was(tmp_path: Path) -> None:
    with open_manager(tmp_path) as manager:
        with running_site() as site:
            before = download(manager, site.url)
        after = download(manager, site.url, task_id=before.task_id)
        assert after.status == TaskStatus.FAILED
        (row,) = manager.list_history()
        assert (row.filename, row.total_bytes) == ("data.bin", SIZE)
        assert (row.target_path, row.site_key) == (before.target_path, "127.0.0.1")


def test_rows_stay_visible_if_the_file_cannot_be_read(tmp_path: Path, site: Site) -> None:
    with open_manager(tmp_path) as manager:
        task = download(manager, site.url)
        assert len(manager.list_history()) == 1
        manager.db._conn.close()
        assert [row.task_id for row in manager.list_history()] == [task.task_id]
        row = manager.get_task(task.task_id)
        assert row is not None and row.status == TaskStatus.COMPLETED
        site.publish_new()
        assert content_of(download(manager, site.url)) == NEW
        assert len(files_of(manager)) == 2


# --- Values that SQLite does not take --------------------------------------------------


def test_impossible_values_do_not_break_a_record(path: Path) -> None:
    with TaskDatabase(path) as db:
        task = _task("a")
        task.total_bytes, task.downloaded_bytes = 10**19, 2**63
        task.url = "https://example.com/\ud800"
        task.filename = "name \udfff.bin"
        db.upsert_task(task)
        stored = db.get_task("a")
        assert stored is not None
        assert (stored.total_bytes, stored.downloaded_bytes) == (None, 0)
        assert stored.url.startswith("https://example.com/")
        assert stored.filename.endswith(".bin")


def test_broken_text_of_a_site_does_not_hold_up_other_records(path: Path) -> None:
    with TaskDatabase(path) as db:
        task = _task("a")
        task.selected_format_id = "137-\ud83d"
        task.quality_label = "1080p (\ud83d)"
        db.upsert_task(task)
        db.upsert_task(_task("b"))
    with TaskDatabase(path) as db:
        assert {task.task_id for task in db.list_tasks()} == {"a", "b"}


def test_a_server_that_announces_an_impossible_size(tmp_path: Path, site: Site) -> None:
    site.on_request = lambda _number: (
        206,
        {"Content-Type": "application/zip", "Content-Range": f"bytes 0-{SIZE - 1}/{10**19}"},
        OLD,
    )
    with open_manager(tmp_path) as manager:
        task = download(manager, site.url)
        assert task.status in {TaskStatus.COMPLETED, TaskStatus.FAILED}
        assert manager.list_history()[0].status == task.status
        assert "sqlite" not in (task.error_message or "").lower()


# --- What the user is told -------------------------------------------------------------


@pytest.mark.parametrize("language", ["ru", "kk", "en"])
def test_errors_of_the_history_are_explained(path: Path, language: str) -> None:
    set_language(language)
    with TaskDatabase(path) as db:
        with history_is_held(path), pytest.raises(sqlite3.Error) as caught:
            db.set_setting("ui_theme", "dark")
        assert describe_error(caught.value) == tr("core.db.locked")
        fill_disk(db)
        with pytest.raises(sqlite3.Error) as caught:
            db.set_setting("ui_theme", "x" * 10_000)
        assert describe_error(caught.value) == tr("core.db.disk_full")
        db._conn.execute("PRAGMA query_only=1")
        with pytest.raises(sqlite3.Error) as caught:
            db.set_setting("ui_theme", "dark")
        assert describe_error(caught.value) == tr("core.db.unavailable", reason=caught.value)

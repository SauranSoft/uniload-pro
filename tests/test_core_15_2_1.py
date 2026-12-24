"""15.2.1: a finished file is the file of the server, and what is downloaded is not lost."""

from __future__ import annotations

import asyncio
import errno
import functools
import json
import os
import shutil
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from tests.file_site import (
    LOGIN_PAGE,
    NEW,
    NEW_DATE,
    OLD,
    OLD_DATE,
    SIZE,
    Folder,
    Site,
    busy_error,
    content_of,
    data_files,
    download,
    files_of,
    interrupted_download,
    login_page,
    not_moved,
    open_manager,
    refusal,
    running_site,
    saved_bytes,
    wait_until,
)
from uniload_core import storage
from uniload_core.config import PROGRESS_THROTTLE_SEC
from uniload_core.engines import DownloadController, staging
from uniload_core.engines.staging import PartFile, PartWriter
from uniload_core.i18n import active_language, set_language, tr
from uniload_core.manager import DownloadManager
from uniload_core.models import DownloadTask, ProgressSnapshot, TaskStatus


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


@pytest.fixture
def manager(tmp_path: Path) -> Iterator[DownloadManager]:
    with open_manager(tmp_path) as value:
        yield value


# --- The file on the server is replaced during the download ----------------------------


@pytest.mark.parametrize("threads", [1, 4])
@pytest.mark.parametrize("size", [SIZE, SIZE + 100_000, SIZE - 100_000])
@pytest.mark.parametrize("marks", ["both", "etag", "date"])
def test_two_versions_of_a_file_are_never_mixed(
    tmp_path: Path, site: Site, threads: int, size: int, marks: str
) -> None:
    site.piece = 100_000  # Every reply breaks off, so the program has to come back often
    if marks == "etag":
        site.modified = None
    if marks == "date":
        site.etag = None

    def replace_file(number: int) -> None:
        if number == 1 + 2 * threads:
            etag, modified = site.etag, site.modified
            site.publish_new(NEW[:size])
            site.etag = site.etag if etag else None
            site.modified = site.modified if modified else None

    site.on_request = replace_file
    seen: list[ProgressSnapshot] = []
    with open_manager(tmp_path, threads) as manager:
        task = download(manager, site.url, seen)
    assert content_of(task) == NEW[:size]
    assert task.total_bytes == size
    assert any("изменился" in (snapshot.notice or "") for snapshot in seen)


def test_a_replaced_file_is_noticed_on_a_later_try(manager: DownloadManager, site: Site) -> None:
    site.piece = 100_000
    site.on_request = lambda number: (500, {}, b"") if number > 8 else None
    first = download(manager, site.url)
    assert first.status == TaskStatus.FAILED
    assert saved_bytes(manager) > 0

    site.publish_new()
    site.on_request = None
    seen: list[ProgressSnapshot] = []
    again = download(manager, site.url, seen, task_id=first.task_id)
    assert content_of(again) == NEW
    assert any("изменился" in (snapshot.notice or "") for snapshot in seen)


@pytest.mark.parametrize("threads", [1, 4])
def test_servers_that_name_one_file_differently_do_no_harm(
    tmp_path: Path, site: Site, threads: int
) -> None:
    """Behind one address there can be several servers: other ETag, same date, same file."""

    def next_server(number: int) -> None:
        site.etag = f'"server-{number % 3}"'

    site.piece = 100_000
    site.on_request = next_server
    seen: list[ProgressSnapshot] = []
    with open_manager(tmp_path, threads) as manager:
        task = download(manager, site.url, seen)
    assert content_of(task) == OLD
    assert not any(snapshot.notice for snapshot in seen)
    assert site.sent < 2 * SIZE


@pytest.mark.parametrize("threads", [1, 4])
def test_servers_that_never_agree_give_a_file_of_one_version(
    tmp_path: Path, site: Site, threads: int
) -> None:
    """Two versions at once, for example while a new release spreads over the servers."""
    versions = [(OLD, '"old"', OLD_DATE), (NEW[:SIZE], '"new"', NEW_DATE)]

    def next_server(number: int) -> None:
        site.body, site.etag, site.modified = versions[number % 2]

    site.on_request = next_server
    with open_manager(tmp_path, threads) as manager:
        task = download(manager, site.url)
    assert content_of(task) in (OLD, NEW[:SIZE])


# --- Something else comes instead of the file ------------------------------------------


@pytest.mark.parametrize("threads", [1, 4])
@pytest.mark.parametrize("first", [1, 6], ids=["at the start", "in the middle"])
def test_login_page_never_gets_into_the_file(
    tmp_path: Path, site: Site, threads: int, first: int
) -> None:
    site.piece = 100_000
    site.on_request = lambda number: login_page() if first <= number < first + 2 else None
    with open_manager(tmp_path, threads) as manager:
        task = download(manager, site.url)
    assert content_of(task) == OLD
    assert site.sent < SIZE + 400_000  # Nothing was thrown away


@pytest.mark.parametrize("threads", [1, 4])
def test_downloaded_part_outlives_a_login_page(
    tmp_path: Path, site: Site, threads: int
) -> None:
    site.piece = 100_000
    site.on_request = lambda number: login_page() if number > 6 else None
    with open_manager(tmp_path, threads) as manager:
        first = download(manager, site.url)
        assert first.status == TaskStatus.FAILED
        assert "веб-страницу" in (first.error_message or "")
        kept = saved_bytes(manager)
        assert kept > 0

        # The page is still there: the link check itself gets it
        again = download(manager, site.url, task_id=first.task_id)
        assert again.status == TaskStatus.FAILED
        assert "веб-страницу" in (again.error_message or "")
        assert saved_bytes(manager) == kept

        site.on_request = None
        site.sent = 0
        done = download(manager, site.url, task_id=first.task_id)
    assert content_of(done) == OLD
    assert site.sent <= SIZE - kept + 1


@pytest.mark.parametrize("threads", [1, 4])
def test_one_reply_without_resume_support_costs_nothing(
    tmp_path: Path, site: Site, threads: int
) -> None:
    site.piece = 100_000

    def refuse_once(number: int) -> None:
        site.can_resume = number != 7

    site.on_request = refuse_once
    with open_manager(tmp_path, threads) as manager:
        task = download(manager, site.url)
    assert content_of(task) == OLD
    assert site.sent < SIZE + 300_000


@pytest.mark.parametrize("threads", [1, 4])
def test_a_server_that_stops_supporting_resume_is_still_used(
    tmp_path: Path, site: Site, threads: int
) -> None:
    site.piece = 100_000

    def refuse_for_good(number: int) -> None:
        if number > 6:
            site.can_resume, site.piece = False, 0

    site.on_request = refuse_for_good
    with open_manager(tmp_path, threads) as manager:
        task = download(manager, site.url)
    assert content_of(task) == OLD


# --- After a power failure the end of a file on the disk can be zeros -------------------


@pytest.mark.parametrize("threads", [1, 4])
def test_data_that_never_reached_the_disk_is_not_trusted(
    tmp_path: Path, site: Site, threads: int
) -> None:
    with open_manager(tmp_path, threads) as manager:
        task = interrupted_download(manager, site)
        confirmed = saved_bytes(manager)
        for path in data_files(manager):
            with path.open("ab") as file:
                file.write(bytes(50_000))  # Windows shows the length, the data is not there
        done = download(manager, site.url, task_id=task.task_id)
    assert content_of(done) == OLD
    assert site.sent <= SIZE - confirmed + 1  # And what is there is not downloaded again


@pytest.mark.parametrize("record", ["", "abc", "-5", "1e3", "9" * 40])
def test_a_damaged_record_of_the_length_costs_only_that_part(
    manager: DownloadManager, site: Site, record: str
) -> None:
    task = interrupted_download(manager, site)
    confirmed = saved_bytes(manager)
    first = data_files(manager)[0]
    lost = first.stat().st_size
    first.with_suffix(".len").write_text(record, encoding="utf-8")
    done = download(manager, site.url, task_id=task.task_id)
    assert content_of(done) == OLD
    assert site.sent == SIZE - confirmed + lost + 1


def test_the_recorded_length_is_already_on_the_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    flushed: list[int] = []
    real_fsync = os.fsync

    def fsync(descriptor: int) -> None:
        real_fsync(descriptor)
        flushed.append(os.fstat(descriptor).st_size)

    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(staging, "_CONFIRM_SEC", 0.0)
    part = PartFile(tmp_path / "part_00.dat")
    record = tmp_path / "part_00.len"

    async def write() -> None:
        async with PartWriter(part, DownloadController(), append=True) as writer:
            assert int(record.read_text(encoding="utf-8")) == 0
            for number in range(1, 4):
                await writer.write(bytes(1000))
                assert int(record.read_text(encoding="utf-8")) == number * 1000
                assert number * 1000 in flushed

    asyncio.run(write())


def test_data_is_recorded_from_time_to_time_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Waiting for the disk after every chunk would make the download slow."""
    monkeypatch.setattr(staging, "_CONFIRM_SEC", 1000.0)
    monkeypatch.setattr(staging, "_CONFIRM_BYTES", 5000)
    part = PartFile(tmp_path / "part_00.dat")
    record = tmp_path / "part_00.len"
    lengths: list[int] = []

    async def write() -> None:
        async with PartWriter(part, DownloadController(), append=True) as writer:
            for _ in range(6):
                await writer.write(bytes(1000))
                lengths.append(int(record.read_text(encoding="utf-8")))

    asyncio.run(write())
    assert lengths == [0, 0, 0, 0, 5000, 5000]
    assert int(record.read_text(encoding="utf-8")) == 6000  # The end of the reply


def test_a_complete_but_unconfirmed_file_is_not_taken_for_ready(
    tmp_path: Path, site: Site
) -> None:
    """The server cannot continue files, so the file on the disk is all or nothing."""
    with open_manager(tmp_path, 1) as manager:
        task = interrupted_download(manager, site)
        payload = data_files(manager)[0]
        with payload.open("ab") as file:
            file.write(bytes(SIZE - payload.stat().st_size))
        site.can_resume = False
        manifest = payload.parent / "manifest.json"
        text = manifest.read_text(encoding="utf-8")
        assert '"can_resume": true' in text
        manifest.write_text(text.replace("true", "false"), encoding="utf-8")
        done = download(manager, site.url, task_id=task.task_id)
    assert content_of(done) == OLD


@pytest.mark.parametrize("threads", [1, 4])
@pytest.mark.parametrize("manifest", [None, "", "\0" * 100, "[]"])
def test_data_of_an_unknown_file_is_not_continued(
    tmp_path: Path, site: Site, threads: int, manifest: str | None
) -> None:
    with open_manager(tmp_path, threads) as manager:
        task = interrupted_download(manager, site)
        path = data_files(manager)[0].parent / "manifest.json"
        path.unlink()
        if manifest is not None:
            path.write_text(manifest, encoding="utf-8")
        site.publish_new()
        done = download(manager, site.url, task_id=task.task_id)
    assert content_of(done) == NEW


@pytest.mark.parametrize(("size", "waits"), [(2000, 2), (9 * 1024 * 1024, 7)])
def test_small_files_do_not_wait_for_the_disk_more_than_needed(
    tmp_path: Path, site: Site, monkeypatch: pytest.MonkeyPatch, size: int, waits: int
) -> None:
    """Six waits for every file made a list of small ones twice as slow."""
    flushed: list[int] = []
    real_fsync = os.fsync

    def fsync(descriptor: int) -> None:
        real_fsync(descriptor)
        flushed.append(os.fstat(descriptor).st_size)

    site.body = bytes(range(250)) * (size // 250)
    with open_manager(tmp_path, 1) as manager:
        monkeypatch.setattr(os, "fsync", fsync)
        task = download(manager, site.url)
    assert content_of(task) == site.body
    assert len(site.body) in flushed  # The data itself always waits
    assert len(flushed) <= waits


def test_a_small_file_does_not_flood_the_window_with_news(tmp_path: Path, site: Site) -> None:
    """65 messages about every megabyte kept the window busy during a list of small files."""
    seen: list[ProgressSnapshot] = []
    with open_manager(tmp_path) as manager:
        begun = time.monotonic()
        assert content_of(download(manager, site.url, seen)) == OLD
        spent = time.monotonic() - begun
    news = [snapshot for snapshot in seen if snapshot.status == TaskStatus.DOWNLOADING]
    assert 1 <= len(news) <= 3 + spent / PROGRESS_THROTTLE_SEC


# --- A finished file that does not get into its folder ---------------------------------


@pytest.fixture
def folder(monkeypatch: pytest.MonkeyPatch) -> Folder:
    return Folder(monkeypatch)


@pytest.mark.parametrize(
    ("number", "reason"),
    [
        (errno.EACCES, "The media is write protected"),
        (errno.ENOSPC, "На диске закончилось место"),
    ],
)
def test_a_finished_file_is_kept_until_the_folder_takes_it(
    tmp_path: Path, site: Site, folder: Folder, number: int, reason: str
) -> None:
    folder.answers = [refusal(number)]
    with open_manager(tmp_path) as manager:
        task = download(manager, site.url)
        assert task.status == TaskStatus.FAILED
        assert task.error_message == tr(
            "storage.error.move_failed", folder=tmp_path / "files" / "127.0.0.1", error=reason
        )
    site.sent, site.on_request = 0, lambda _number: (500, {}, b"")
    with open_manager(tmp_path) as manager:  # Also after the program was closed
        done = download(manager, site.url, task_id=task.task_id)
        assert content_of(done) == OLD
        assert manager.list_history() == [done]
    assert site.sent == 0
    assert done.sha256


def test_a_file_that_is_open_elsewhere_is_moved_as_soon_as_it_is_free(
    manager: DownloadManager, site: Site, folder: Folder
) -> None:
    """An antivirus reads a new file for a few seconds."""
    folder.answers = [busy_error() for _ in range(5)]
    seen: list[ProgressSnapshot] = []
    task = download(manager, site.url, seen)
    assert content_of(task) == OLD
    assert folder.tries == 6
    told = [snapshot.notice for snapshot in seen if snapshot.notice]
    assert told == [tr("core.turbo.file_busy", name="data.bin")]


def test_a_file_that_stays_open_elsewhere_is_not_lost(
    manager: DownloadManager, site: Site, folder: Folder, monkeypatch: pytest.MonkeyPatch
) -> None:
    impatient = functools.partial(storage.retry_while_busy, seconds=0.05)
    monkeypatch.setattr(storage, "retry_while_busy", impatient)
    folder.answers = [busy_error() for _ in range(1000)]
    task = download(manager, site.url)
    assert task.status == TaskStatus.FAILED
    assert saved_bytes(manager) == SIZE
    folder.answers = []
    site.sent = 0
    assert content_of(download(manager, site.url, task_id=task.task_id)) == OLD
    assert site.sent == 0


def test_a_finished_file_can_go_to_another_folder(
    tmp_path: Path, manager: DownloadManager, site: Site, folder: Folder
) -> None:
    task = not_moved(manager, site, folder)
    other = tmp_path / "other"
    other.mkdir()
    (other / "data.bin").write_bytes(b"mine")
    done = download(manager, site.url, task_id=task.task_id, folder=other)
    assert content_of(done) == OLD
    assert done.target_path == other / "data (1).bin"
    assert (other / "data.bin").read_bytes() == b"mine"
    assert site.paths == []
    assert saved_bytes(manager) == 0


def test_a_useless_other_folder_costs_nothing(
    tmp_path: Path, manager: DownloadManager, site: Site, folder: Folder
) -> None:
    task = not_moved(manager, site, folder)
    lost = download(manager, site.url, task_id=task.task_id, folder=tmp_path / "missing")
    assert lost.status == TaskStatus.FAILED
    assert lost.error_message == tr("storage.error.read_only", path=tmp_path / "missing")
    assert content_of(download(manager, site.url, task_id=task.task_id)) == OLD
    assert site.paths == []


def test_cancelling_the_move_keeps_the_file(
    manager: DownloadManager, site: Site, folder: Folder, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = not_moved(manager, site, folder)
    controller = DownloadController()
    copy_file = storage._copy_file

    def copy(*args: Any) -> None:
        assert len(files_of(manager)) == 0
        controller.request_cancel()
        copy_file(*args)

    monkeypatch.setattr(storage, "_copy_file", copy)
    folder.answers = [OSError(errno.EXDEV, "Another disk")]
    stopped = download(manager, site.url, task_id=task.task_id, controller=controller)
    assert stopped.status == TaskStatus.CANCELLED
    assert files_of(manager) == []  # No half-written copy either
    assert content_of(download(manager, site.url, task_id=task.task_id)) == OLD
    assert site.paths == []


def test_a_folder_that_takes_no_files_is_found_before_the_download(
    manager: DownloadManager, site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(_folder: Path) -> None:
        raise PermissionError(errno.EACCES, "Access is denied")

    monkeypatch.setattr(storage, "write_test_file", refuse, raising=False)
    task = download(manager, site.url)
    assert task.status == TaskStatus.FAILED
    assert "нельзя записывать" in (task.error_message or "")
    assert len(site.paths) == 1  # Only the check of the link


def make_older(manager: DownloadManager, task: DownloadTask, days: int) -> None:
    moment = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    with closing(sqlite3.connect(manager.paths.db_path)) as history, history:
        history.execute(
            "UPDATE tasks SET updated_at = ? WHERE task_id = ?", (moment, task.task_id)
        )


def test_a_finished_file_waits_longer_than_a_part(
    tmp_path: Path, site: Site, folder: Folder
) -> None:
    with open_manager(tmp_path) as manager:
        part = interrupted_download(manager, site)
        finished = not_moved(manager, site, folder)
        make_older(manager, finished, 30)
        make_older(manager, part, 8)
    with open_manager(tmp_path) as manager:
        assert [path.name for path in manager.paths.staging_dir.iterdir()] == [finished.task_id]
        assert content_of(download(manager, site.url, task_id=finished.task_id)) == OLD


def crash_during_the_move(manager: DownloadManager, task: DownloadTask, copy: Path) -> None:
    """Leave everything as a program that is killed while it copies to another disk does."""
    copy.write_bytes(OLD[:5000])
    note = json.dumps({"path": str(copy)})
    (manager.paths.staging_dir / task.task_id / "copy.json").write_text(note, encoding="utf-8")
    manager.db.update_status(task.task_id, TaskStatus.ASSEMBLING)


def test_a_half_written_copy_is_removed_at_the_next_start(
    tmp_path: Path, site: Site, folder: Folder
) -> None:
    copy = tmp_path / "files" / "127.0.0.1" / f".uniload_tmp_{'0' * 32}"
    with open_manager(tmp_path) as manager:
        task = not_moved(manager, site, folder)
        crash_during_the_move(manager, task, copy)
    with open_manager(tmp_path) as manager:
        wait_until(lambda: not copy.exists())
        (row,) = manager.list_history()
        assert row.status == TaskStatus.FAILED
        assert row.error_message == tr("core.db.move_interrupted")
        assert row.downloaded_bytes == SIZE
        assert content_of(download(manager, site.url, task_id=task.task_id)) == OLD
    assert site.paths == []


def test_a_half_written_copy_on_a_lost_disk_is_removed_when_the_disk_is_back(
    tmp_path: Path, site: Site, folder: Folder
) -> None:
    disk, away = tmp_path / "disk", tmp_path / "away"
    disk.mkdir()
    copy = disk / f".uniload_tmp_{'0' * 32}"
    with open_manager(tmp_path) as manager:
        task = not_moved(manager, site, folder)
        crash_during_the_move(manager, task, copy)
        disk.rename(away)
        assert content_of(download(manager, site.url, task_id=task.task_id)) == OLD
        assert saved_bytes(manager) == 0
        staging_dir = manager.paths.staging_dir
    away.rename(disk)
    with open_manager(tmp_path):
        wait_until(lambda: not copy.exists() and not any(staging_dir.iterdir()))


# --- What is downloaded stays when the server refuses to go on --------------------------


@pytest.mark.parametrize("status", [401, 403, 404, 410])
def test_a_refusal_keeps_what_is_downloaded(tmp_path: Path, site: Site, status: int) -> None:
    site.piece = 100_000
    site.on_request = lambda number: (status, {}, b"") if number > 5 else None
    with open_manager(tmp_path) as manager:
        task = download(manager, site.url)
        assert task.status == TaskStatus.FAILED
        assert str(status) in (task.error_message or "")
        assert (task.error_message or "").endswith(tr("core.part_kept"))
        kept = saved_bytes(manager)
        assert kept >= 200_000
    site.sent, site.piece, site.on_request = 0, 0, None
    with open_manager(tmp_path) as manager:
        assert content_of(download(manager, site.url, task_id=task.task_id)) == OLD
    assert site.sent == SIZE - kept + 1  # One byte is the check of the link


@pytest.mark.parametrize("threads", [1, 4])
@pytest.mark.parametrize("marks", ["same", "other", "none"])
def test_a_new_link_continues_the_file(
    tmp_path: Path, site: Site, threads: int, marks: str
) -> None:
    with open_manager(tmp_path, threads) as manager:
        task = interrupted_download(manager, site)
        kept = saved_bytes(manager)
        if marks == "other":  # The same file on another server of the site
            site.etag, site.modified = '"mirror"', NEW_DATE
        if marks == "none":
            site.etag = site.modified = None
        link = f"{site.url}?key=2"
        done = download(manager, link, task_id=task.task_id)
        assert content_of(done) == OLD
        assert manager.list_history() == [done]
        assert done.url == link
    samples = 2 * 64 * 1024
    assert SIZE - kept < site.sent <= SIZE - kept + samples + 1


@pytest.mark.parametrize("body", [NEW[:SIZE], NEW, OLD[:-1], LOGIN_PAGE])
def test_a_new_link_to_another_file_changes_nothing(
    manager: DownloadManager, site: Site, body: bytes
) -> None:
    task = interrupted_download(manager, site)
    kept = saved_bytes(manager)
    site.body, site.etag, site.modified = body, None, None
    if body == LOGIN_PAGE:
        site.mime = "text/html"
    refused = download(manager, f"{site.url}?key=2", task_id=task.task_id)
    assert refused.status == TaskStatus.FAILED
    assert (refused.error_message or "").endswith(tr("core.part_kept"))
    (row,) = manager.list_history()
    assert row.url == site.url
    assert saved_bytes(manager) == kept

    site.body, site.etag, site.modified = OLD, '"old"', OLD_DATE
    site.mime = "application/octet-stream"
    site.sent = 0
    assert content_of(download(manager, site.url, task_id=task.task_id)) == OLD
    assert site.sent == SIZE - kept + 1


@pytest.mark.parametrize("answer", ["no resume", 500, 404])
def test_a_new_link_that_does_not_work_changes_nothing(
    manager: DownloadManager, site: Site, answer: str | int
) -> None:
    task = interrupted_download(manager, site)
    kept = saved_bytes(manager)
    if isinstance(answer, int):
        site.on_request = lambda _number: (answer, {}, b"")
    else:
        site.can_resume = False
    refused = download(manager, f"{site.url}?key=2", task_id=task.task_id)
    assert refused.status == TaskStatus.FAILED
    if answer == "no resume":
        assert tr("core.turbo.link_cannot_resume") in (refused.error_message or "")
    (row,) = manager.list_history()
    assert row.url == site.url
    assert saved_bytes(manager) == kept


# --- Free space ------------------------------------------------------------------------


def set_free_space(monkeypatch: pytest.MonkeyPatch, free: int) -> None:
    real = shutil.disk_usage
    monkeypatch.setattr(storage, "_SPACE_RESERVE_BYTES", 0, raising=False)
    monkeypatch.setattr(
        storage.shutil, "disk_usage", lambda path: real(path)._replace(free=free)
    )


def test_a_resumed_download_needs_space_for_the_rest_only(
    manager: DownloadManager, site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = interrupted_download(manager, site)
    missing = SIZE - saved_bytes(manager)
    set_free_space(monkeypatch, missing - 1)
    refused = download(manager, site.url, task_id=task.task_id)
    assert refused.status == TaskStatus.FAILED
    assert "Недостаточно места" in (refused.error_message or "")
    assert saved_bytes(manager) == SIZE - missing
    set_free_space(monkeypatch, missing + 256 * 1024)  # One part is on the disk twice
    assert content_of(download(manager, site.url, task_id=task.task_id)) == OLD


def test_a_small_file_does_not_need_half_a_gigabyte(
    tmp_path: Path, site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_free_space(monkeypatch, 100 * 1024 * 1024)
    with open_manager(tmp_path, min_disk_space_mb=500) as manager:
        assert content_of(download(manager, site.url)) == OLD


# --- Rows that are removed from the history ---------------------------------------------


@pytest.mark.parametrize("way", ["delete", "clear"])
def test_a_removed_row_takes_its_downloaded_part_along(
    manager: DownloadManager, site: Site, folder: Folder, way: str
) -> None:
    part = interrupted_download(manager, site)
    whole = not_moved(manager, site, folder)
    ready = content_of(download(manager, site.url))
    assert manager.saved_bytes() > SIZE
    assert manager.saved_bytes(whole.task_id) == SIZE
    if way == "clear":
        assert manager.clear_finished() == 3
    else:
        manager.delete_task(part.task_id)
        manager.delete_task(whole.task_id)
    wait_until(lambda: not any(manager.paths.staging_dir.iterdir()))
    assert manager.saved_bytes() == 0
    assert [path.read_bytes() for path in files_of(manager)] == [ready]

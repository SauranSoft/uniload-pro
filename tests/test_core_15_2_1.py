"""15.2.1: a finished file is the file of the server, and what is downloaded is not lost."""

from __future__ import annotations

import asyncio
import dataclasses
import os
import random
import re
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from uniload_core.config import CoreConfig
from uniload_core.engines import DownloadController, staging
from uniload_core.engines.staging import PartFile, PartWriter
from uniload_core.i18n import active_language, set_language
from uniload_core.manager import DownloadManager
from uniload_core.models import DownloadTask, ProgressSnapshot, TaskStatus

SIZE = 1024 * 1024
OLD = random.Random(1).randbytes(SIZE)
NEW = random.Random(2).randbytes(SIZE + 100_000)
OLD_DATE = "Wed, 01 Oct 2025 10:00:00 GMT"
NEW_DATE = "Thu, 02 Oct 2025 10:00:00 GMT"
LOGIN_PAGE = b"<html><body>Please log in to this network</body></html>"

# status, headers, body
Answer = tuple[int, dict[str, str], bytes]


class Site:
    """The file of the test server; a test changes it while a download is running."""

    def __init__(self) -> None:
        self.body = OLD
        self.etag: str | None = '"old"'
        self.modified: str | None = OLD_DATE
        self.mime: str | None = "application/octet-stream"
        self.can_resume = True
        self.piece = 0  # Bytes of each reply before the connection breaks; 0: never breaks
        self.on_request: Callable[[int], Answer | None] | None = None
        self.ranges: list[str | None] = []
        self.paths: list[str] = []
        self.sent = 0
        self.lock = threading.Lock()
        self.url = ""

    def publish_new(self, body: bytes = NEW) -> None:
        self.body, self.etag, self.modified = body, '"new"', NEW_DATE


def login_page(_number: int = 0) -> Answer:
    return 200, {"Content-Type": "text/html; charset=utf-8"}, LOGIN_PAGE


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args: object) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        site: Site = self.server.site  # type: ignore[attr-defined]
        wanted = self.headers.get("Range")
        with site.lock:
            number = len(site.ranges)
            site.ranges.append(wanted)
            site.paths.append(self.path)
            answer = site.on_request(number) if site.on_request else None
            body = site.body
            headers = {
                "Content-Type": site.mime,
                "ETag": site.etag,
                "Last-Modified": site.modified,
            }
        if answer is not None:
            self._send(site, *answer)
            return
        match = re.fullmatch(r"bytes=(\d+)-(\d*)", wanted or "")
        if match is None or not site.can_resume:
            self._send(site, 200, headers, body, site.piece)
            return
        first = int(match[1])
        if first >= len(body):
            self._send(site, 416, headers | {"Content-Range": f"bytes */{len(body)}"}, b"")
            return
        last = min(int(match[2] or len(body) - 1), len(body) - 1)
        headers["Content-Range"] = f"bytes {first}-{last}/{len(body)}"
        self._send(site, 206, headers, body[first : last + 1], site.piece)

    def _send(
        self, site: Site, status: int, headers: Any, body: bytes, piece: int = 0
    ) -> None:
        self.send_response(status)
        for name, value in headers.items():
            if value is not None:
                self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if piece and len(body) > piece:
            body = body[:piece]
            self.close_connection = True
        with site.lock:
            site.sent += len(body)
        self.wfile.write(body)


@pytest.fixture
def site() -> Iterator[Site]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.daemon_threads = True
    value = Site()
    value.url = f"http://127.0.0.1:{server.server_address[1]}/data.bin"
    server.site = value  # type: ignore[attr-defined]
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    yield value
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True)
def russian() -> Iterator[None]:
    before = active_language()
    set_language("ru")
    yield
    set_language(before)


def open_manager(folder: Path, threads: int = 4, **changes: Any) -> DownloadManager:
    values: dict[str, Any] = {
        "threads": threads,
        "min_split_size_bytes": 256 * 1024,
        "segment_stagger_delay_sec": 0.0,
        "max_retries": 4,
        "base_retry_delay_sec": 0.02,
        "max_retry_delay_sec": 0.05,
        "min_disk_space_mb": 1,
        "allow_private_ips": True,
    }
    manager = DownloadManager(
        base_data_dir=folder / "data", config=CoreConfig(**(values | changes))
    )
    manager.apply_settings(
        dataclasses.replace(manager.settings, threads=threads, files_dir=folder / "files")
    )
    return manager


@pytest.fixture
def manager(tmp_path: Path) -> Iterator[DownloadManager]:
    with open_manager(tmp_path) as value:
        yield value


def download(
    manager: DownloadManager,
    url: str,
    seen: list[ProgressSnapshot] | None = None,
    **options: Any,
) -> DownloadTask:
    callback = seen.append if seen is not None else None
    return asyncio.run(manager.download_single(url, progress_callback=callback, **options))


def content_of(task: DownloadTask) -> bytes:
    assert task.status == TaskStatus.COMPLETED, task.error_message
    assert task.target_path is not None
    return task.target_path.read_bytes()


def saved_bytes(manager: DownloadManager) -> int:
    parts = [*manager.paths.staging_dir.rglob("*.dat"), *manager.paths.staging_dir.rglob("*.bin")]
    return sum(path.stat().st_size for path in parts)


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


def interrupted_download(manager: DownloadManager, site: Site) -> DownloadTask:
    """Download about a half of the file, then the server fails."""
    site.piece = 100_000
    site.on_request = lambda number: (500, {}, b"") if number > 5 else None
    task = download(manager, site.url)
    assert task.status == TaskStatus.FAILED
    assert 0 < saved_bytes(manager) < SIZE
    site.on_request = None
    site.piece = site.sent = 0
    return task


def data_files(manager: DownloadManager) -> list[Path]:
    staging = manager.paths.staging_dir
    return sorted([*staging.rglob("*.dat"), *staging.rglob("payload.bin")])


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
        (payload.parent / "manifest.json").unlink()
        done = download(manager, site.url, task_id=task.task_id)
    assert content_of(done) == OLD

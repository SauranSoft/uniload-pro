"""A server with one file for tests, and downloads from it that go wrong."""

from __future__ import annotations

import asyncio
import dataclasses
import errno
import random
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from uniload_core import storage
from uniload_core.config import CoreConfig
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
        self.stall_after = 0  # Bytes of a reply before nothing more comes; 0: never
        self.on_request: Callable[[int], Answer | None] | None = None
        self.is_down = False  # Connections are closed without an answer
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
            if site.is_down:
                self.close_connection = True
                return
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
        stall_after = site.stall_after
        if stall_after and len(body) > stall_after:
            self.wfile.write(body[:stall_after])
            self.close_connection = True
            time.sleep(4)
            return
        with site.lock:
            site.sent += len(body)
        self.wfile.write(body)


@contextmanager
def running_site() -> Iterator[Site]:
    """Serve one file on this computer."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.daemon_threads = True
    site = Site()
    site.url = f"http://127.0.0.1:{server.server_address[1]}/data.bin"
    server.site = site  # type: ignore[attr-defined]
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    try:
        yield site
    finally:
        server.shutdown()
        server.server_close()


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


def busy_error() -> OSError:
    """What Windows answers while another program has the file open."""
    error = PermissionError(errno.EACCES, "The process cannot access the file")
    error.winerror = 32  # type: ignore[attr-defined]
    return error


def refusal(number: int = errno.EACCES) -> OSError:
    """What Windows answers if a folder takes no files, for example on a protected disk."""
    error = OSError(number, "The media is write protected")
    # Without this number the file could be open in another program, which is worth waiting for
    error.winerror = 19  # type: ignore[attr-defined]
    return error


class Folder:
    """The folder of the user; a test decides what it answers when a file is moved there."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.answers: list[OSError] = []
        self.tries = 0
        rename = storage._rename_no_clobber

        def answer(source: Path, target: Path) -> Path:
            self.tries += 1
            if self.answers:
                raise self.answers.pop(0)
            return rename(source, target)

        monkeypatch.setattr(storage, "_rename_no_clobber", answer)
        monkeypatch.setattr(storage, "_BUSY_POLL_SEC", 0.01, raising=False)


def files_of(manager: DownloadManager) -> list[Path]:
    files_dir = manager.paths.files_dir
    assert files_dir is not None
    return sorted(path for path in files_dir.rglob("*") if path.is_file())


def not_moved(manager: DownloadManager, site: Site, folder: Folder) -> DownloadTask:
    """Download the whole file, which the folder then refuses."""
    folder.answers = [refusal()]
    task = download(manager, site.url)
    assert task.status == TaskStatus.FAILED
    assert not files_of(manager)
    site.sent, site.paths, site.ranges = 0, [], []
    return task


def wait_until(ready: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 10
    while not ready():
        assert time.monotonic() < deadline
        time.sleep(0.02)


@contextmanager
def history_is_held(history: DownloadManager | Path) -> Iterator[None]:
    """Another program is in the middle of changing the file of the history."""
    path = history if isinstance(history, Path) else history.paths.db_path
    with closing(sqlite3.connect(path, isolation_level=None)) as other:
        other.execute("BEGIN IMMEDIATE")
        yield
        other.execute("ROLLBACK")

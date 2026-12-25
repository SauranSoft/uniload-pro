"""Waiting for the internet, and patience with servers that stumble (В1, В10, С3)."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from curl_cffi.curl import CurlError

from tests.file_site import OLD, Site, content_of, download, open_manager, running_site
from uniload_core.config import CoreConfig
from uniload_core.engines import DownloadController, ProgressThrottler, connection
from uniload_core.engines.base import EngineCancelledError
from uniload_core.i18n import tr
from uniload_core.inspector import RefusedError
from uniload_core.manager import DownloadManager
from uniload_core.models import ProgressSnapshot, TaskStatus
from uniload_core.ytdlp_guard import SSRFConnectionBlocked

Outage = Callable[..., list[bool]]


@pytest.fixture
def site() -> Iterator[Site]:
    with running_site() as running:
        yield running


@pytest.fixture
def manager(tmp_path: Path) -> Iterator[DownloadManager]:
    with open_manager(tmp_path) as opened:
        yield opened


@pytest.fixture
def outage(site: Site, monkeypatch: pytest.MonkeyPatch) -> Outage:
    """Take the internet away until the program has asked for it that often.

    It is lost when a reply breaks off, or at once with is_down.
    """

    def begin(checks: int = 12, *, is_down: bool = False) -> list[bool]:
        answers: list[bool] = []

        def is_online() -> bool:
            answers.append(len(answers) >= checks)
            site.is_down = not answers[-1]
            if answers[-1]:
                site.piece = 0
            return answers[-1]

        site.is_down = is_down
        monkeypatch.setattr(connection, "is_online", is_online)
        monkeypatch.setattr(connection, "_MAX_PAUSE_SEC", 0.05)
        return answers

    return begin


def _notices(seen: list[ProgressSnapshot]) -> list[str]:
    return [snapshot.notice for snapshot in seen if snapshot.notice]


@pytest.mark.parametrize("can_resume", [True, False])
@pytest.mark.parametrize("threads", [1, 4])
def test_a_file_waits_for_the_internet_however_long(
    tmp_path: Path, site: Site, outage: Outage, can_resume: bool, threads: int
) -> None:
    site.can_resume = can_resume
    site.piece = 100_000
    seen: list[ProgressSnapshot] = []
    outage()
    with open_manager(tmp_path, threads=threads) as manager:
        task = download(manager, site.url, seen)
    assert content_of(task) == OLD
    assert _notices(seen) == [tr("core.progress.offline")]
    offline = [snapshot for snapshot in seen if snapshot.is_offline]
    assert all(snapshot.status is TaskStatus.DOWNLOADING for snapshot in offline)
    assert all(snapshot.speed_bps == 0 for snapshot in offline)


def test_a_list_waits_together_with_its_link(
    manager: DownloadManager, site: Site, outage: Outage
) -> None:
    seen: list[ProgressSnapshot] = []
    answers = outage(is_down=True)
    urls = [f"{site.url}?{number}" for number in range(3)]
    summary = asyncio.run(manager.download_batch(urls, progress_callback=seen.append))
    assert summary.failed == 0
    assert summary.success + summary.skipped == 3
    assert len(answers) > 12
    assert _notices(seen) == [tr("core.progress.offline")]


def test_a_dead_site_does_not_stop_a_list(manager: DownloadManager, site: Site) -> None:
    """The internet is there, so waiting would never end."""
    dead = "http://127.0.0.1:9/dead.bin"
    summary = asyncio.run(manager.download_batch([dead, site.url]))
    assert (summary.failed, summary.success) == (1, 1)


def test_cancel_ends_the_waiting(
    manager: DownloadManager, site: Site, outage: Outage, monkeypatch: pytest.MonkeyPatch
) -> None:
    outage(checks=10**9, is_down=True)
    monkeypatch.setattr(connection, "_FIRST_PAUSE_SEC", 60.0)
    controller = DownloadController()
    seen: list[ProgressSnapshot] = []

    def watch(snapshot: ProgressSnapshot) -> None:
        seen.append(snapshot)
        if snapshot.is_offline:
            threading.Timer(0.1, controller.request_cancel).start()

    started = time.monotonic()
    task = asyncio.run(
        manager.download_single(site.url, controller=controller, progress_callback=watch)
    )
    assert task.status is TaskStatus.CANCELLED
    assert time.monotonic() - started < 5


def test_a_site_is_asked_again_if_the_check_itself_is_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(connection, "is_online", lambda: False)
    monkeypatch.setattr(connection, "_TRY_ANYWAY_SEC", 0.1)
    told: list[int] = []
    error = CurlError("reset", 56)
    controller = DownloadController()
    assert connection.wait_for_internet(error, controller, lambda: told.append(1))
    assert told == [1]
    controller.request_cancel()
    assert not connection.wait_for_internet(error, controller, lambda: told.append(1))


@pytest.mark.parametrize("status", [429, 500, 503])
def test_the_check_of_a_link_is_repeated(
    manager: DownloadManager, site: Site, status: int
) -> None:
    site.on_request = lambda number: (status, {}, b"") if number < 2 else None
    assert content_of(download(manager, site.url)) == OLD


def test_the_check_of_a_link_survives_a_reset(manager: DownloadManager, site: Site) -> None:
    site.is_down = True
    threading.Timer(0.03, setattr, (site, "is_down", False)).start()
    assert content_of(download(manager, site.url)) == OLD


def test_the_check_of_a_link_ends_at_last(manager: DownloadManager, site: Site) -> None:
    site.on_request = lambda _number: (503, {}, b"")
    task = download(manager, site.url)
    assert task.error_message == tr("core.inspect.http_rejected", status=503)
    assert len(site.ranges) == 4


def test_a_missing_file_is_not_asked_for_again(manager: DownloadManager, site: Site) -> None:
    site.on_request = lambda _number: (404, {}, b"")
    task = download(manager, site.url)
    assert task.status is TaskStatus.FAILED
    assert len(site.ranges) == 1


def test_a_server_tells_when_to_come_back() -> None:
    assert connection.pause_before_next_check(RefusedError(429, "7"), 1, CoreConfig()) == 7.0
    assert connection.pause_before_next_check(RefusedError(404, "7"), 1, CoreConfig()) is None


def test_a_blocked_address_is_not_a_missing_connection() -> None:
    assert not connection.is_network_error(SSRFConnectionBlocked("blocked"))
    assert connection.is_network_error(ConnectionResetError("reset"))
    assert not connection.is_network_error(CurlError("certificate", 60))


@pytest.mark.parametrize(
    ("windows", "other", "expected"),
    [
        (b"Microsoft Connect Test", None, True),
        (b"<html>log in</html>", None, False),
        (None, b"", True),
        (None, None, False),
    ],
)
def test_how_the_internet_is_recognised(
    monkeypatch: pytest.MonkeyPatch, windows: bytes | None, other: bytes | None, expected: bool
) -> None:
    def get(url: str, **_options: Any) -> Any:
        content = windows if "msftconnecttest" in url else other
        if content is None:
            raise CurlError("no connection", 7)
        return type("Reply", (), {"content": content})

    monkeypatch.undo()
    monkeypatch.setattr(connection.curl_cffi, "get", get)
    monkeypatch.setattr(connection, "_last", connection._LastAnswer())
    assert connection.is_online() is expected


def test_the_speed_falls_to_zero_when_nothing_comes(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    throttler = ProgressThrottler(None, DownloadController())
    size = 0
    for _ in range(30):
        clock[0] += 1
        size += 1000
        speed = throttler.compute_metrics(size, 10**6)[1]
    assert speed == pytest.approx(1000)
    for _ in range(11):
        clock[0] += 1
        _, speed, eta = throttler.compute_metrics(size, 10**6)
    assert (speed, eta) == (0, None)


def test_silence_is_shown_and_ends_soon(tmp_path: Path, site: Site) -> None:
    """The server sends the beginning of the file and then nothing."""
    seen: list[ProgressSnapshot] = []

    def stall(number: int) -> None:
        if number == 1:
            site.stall_after = 300_000
        else:
            site.stall_after = 0

    site.on_request = stall  # type: ignore[assignment]
    with open_manager(
        tmp_path, threads=1, connect_timeout_sec=1.0, stall_timeout_sec=3.0
    ) as manager:
        started = time.monotonic()
        task = download(manager, site.url, seen)
    assert content_of(task) == OLD
    assert 2 < time.monotonic() - started < 12
    assert len([s for s in seen if s.downloaded_bytes == 300_000]) >= 2


def test_cancel_while_waiting_raises() -> None:
    controller = DownloadController()
    threading.Timer(0.05, controller.request_cancel).start()
    with pytest.MonkeyPatch.context() as patch, pytest.raises(EngineCancelledError):
        patch.setattr(connection, "is_online", lambda: False)
        connection.wait_for_internet(None, controller, lambda: None)

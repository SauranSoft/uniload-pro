"""FFmpeg and other parts of the program: their download survives a break and a pause."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from curl_cffi.curl import CurlError
from curl_cffi.requests import Session

from tests.file_site import OLD, Site, running_site
from uniload_core import components
from uniload_core.components import ComponentError, _stream_download_verified
from uniload_core.transfer import TransferCancelledError, TransferMonitor


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> Iterator[Site]:
    monkeypatch.setattr(components, "BASE_RETRY_DELAY_SEC", 0.01)
    with running_site() as running:
        yield running


def _fetch(site: Site, dest: Path, monitor: TransferMonitor | None = None) -> int:
    with Session() as session:
        return _stream_download_verified(
            session,
            site.url,
            dest,
            max_bytes=2 * len(OLD),
            timeout=10,
            max_redirects=3,
            allow_private_ips=True,
            monitor=monitor,
        )


def test_the_download_goes_on_after_a_break(site: Site, tmp_path: Path) -> None:
    site.piece = 300_000
    dest = tmp_path / "ffmpeg.zip"
    assert _fetch(site, dest) == len(OLD)
    assert dest.read_bytes() == OLD
    assert site.ranges == [None, "bytes=300000-", "bytes=600000-", "bytes=900000-"]


def test_a_server_without_ranges_sends_the_file_again(site: Site, tmp_path: Path) -> None:
    site.can_resume, site.piece = False, 300_000

    def whole(number: int) -> None:
        site.piece = 0 if number else 300_000

    site.on_request = whole
    dest = tmp_path / "ffmpeg.zip"
    assert _fetch(site, dest) == len(OLD)
    assert dest.read_bytes() == OLD


def test_a_break_without_an_end_is_an_error(site: Site, tmp_path: Path) -> None:
    def close(number: int) -> None:
        site.is_down = number >= 0

    site.piece, site.on_request = 300_000, close
    with pytest.raises(CurlError):
        _fetch(site, tmp_path / "ffmpeg.zip")
    assert 2 < len(site.ranges) < 20


def test_an_old_file_at_the_place_is_not_continued(site: Site, tmp_path: Path) -> None:
    dest = tmp_path / "ffmpeg.zip"
    dest.write_bytes(b"something else")
    _fetch(site, dest)
    assert dest.read_bytes() == OLD
    assert site.ranges == [None]


def test_a_refusal_after_a_break_is_named(site: Site, tmp_path: Path) -> None:
    site.piece = 300_000
    site.on_request = lambda number: (403, {}, b"") if number else None
    with pytest.raises(ComponentError, match="403"):
        _fetch(site, tmp_path / "ffmpeg.zip")


def test_a_missing_internet_does_not_use_up_the_tries(site: Site, tmp_path: Path) -> None:
    waited: list[BaseException] = []

    def wait(exc: BaseException) -> bool:
        waited.append(exc)
        if len(waited) == 20:
            site.is_down = False
        return True

    def close(number: int) -> None:
        site.is_down = number == 0 or site.is_down

    site.piece, site.on_request = 600_000, close
    dest = tmp_path / "ffmpeg.zip"
    assert _fetch(site, dest, TransferMonitor(wait_for_internet=wait)) == len(OLD)
    assert dest.read_bytes() == OLD
    assert len(waited) == 20


def test_pause_closes_the_connection(site: Site, tmp_path: Path) -> None:
    paused = [False]
    seen: list[int] = []

    def tell(percent: int) -> None:
        seen.append(percent)
        paused[0] = len(seen) == 1

    done: list[int] = []
    monitor = TransferMonitor(on_percent=tell, is_paused=lambda: paused[0])
    dest = tmp_path / "ffmpeg.zip"
    thread = threading.Thread(target=lambda: done.append(_fetch(site, dest, monitor)))
    thread.start()
    time.sleep(0.6)
    size = dest.stat().st_size
    assert 0 < size < len(OLD) and not done
    assert site.ranges == [None]
    paused[0] = False
    thread.join(10)
    assert done == [len(OLD)]
    assert dest.read_bytes() == OLD
    assert site.ranges == [None, f"bytes={size}-"]


def test_cancel_ends_a_pause(site: Site, tmp_path: Path) -> None:
    is_cancelled = [False]
    monitor = TransferMonitor(should_cancel=lambda: is_cancelled[0], is_paused=lambda: True)
    threading.Timer(0.3, lambda: is_cancelled.__setitem__(0, True)).start()
    with pytest.raises(TransferCancelledError):
        _fetch(site, tmp_path / "ffmpeg.zip", monitor)

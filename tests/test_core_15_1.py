"""15.1: compressed replies, prompt cancellation and quiet update checks."""

from __future__ import annotations

import asyncio
import dataclasses
import gzip
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from uniload_core import app_update, i18n
from uniload_core.app_update import AppUpdateError, AppUpdater
from uniload_core.config import APP_VERSION_NUMBER, CoreConfig
from uniload_core.database import TaskDatabase
from uniload_core.engines import DownloadController, EngineCancelledError, MediaEngine
from uniload_core.engines.cancellation import run_detached, until_cancelled
from uniload_core.manager import DownloadManager
from uniload_core.models import (
    DownloadTask,
    EngineKind,
    MediaCategory,
    ProbeResult,
    TaskStatus,
)

TEXT = b"one line that compresses very well 0123456789\n" * 20_000
PACKED = gzip.compress(TEXT)
# Cancel must be over well before any network timeout (20 s and more)
PROMPT_SEC = 4.0


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args: object) -> None:
        return

    def _wait(self) -> None:
        released: threading.Event = self.server.released  # type: ignore[attr-defined]
        released.wait(30)
        self.close_connection = True

    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/silent"):
            self._wait()
            return
        accepts = "gzip" in (self.headers.get("Accept-Encoding") or "")
        packed = self.path.startswith("/always") or (accepts and self.path.startswith("/data"))
        body = PACKED if packed else TEXT
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        if packed:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.path.startswith("/stall") and not self.headers.get("Range"):
            self.wfile.write(body[:1000])
            self.wfile.flush()
            self._wait()
            return
        self.wfile.write(body)


@pytest.fixture
def base_url() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.daemon_threads = True
    server.released = threading.Event()  # type: ignore[attr-defined]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.released.set()  # type: ignore[attr-defined]
    server.shutdown()
    server.server_close()


@pytest.fixture
def manager(tmp_path: Path) -> Iterator[DownloadManager]:
    i18n.set_language("ru")
    config = CoreConfig(allow_private_ips=True, min_disk_space_mb=1, base_retry_delay_sec=0.05)
    with DownloadManager(base_data_dir=tmp_path / "appdata", config=config) as value:
        value.apply_settings(
            dataclasses.replace(
                value.settings,
                video_dir=tmp_path / "video",
                music_dir=tmp_path / "music",
                files_dir=tmp_path / "files",
            )
        )
        yield value


def _cancel_soon(controller: DownloadController) -> None:
    threading.Timer(0.5, controller.request_cancel).start()


# --- Compressed replies -----------------------------------------------------------------


@pytest.mark.parametrize("path", ["/data.json", "/always.json"])
def test_compressed_reply_is_saved_unpacked(
    manager: DownloadManager, base_url: str, path: str
) -> None:
    """/data is compressed only on request, /always even though "identity" was asked for."""
    task = asyncio.run(manager.download_single(base_url + path))
    assert task.status == TaskStatus.COMPLETED, task.error_message
    assert task.target_path is not None and task.target_path.read_bytes() == TEXT
    assert task.total_bytes == len(TEXT)


def test_size_of_a_compressed_reply_is_not_shown_as_file_size(
    manager: DownloadManager, base_url: str
) -> None:
    probe = asyncio.run(manager.inspect_url(base_url + "/always.json"))
    assert probe.total_bytes is None and not probe.supports_ranges
    assert asyncio.run(manager.inspect_url(base_url + "/data.json")).total_bytes == len(TEXT)


# --- Cancel -----------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/silent.bin", "/stall.bin"], ids=["checking", "loading"])
def test_cancel_does_not_wait_for_a_silent_server(
    manager: DownloadManager, base_url: str, path: str
) -> None:
    controller = DownloadController()
    _cancel_soon(controller)
    started = time.monotonic()
    task = asyncio.run(manager.download_single(base_url + path, controller=controller))
    assert time.monotonic() - started < PROMPT_SEC
    assert task.status == TaskStatus.CANCELLED
    stored = manager.db.get_task(task.task_id)
    assert stored is not None and stored.status == TaskStatus.CANCELLED
    assert not any(manager.paths.staging_dir.iterdir())


def _media_probe() -> ProbeResult:
    return ProbeResult(
        source_url="https://example.com/v",
        final_url="https://example.com/v",
        engine=EngineKind.MEDIA,
        category=MediaCategory.VIDEO,
        filename="v.mp4",
        site_key="example.com",
    )


def test_cancelled_video_download_is_left_behind_and_cannot_change_the_result(
    manager: DownloadManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    release, ended = threading.Event(), threading.Event()
    seen: list[object] = []

    def stuck(_self: MediaEngine, task: DownloadTask, *_a: object, **kw: object) -> DownloadTask:
        release.wait(20)
        task.status = TaskStatus.COMPLETED
        progress = kw["progress_callback"]
        assert callable(progress)
        progress("late")
        ended.set()
        return task

    monkeypatch.setattr(MediaEngine, "_download_locked", stuck)
    controller = DownloadController()
    _cancel_soon(controller)
    started = time.monotonic()
    task = asyncio.run(
        manager.download_single(
            "https://example.com/v",
            controller=controller,
            probe=_media_probe(),
            progress_callback=seen.append,
        )
    )
    assert time.monotonic() - started < PROMPT_SEC
    assert task.status == TaskStatus.CANCELLED

    # The next video waits until the one left behind is gone, and can be cancelled meanwhile
    second = DownloadController()
    _cancel_soon(second)
    again = asyncio.run(
        manager.download_single("https://example.com/v", controller=second, probe=_media_probe())
    )
    assert again.status == TaskStatus.CANCELLED

    release.set()
    assert ended.wait(5)
    assert task.status == TaskStatus.CANCELLED
    assert "late" not in seen


def test_until_cancelled_returns_results_and_errors() -> None:
    async def ok() -> int:
        return 7

    async def bad() -> int:
        raise ValueError("boom")

    assert asyncio.run(until_cancelled(ok(), DownloadController())) == 7
    with pytest.raises(ValueError, match="boom"):
        asyncio.run(until_cancelled(bad(), DownloadController()))
    cancelled = DownloadController()
    cancelled.request_cancel()
    with pytest.raises(EngineCancelledError):
        asyncio.run(until_cancelled(run_detached(time.sleep, 10), cancelled))


# --- Program update check ---------------------------------------------------------------


def test_silent_update_site_gives_a_clear_answer(
    base_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    i18n.set_language("ru")
    import uniload_core.components as components  # noqa: PLC0415

    original: Callable[..., int] = components._stream_download_verified  # noqa: SLF001

    def allow_local(*args: object, **kwargs: object) -> int:
        kwargs["allow_private_ips"] = True
        return original(*args, **kwargs)

    monkeypatch.setattr(components, "_stream_download_verified", allow_local)
    updater = AppUpdater(
        site_base=base_url + "/silent", data_dir=tmp_path, check_timeout_sec=1.0
    )
    started = time.monotonic()
    with pytest.raises(AppUpdateError) as failure:
        updater.check()
    assert time.monotonic() - started < 10
    assert str(failure.value) == i18n.tr("core.app_update.no_connection")
    assert not list((tmp_path / "updates").iterdir())


def test_update_site_is_asked_once_a_day(tmp_path: Path) -> None:
    now = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)
    with TaskDatabase(tmp_path / "state.db") as db:
        assert app_update.start_check_due(db, now)
        app_update.remember_check(db, None, now)
        assert not app_update.start_check_due(db, now + timedelta(hours=23))
        assert app_update.start_check_due(db, now + timedelta(hours=24))
        assert app_update.start_check_due(db, now - timedelta(days=3))  # The clock was set back
        assert app_update.known_newer_version(db) is None

        app_update.remember_check(db, "99.0.0", now)
        assert app_update.known_newer_version(db) == "99.0.0"
        app_update.remember_check(db, APP_VERSION_NUMBER, now)
        assert app_update.known_newer_version(db) is None

        db.set_setting("update_last_check", "garbage")
        assert app_update.start_check_due(db, now)

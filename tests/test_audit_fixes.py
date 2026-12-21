"""Regression tests for issues found in the code audit (2026-12-18)."""

from __future__ import annotations

import dataclasses
import http.cookiejar
import logging
import os
import sys
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest
from curl_cffi import CurlOpt
from curl_cffi.requests import AsyncSession

from uniload_core.config import CoreConfig
from uniload_core.database import TaskDatabase
from uniload_core.engines import DownloadController, TurboEngine
from uniload_core.engines.media_engine import apply_context_cookies
from uniload_core.engines.turbo_engine import _parse_retry_after
from uniload_core.inspector import LinkInspector
from uniload_core.manager import DownloadManager
from uniload_core.models import (
    DownloadTask,
    EngineKind,
    MediaCategory,
    ProbeResult,
    TaskStatus,
)
from uniload_core.netpin import apply_resolve_pins
from uniload_core.security import (
    SSRFBlockedError,
    build_resolve_pins,
    sanitize_filename,
    sanitize_url_for_log,
    validate_media_info_urls,
    which_without_cwd,
)
from uniload_core.storage import (
    _SanitizingLogFilter,
    create_staging_dir,
    initialize_app_paths,
    promote_staging_file,
    resolve_unique_target_path,
)

_PAYLOAD = os.urandom(300 * 1024)


class _Handler(BaseHTTPRequestHandler):
    payload: ClassVar[bytes] = _PAYLOAD

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        data = self.payload
        if self.path == "/page.html":
            body = b"<html><body>hello</body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/bad_resume.bin" and self.headers.get("Range"):
            # Broken server: answers any resume with the WHOLE file labelled as 206
            self.send_response(206)
            self.send_header("Content-Range", f"bytes 0-{len(data) - 1}/{len(data)}")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture()
def server() -> Iterator[tuple[str, int]]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}", port
    finally:
        srv.shutdown()
        srv.server_close()


def _lan_config() -> CoreConfig:
    return CoreConfig(
        threads=1,
        max_retries=3,
        base_retry_delay_sec=0.05,
        max_retry_delay_sec=1.0,
        min_disk_space_mb=10,
        allow_private_ips=True,
    )


# --- Filenames ---------------------------------------------------------------------


def test_reserved_device_name_checked_before_first_dot() -> None:
    assert sanitize_filename("CON.tar.gz") == "_CON.tar.gz"
    assert sanitize_filename("nul.txt.bak") == "_nul.txt.bak"
    assert sanitize_filename("COM\u00b9.txt") == "_COM\u00b9.txt"
    assert sanitize_filename("console.txt") == "console.txt"


def test_filename_length_measured_in_utf16_units() -> None:
    name = sanitize_filename("\U0001f600" * 180 + ".mp4")
    assert len(name.encode("utf-16-le")) // 2 <= 180
    assert name.endswith(".mp4")


def test_long_target_dir_shortens_name_under_max_path(tmp_path: Path) -> None:
    # A folder ending exactly at 180 chars leaves ~60 for the name under MAX_PATH
    filler = 180 - len(str(tmp_path.resolve())) - 1
    assert filler > 0
    deep = tmp_path / ("d" * filler)
    deep.mkdir()
    target, _ = resolve_unique_target_path(deep, "x" * 200 + ".zip")
    assert len(str(target)) <= 250
    assert target.suffix == ".zip"


# --- SSRF --------------------------------------------------------------------------


def test_build_resolve_pins_rules() -> None:
    assert build_resolve_pins("http://8.8.8.8/x") == []
    assert build_resolve_pins("http://localhost/x", allow_private_ips=True) == []
    with pytest.raises(SSRFBlockedError):
        build_resolve_pins("http://localhost/x")
    with pytest.raises(SSRFBlockedError):
        build_resolve_pins("http://10.1.2.3/x")


def test_validate_media_info_urls_blocks_private_format_urls() -> None:
    info = {
        "webpage_url": "https://8.8.8.8/watch",
        "formats": [{"url": "http://127.0.0.1:8080/secret.mp4"}],
    }
    with pytest.raises(SSRFBlockedError):
        validate_media_info_urls(info)
    validate_media_info_urls(info, allow_private_ips=True)
    nested = {"entries": [{"requested_formats": [{"url": "http://192.168.0.5/a"}]}]}
    with pytest.raises(SSRFBlockedError):
        validate_media_info_urls(nested)


async def test_resolve_pins_are_honoured_by_curl_session(server: tuple[str, int]) -> None:
    _base, port = server
    async with AsyncSession() as session:
        apply_resolve_pins(session, [f"pinned-host.invalid:{port}:127.0.0.1"])
        apply_resolve_pins(session, [f"other.invalid:{port}:127.0.0.1"])
        resp = await session.get(f"http://pinned-host.invalid:{port}/file.bin", timeout=10)
        assert resp.status_code == 200
        assert resp.content == _PAYLOAD
    assert len(session.curl_options[CurlOpt.RESOLVE]) == 2


def test_which_without_cwd_ignores_current_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    exe = "planted.exe" if sys.platform == "win32" else "planted"
    (tmp_path / exe).write_bytes(b"x")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", "")
    assert which_without_cwd("planted") is None


# --- Logging -----------------------------------------------------------------------


def test_url_path_tokens_redacted_but_filenames_kept() -> None:
    token = "A" * 40
    assert sanitize_url_for_log(f"https://cdn.example.com/dl/{token}/file.zip") == (
        "https://cdn.example.com/dl/<redacted>/file.zip"
    )


def test_log_filter_redacts_tracebacks() -> None:
    try:
        raise RuntimeError("boom https://h.example.com/a?token=SECRET123")
    except RuntimeError:
        record = logging.LogRecord(
            "t", logging.ERROR, __file__, 1, "failed", None, sys.exc_info()
        )
    _SanitizingLogFilter().filter(record)
    rendered = logging.Formatter().format(record)
    assert "SECRET123" not in rendered
    assert "Traceback" in rendered


# --- Storage -----------------------------------------------------------------------


def test_same_size_file_not_skipped_when_verifier_rejects(tmp_path: Path) -> None:
    (tmp_path / "setup.exe").write_bytes(b"12345")
    path, done = resolve_unique_target_path(
        tmp_path, "setup.exe", expected_size=5, verify_existing=lambda _p: False
    )
    assert done is False
    assert path.name == "setup (1).exe"


def test_promote_never_overwrites_existing_target(tmp_path: Path) -> None:
    paths = initialize_app_paths(tmp_path / "appdata")
    staged = create_staging_dir(paths, "t1") / "payload.bin"
    staged.write_bytes(b"new")
    target = tmp_path / "out" / "file.bin"
    target.parent.mkdir()
    target.write_bytes(b"precious")
    final = promote_staging_file(staged, target, "https://example.com/file.bin")
    assert final.name == "file (1).bin"
    assert target.read_bytes() == b"precious"
    assert final.read_bytes() == b"new"


# --- Database / manager ------------------------------------------------------------


def test_reconcile_and_preserved_staging_ids(tmp_path: Path) -> None:
    with TaskDatabase(tmp_path / "s.db") as db:
        stuck = DownloadTask(url="https://e.com/a", status=TaskStatus.DOWNLOADING)
        old = DownloadTask(url="https://e.com/b", status=TaskStatus.FAILED)
        db.upsert_task(stuck)
        db.upsert_task(old)
        stale = (datetime.now(UTC) - timedelta(days=30)).isoformat()
        db._conn.execute("UPDATE tasks SET updated_at=? WHERE task_id=?", (stale, old.task_id))
        db._conn.commit()

        assert db.reconcile_interrupted_tasks() == 1
        fetched = db.get_task(stuck.task_id)
        assert fetched is not None and fetched.status == TaskStatus.FAILED
        assert db.get_active_task_ids() == set()
        assert db.get_preserved_staging_ids(max_age_days=7) == {stuck.task_id}

        db.set_setting("k", "v")
        assert db.get_setting("k") == "v"
        assert db.get_setting("missing", "d") == "d"


def test_manager_startup_reconciles_and_keeps_resumable_staging(tmp_path: Path) -> None:
    data_dir = tmp_path / "appdata"
    paths = initialize_app_paths(data_dir)
    with TaskDatabase(paths.db_path) as db:
        stuck = DownloadTask(url="https://e.com/a", status=TaskStatus.DOWNLOADING)
        db.upsert_task(stuck)
    kept = create_staging_dir(paths, stuck.task_id)
    orphan = create_staging_dir(paths, "no_such_task")

    with DownloadManager(base_data_dir=data_dir) as manager:
        task = manager.db.get_task(stuck.task_id)
        assert task is not None and task.status == TaskStatus.FAILED
        assert kept.exists()
        assert not orphan.exists()


def test_lan_setting_persists_across_restarts(tmp_path: Path) -> None:
    data_dir = tmp_path / "appdata"
    with DownloadManager(base_data_dir=data_dir) as manager:
        assert manager.allow_private_ips is False
        manager.set_allow_private_ips(True)
        assert manager.allow_private_ips is True
    with DownloadManager(base_data_dir=data_dir) as manager:
        assert manager.allow_private_ips is True


async def test_retry_with_task_id_reuses_history_row(
    server: tuple[str, int],
    tmp_path: Path,
) -> None:
    base, _ = server
    with DownloadManager(base_data_dir=tmp_path / "appdata", config=_lan_config()) as manager:
        first = await manager.download_single(f"{base}/file.bin")
        assert first.status == TaskStatus.COMPLETED
        again = await manager.download_single(f"{base}/file.bin", task_id=first.task_id)
        assert again.task_id == first.task_id
        assert len(manager.list_history()) == 1


async def test_html_page_offered_to_ytdlp_even_without_format_fetch(
    server: tuple[str, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base, _ = server
    inspector = LinkInspector(config=_lan_config())
    calls: list[str] = []

    async def _fake_fallback(url: str, context: object, *, requested_mode: str) -> None:
        del context, requested_mode
        calls.append(url)
        return None

    monkeypatch.setattr(inspector, "_try_probe_media_fallback", _fake_fallback)
    result = await inspector.inspect(f"{base}/page.html", fetch_media_formats=False)
    assert calls, "yt-dlp fallback must be attempted for HTML pages"
    assert result.engine == EngineKind.TURBO


# --- Engines -----------------------------------------------------------------------


def test_retry_after_accepts_http_date() -> None:
    future = format_datetime(datetime.now(UTC) + timedelta(seconds=10), usegmt=True)
    assert 5.0 <= _parse_retry_after(future, 2.0, 30.0) <= 11.0
    assert _parse_retry_after("3", 2.0, 30.0) == 3.0
    assert _parse_retry_after("garbage", 2.0, 30.0) == 2.0


async def test_single_stream_rejects_misaligned_resume(
    server: tuple[str, int],
    tmp_path: Path,
) -> None:
    base, _ = server
    cfg = _lan_config()
    paths = dataclasses.replace(
        initialize_app_paths(tmp_path / "appdata"),
        downloads_dir=tmp_path / "dl",
    )
    engine = TurboEngine(paths, config=cfg)
    url = f"{base}/bad_resume.bin"
    task = DownloadTask(url=url)
    # Simulate a leftover partial file from an interrupted run
    staging = create_staging_dir(paths, task.task_id)
    (staging / "payload.bin").write_bytes(_PAYLOAD[:1000])
    probe = ProbeResult(
        source_url=url,
        final_url=url,
        engine=EngineKind.TURBO,
        category=MediaCategory.FILE,
        filename="bad_resume.bin",
        site_key="local",
        total_bytes=len(_PAYLOAD),
        supports_ranges=True,
        requires_single_thread=True,
    )
    result = await engine.download(task, probe, DownloadController())
    assert result.status == TaskStatus.COMPLETED
    assert result.target_path is not None
    assert result.target_path.read_bytes() == _PAYLOAD


def test_context_cookies_scoped_to_site() -> None:
    jar = http.cookiejar.CookieJar()
    assert apply_context_cookies(jar, "https://www.example.com/v", {"sid": "1"}) == 1
    (cookie,) = list(jar)
    assert cookie.domain == ".example.com"
    assert cookie.name == "sid"

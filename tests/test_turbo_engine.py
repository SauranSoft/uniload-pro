"""End-to-end integration tests for TurboEngine against a local HTTP test server."""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import os
import re
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest

from uniload_core.config import CoreConfig
from uniload_core.engines import DownloadController, TurboEngine
from uniload_core.engines.staging import StagingFolder
from uniload_core.i18n import tr
from uniload_core.inspector import LinkInspector
from uniload_core.manager import DownloadManager
from uniload_core.models import DownloadTask, MediaCategory, TaskStatus
from uniload_core.settings import AppSettings
from uniload_core.storage import AppPaths, initialize_app_paths

_RANGE_RE = re.compile(r"^bytes=(\d+)-(\d*)$")


class _ScenarioHandler(BaseHTTPRequestHandler):
    """Configurable local HTTP handler simulating tricky real-world servers."""

    payload: ClassVar[bytes] = b""
    rate_limit_hits: ClassVar[int] = 0
    short_hits: ClassVar[int] = 0
    lock: ClassVar[threading.Lock] = threading.Lock()

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        data = self.payload
        digest_b64 = base64.b64encode(hashlib.sha256(data).digest()).decode("ascii")

        if self.path == "/notfound.bin":
            self.send_response(404)
            self.end_headers()
            return

        if self.path == "/ratelimit.bin":
            with self.lock:
                if _ScenarioHandler.rate_limit_hits == 0:
                    _ScenarioHandler.rate_limit_hits += 1
                    self.send_response(429)
                    self.send_header("Retry-After", "1")
                    self.end_headers()
                    return
            self._send_full_200(data, content_type="application/octet-stream")
            return

        if self.path == "/ignore_range.bin":
            # B1 regression: claims Accept-Ranges: bytes, but always responds 200 OK
            self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Type", "application/octet-stream")
            self.end_headers()
            self.wfile.write(data)
            return

        if self.path == "/no_length.bin":
            # B2 regression: omits Content-Length completely
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)
            return

        if self.path.startswith("/short"):
            # Announces twice as much as there is
            _ScenarioHandler.short_hits += 1
            self.send_response(200)
            if self.path == "/short_ranges.bin":
                self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(2 * len(data)))
            self.send_header("Content-Type", "application/octet-stream")
            self.end_headers()
            self.wfile.write(data)
            self.close_connection = True
            return

        if self.path == "/bad_length.bin":
            self.send_response(200)
            self.send_header("Content-Length", "abc")
            self.end_headers()
            self.wfile.write(data)
            return

        if self.path == "/slow_cancel.bin":
            # B5 regression: slow stream cancelled mid-transfer
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Type", "application/octet-stream")
            self.end_headers()
            step = 16 * 1024
            for offset in range(0, len(data), step):
                try:
                    self.wfile.write(data[offset : offset + step])
                    self.wfile.flush()
                except OSError:
                    return
                time.sleep(0.05)
            return

        if self.path in {"/multi.bin", "/song.mp3", "/video.mp4"}:
            ctype = {
                "/song.mp3": "audio/mpeg",
                "/video.mp4": "video/mp4",
            }.get(self.path, "application/octet-stream")
            range_header = self.headers.get("Range")
            if range_header:
                match = _RANGE_RE.match(range_header.strip())
                if match:
                    start = int(match.group(1))
                    end = int(match.group(2)) if match.group(2) else len(data) - 1
                    end = min(end, len(data) - 1)
                    if start <= end < len(data):
                        body = data[start : end + 1]
                        self.send_response(206)
                        self.send_header("Accept-Ranges", "bytes")
                        self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
                        self.send_header("Content-Length", str(len(body)))
                        self.send_header("Content-Type", ctype)
                        self.send_header("ETag", '"v1-test-etag"')
                        self.send_header("Repr-Digest", f"sha-256=:{digest_b64}:")
                        self.end_headers()
                        self.wfile.write(body)
                        return
            self._send_full_200(data, content_type=ctype, repr_digest=digest_b64)
            return

        self.send_response(404)
        self.end_headers()

    def _send_full_200(
        self,
        data: bytes,
        *,
        content_type: str,
        repr_digest: str | None = None,
    ) -> None:
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Type", content_type)
        if repr_digest:
            self.send_header("Repr-Digest", f"sha-256=:{repr_digest}:")
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture()
def http_server() -> Iterator[tuple[str, bytes]]:
    payload = os.urandom(1024 * 1024)  # 1 MiB deterministic random test payload
    _ScenarioHandler.payload = payload
    _ScenarioHandler.rate_limit_hits = 0
    _ScenarioHandler.short_hits = 0

    server = ThreadingHTTPServer(("127.0.0.1", 0), _ScenarioHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}", payload
    finally:
        server.shutdown()
        server.server_close()


def _make_isolated_paths(tmp_path: Path) -> AppPaths:
    base = initialize_app_paths(tmp_path / "appdata")
    videos = tmp_path / "ExplorerVideos"
    music = tmp_path / "ExplorerMusic"
    downloads = tmp_path / "ExplorerDownloads"
    for folder in (videos, music, downloads):
        folder.mkdir(parents=True, exist_ok=True)
    return AppPaths(
        data_dir=base.data_dir,
        logs_dir=base.logs_dir,
        staging_dir=base.staging_dir,
        bin_dir=base.bin_dir,
        db_path=base.db_path,
        videos_dir=videos,
        music_dir=music,
        downloads_dir=downloads,
    )


def _test_config() -> CoreConfig:
    return CoreConfig(
        threads=4,
        min_split_size_bytes=256 * 1024,
        segment_stagger_delay_sec=0.01,
        chunk_size_bytes=64 * 1024,
        max_retries=3,
        base_retry_delay_sec=0.05,
        max_retry_delay_sec=2.0,
        min_disk_space_mb=10,
        allow_private_ips=True,
    )


async def test_turbo_multipart_with_sha256_verification(
    http_server: tuple[str, bytes],
    tmp_path: Path,
) -> None:
    base_url, payload = http_server
    cfg = _test_config()
    paths = _make_isolated_paths(tmp_path)
    inspector = LinkInspector(config=cfg)
    engine = TurboEngine(paths, config=cfg)

    url = f"{base_url}/multi.bin"
    probe = await inspector.inspect(url)
    assert probe.supports_ranges is True
    assert probe.total_bytes == len(payload)
    assert probe.server_checksum_algo == "sha256"

    task = DownloadTask(url=url)
    result = await engine.download(task, probe, DownloadController())

    assert result.status == TaskStatus.COMPLETED
    assert result.target_path is not None and result.target_path.is_file()
    assert result.target_path.read_bytes() == payload
    assert result.sha256 == hashlib.sha256(payload).hexdigest()
    assert list(paths.staging_dir.iterdir()) == []


async def test_turbo_server_ignoring_range_never_corrupts_file(
    http_server: tuple[str, bytes],
    tmp_path: Path,
) -> None:
    base_url, payload = http_server
    cfg = _test_config()
    paths = _make_isolated_paths(tmp_path)
    inspector = LinkInspector(config=cfg)
    engine = TurboEngine(paths, config=cfg)

    url = f"{base_url}/ignore_range.bin"
    probe = await inspector.inspect(url)
    assert probe.supports_ranges is False

    task = DownloadTask(url=url)
    result = await engine.download(task, probe, DownloadController())

    assert result.status == TaskStatus.COMPLETED
    assert result.target_path is not None
    assert result.target_path.stat().st_size == len(payload)
    assert result.target_path.read_bytes() == payload


async def test_turbo_missing_content_length_downloads_cleanly(
    http_server: tuple[str, bytes],
    tmp_path: Path,
) -> None:
    base_url, payload = http_server
    cfg = _test_config()
    paths = _make_isolated_paths(tmp_path)
    inspector = LinkInspector(config=cfg)
    engine = TurboEngine(paths, config=cfg)

    url = f"{base_url}/no_length.bin"
    probe = await inspector.inspect(url)
    assert probe.total_bytes is None

    task = DownloadTask(url=url)
    result = await engine.download(task, probe, DownloadController())

    assert result.status == TaskStatus.COMPLETED
    assert result.target_path is not None
    assert result.target_path.read_bytes() == payload


async def test_turbo_routes_audio_to_music_and_video_to_videos(
    http_server: tuple[str, bytes],
    tmp_path: Path,
) -> None:
    base_url, payload = http_server
    cfg = _test_config()
    paths = _make_isolated_paths(tmp_path)
    inspector = LinkInspector(config=cfg)
    engine = TurboEngine(paths, config=cfg)

    audio_probe = await inspector.inspect(f"{base_url}/song.mp3")
    assert audio_probe.category == MediaCategory.AUDIO
    audio_task = await engine.download(
        DownloadTask(url=audio_probe.source_url),
        audio_probe,
        DownloadController(),
    )
    assert audio_task.target_path is not None
    assert audio_task.target_path.resolve().is_relative_to(paths.music_dir.resolve())
    assert audio_task.target_path.read_bytes() == payload

    video_probe = await inspector.inspect(f"{base_url}/video.mp4")
    assert video_probe.category == MediaCategory.VIDEO
    video_task = await engine.download(
        DownloadTask(url=video_probe.source_url),
        video_probe,
        DownloadController(),
    )
    assert video_task.target_path is not None
    assert video_task.target_path.resolve().is_relative_to(paths.videos_dir.resolve())
    assert video_task.target_path.read_bytes() == payload


async def test_turbo_cancel_stops_active_download_and_wipes_staging(
    http_server: tuple[str, bytes],
    tmp_path: Path,
) -> None:
    base_url, _ = http_server
    cfg = _test_config()
    paths = _make_isolated_paths(tmp_path)
    inspector = LinkInspector(config=cfg)
    engine = TurboEngine(paths, config=cfg)

    url = f"{base_url}/slow_cancel.bin"
    probe = await inspector.inspect(url)
    controller = DownloadController()

    def _cancel_on_progress(_snap: object) -> None:
        controller.request_cancel(wipe=True)

    task = DownloadTask(url=url)
    with pytest.raises(Exception) as exc_info:
        await engine.download(task, probe, controller, progress_callback=_cancel_on_progress)

    assert "отменена" in str(exc_info.value).lower()
    assert task.status == TaskStatus.CANCELLED
    assert list(paths.staging_dir.iterdir()) == []


async def test_turbo_recovers_from_429_rate_limit(
    http_server: tuple[str, bytes],
    tmp_path: Path,
) -> None:
    base_url, payload = http_server
    cfg = _test_config()
    paths = _make_isolated_paths(tmp_path)
    engine = TurboEngine(paths, config=cfg)

    # First probe hits 429; inspect after or build direct probe to exercise engine retry
    inspector = LinkInspector(config=cfg)
    url = f"{base_url}/ratelimit.bin"
    probe = await inspector.inspect(f"{base_url}/ignore_range.bin")
    probe.source_url = url
    probe.final_url = url
    probe.filename = "ratelimit.bin"

    result = await engine.download(DownloadTask(url=url), probe, DownloadController())
    assert result.status == TaskStatus.COMPLETED
    assert result.target_path is not None
    assert result.target_path.read_bytes() == payload


def _seed_staging(paths: AppPaths, task: DownloadTask, files: dict[str, bytes]) -> Path:
    staging = paths.staging_dir / task.task_id
    staging.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (staging / name).write_bytes(data)
    return staging


async def test_resume_after_thread_count_change_never_corrupts_file(
    http_server: tuple[str, bytes],
    tmp_path: Path,
) -> None:
    """Parts cut for 2 segments must not be reused at 4-segment offsets (14.0 setting)."""
    base_url, payload = http_server
    cfg = _test_config()  # 4 threads, 256 KiB split -> 4 segments for 1 MiB
    paths = _make_isolated_paths(tmp_path)
    url = f"{base_url}/multi.bin"
    probe = await LinkInspector(config=cfg).inspect(url)

    half = len(payload) // 2
    task = DownloadTask(url=url)
    # Valid data for segment 1 of a 2-segment layout (starts at the middle of the file)
    staging = _seed_staging(
        paths,
        task,
        {
            "part_01.dat": payload[half : half + 100_000],
            "layout.json": b'{"segments": 2}',
        },
    )

    result = await TurboEngine(paths, config=cfg).download(task, probe, DownloadController())

    assert result.status == TaskStatus.COMPLETED
    assert result.target_path is not None
    assert result.target_path.read_bytes() == payload
    assert not staging.exists()


@pytest.mark.parametrize("threads", [4, 2])
async def test_parts_from_releases_before_14_resume_or_reset_safely(
    http_server: tuple[str, bytes],
    tmp_path: Path,
    threads: int,
) -> None:
    """Staging without layout.json was written with 8 threads; reuse it only if it matches."""
    base_url, payload = http_server
    cfg = dataclasses.replace(_test_config(), threads=threads)
    paths = _make_isolated_paths(tmp_path)
    url = f"{base_url}/multi.bin"
    probe = await LinkInspector(config=cfg).inspect(url)

    quarter = len(payload) // 4  # legacy layout here: min(8, 1 MiB // 256 KiB) = 4 parts
    task = DownloadTask(url=url)
    _seed_staging(
        paths,
        task,
        {
            "part_00.dat": payload[:50_000],
            "part_01.dat": payload[quarter : quarter + 50_000],
        },
    )

    result = await TurboEngine(paths, config=cfg).download(task, probe, DownloadController())

    assert result.status == TaskStatus.COMPLETED
    assert result.target_path is not None
    assert result.target_path.read_bytes() == payload


def test_segment_layout_keeps_matching_parts_and_drops_others(tmp_path: Path) -> None:
    staging = tmp_path / "stage"
    staging.mkdir()
    (staging / "part_00.dat").write_bytes(b"abc")
    (staging / "layout.json").write_text('{"segments": 4}', encoding="utf-8")

    StagingFolder(staging).use_layout(4)
    assert (staging / "part_00.dat").read_bytes() == b"abc"

    StagingFolder(staging).use_layout(16)
    assert not (staging / "part_00.dat").exists()
    assert (staging / "layout.json").read_text(encoding="utf-8") == '{"segments": 16}'


@pytest.mark.parametrize("name", ["short.bin", "short_ranges.bin"])
async def test_a_file_that_is_short_on_the_server_is_given_up_soon(
    http_server: tuple[str, bytes], tmp_path: Path, name: str
) -> None:
    base_url, payload = http_server
    # As many attempts as in the program, so that only the repeated end can stop it early
    config = dataclasses.replace(_test_config(), threads=1, max_retries=5)
    with DownloadManager(base_data_dir=tmp_path, config=config) as manager:
        manager.apply_settings(AppSettings(threads=1, files_dir=tmp_path / "files"))
        task = await manager.download_single(f"{base_url}/{name}")
    assert task.status is TaskStatus.FAILED
    message = tr("core.turbo.short_file", actual=len(payload), expected=2 * len(payload))
    assert message in (task.error_message or "")
    assert _ScenarioHandler.short_hits <= 5  # One of them checks the link


async def test_a_faulty_length_is_explained(
    http_server: tuple[str, bytes], tmp_path: Path
) -> None:
    base_url, _payload = http_server
    with DownloadManager(base_data_dir=tmp_path, config=_test_config()) as manager:
        task = await manager.download_single(f"{base_url}/bad_length.bin")
    assert task.status is TaskStatus.FAILED
    assert tr("net.bad_reply") in (task.error_message or "")

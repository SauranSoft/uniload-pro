"""15.2: playlists with gaps, patient retries, history recovery, extensions, error texts."""

from __future__ import annotations

import asyncio
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from curl_cffi.requests.exceptions import RequestException
from yt_dlp.downloader.common import FileDownloader
from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.networking.exceptions import TransportError
from yt_dlp.utils import ExtractorError

from uniload_core import ytdlp_guard
from uniload_core.app_update import is_newer
from uniload_core.config import CoreConfig
from uniload_core.database import DatabaseRecovery, TaskDatabase
from uniload_core.engines import DownloadController, EngineError, MediaEngine
from uniload_core.engines.base import ProgressThrottler
from uniload_core.error_text import describe_error, describe_media_error, error_chain
from uniload_core.i18n import active_language, set_language, tr
from uniload_core.inspector import _derive_filename, _media_site_key
from uniload_core.manager import DownloadManager, load_urls_from_text_file
from uniload_core.models import (
    DownloadTask,
    EngineKind,
    MediaCategory,
    ProbeResult,
    ProgressSnapshot,
    TaskStatus,
)
from uniload_core.security import (
    SSRFBlockedError,
    sanitize_filename,
    sanitize_log_text,
    validate_url,
)
from uniload_core.settings import AppSettings
from uniload_core.storage import initialize_app_paths

BODY = bytes(range(256)) * 4096  # 1 MiB
PIECE = 100_000


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args: object) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        self.server.requests += 1  # type: ignore[attr-defined]
        if self.path.startswith("/moved"):
            port = self.server.server_address[1]
            self.send_response(302)
            self.send_header("Location", f"http://localhost:{port}/whole.bin")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        start, end = 0, len(BODY) - 1
        wanted = self.headers.get("Range")
        ranged = wanted is not None and not self.path.startswith("/plain")
        if wanted is not None and ranged:
            first, _, last = wanted.removeprefix("bytes=").partition("-")
            start, end = int(first), int(last or end)
        self.send_response(206 if ranged else 200)
        if ranged:
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(BODY)}")
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        part = BODY[start : end + 1]
        if not self.path.startswith("/whole") and len(part) > PIECE:
            part = part[:PIECE]  # The connection breaks long before the end
            self.close_connection = True
        self.wfile.write(part)


@pytest.fixture
def server() -> Iterator[ThreadingHTTPServer]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    httpd.daemon_threads = True
    httpd.requests = 0  # type: ignore[attr-defined]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def russian() -> Iterator[None]:
    before = active_language()
    set_language("ru")
    yield
    set_language(before)


def _config(**changes: Any) -> CoreConfig:
    values: dict[str, Any] = {
        "allow_private_ips": True,
        "max_retries": 3,
        "base_retry_delay_sec": 0.01,
        "max_retry_delay_sec": 0.02,
        "segment_stagger_delay_sec": 0.0,
        "min_disk_space_mb": 1,
    }
    return CoreConfig(**(values | changes))


def _address(httpd: ThreadingHTTPServer) -> str:
    return f"http://127.0.0.1:{httpd.server_address[1]}"


# --- Retries ---------------------------------------------------------------------------


@pytest.mark.parametrize("threads", [1, 2])
def test_a_weak_connection_that_moves_forward_reaches_the_end(
    tmp_path: Path, server: ThreadingHTTPServer, threads: int
) -> None:
    config = _config(threads=threads, min_split_size_bytes=256 * 1024)
    with DownloadManager(base_data_dir=tmp_path, config=config) as manager:
        manager.apply_settings(AppSettings(threads=threads, files_dir=tmp_path / "files"))
        task = asyncio.run(manager.download_single(f"{_address(server)}/photo"))
    assert task.status == TaskStatus.COMPLETED, task.error_message
    assert task.target_path is not None
    assert task.target_path.read_bytes() == BODY
    assert task.filename == "photo.jpg"
    assert server.requests > config.max_retries + 1  # type: ignore[attr-defined]


def test_folder_is_named_after_the_site_of_the_link(
    tmp_path: Path, server: ThreadingHTTPServer
) -> None:
    with DownloadManager(base_data_dir=tmp_path, config=_config()) as manager:
        manager.apply_settings(AppSettings(threads=1, files_dir=tmp_path / "files"))
        task = asyncio.run(manager.download_single(f"{_address(server)}/moved"))
    assert task.status == TaskStatus.COMPLETED, task.error_message
    assert task.target_path is not None
    assert "localhost" in task.final_url
    assert task.site_key == task.target_path.parent.name == "127.0.0.1"
    assert task.target_path.read_bytes() == BODY


def test_a_server_that_always_starts_over_is_given_up(
    tmp_path: Path, server: ThreadingHTTPServer
) -> None:
    with DownloadManager(base_data_dir=tmp_path, config=_config()) as manager:
        manager.apply_settings(AppSettings(threads=1, files_dir=tmp_path / "files"))
        task = asyncio.run(manager.download_single(f"{_address(server)}/plain"))
    assert task.status == TaskStatus.FAILED
    # The probe, the first try (which did bring data) and three tries without progress
    assert server.requests <= 6  # type: ignore[attr-defined]


def test_speed_counts_only_bytes_of_this_run(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    throttler = ProgressThrottler(None, DownloadController())
    throttler.start_from(900)
    clock[0] += 10
    percent, speed, eta = throttler.compute_metrics(950, 1000)
    assert (percent, speed, eta) == (95, 5.0, 10)

    # The server refused to resume: the file starts from zero, speed is never negative
    assert throttler.compute_metrics(0, 1000)[1] == 0
    clock[0] += 10
    assert throttler.compute_metrics(100, 1000)[1] == 10.0


# --- Playlists -------------------------------------------------------------------------


class _VideoIE(InfoExtractor):  # type: ignore[misc]
    IE_NAME = "gap:video"
    _VALID_URL = r"https?://127\.0\.0\.1:\d+/video/(?P<id>\w+)"

    def _real_extract(self, url: str) -> dict[str, Any]:
        video_id = self._match_id(url)
        if video_id.startswith("private"):
            raise ExtractorError("Private video. Sign in if you were invited", expected=True)
        if video_id.startswith("offline"):
            raise ExtractorError("Unable to download webpage", cause=TransportError("no net"))
        return {
            "id": video_id,
            "title": f"Clip {video_id}",
            "url": url.replace("/video/", "/whole/"),
            "ext": "mp4",
        }


class _ListIE(InfoExtractor):  # type: ignore[misc]
    IE_NAME = "gap:list"
    _VALID_URL = r"https?://127\.0\.0\.1:\d+/list/(?P<id>[\w,]+)"

    def _real_extract(self, url: str) -> dict[str, Any]:
        base, _, names = url.partition("/list/")
        return self.playlist_result(
            [self.url_result(f"{base}/video/{name}", _VideoIE) for name in names.split(",")],
            "pl",
            "My list",
        )


@pytest.fixture
def download_media(
    tmp_path: Path, server: ThreadingHTTPServer, monkeypatch: pytest.MonkeyPatch, russian: None
) -> Callable[[str], DownloadTask]:
    def prepare(ydl: Any, *args: Any, **kwargs: Any) -> None:
        original(ydl, *args, **kwargs)
        ydl._ies = {}
        for extractor in (_VideoIE(), _ListIE()):
            ydl.add_info_extractor(extractor)

    original = ytdlp_guard.GuardedYoutubeDL.__init__
    monkeypatch.setattr(ytdlp_guard.GuardedYoutubeDL, "__init__", prepare)
    tool = tmp_path / "ffmpeg.exe"
    components = SimpleNamespace(
        inspect_status=lambda: SimpleNamespace(
            ffmpeg_path=tool, ffprobe_path=tool, deno_path=None
        )
    )
    engine = MediaEngine(
        initialize_app_paths(tmp_path),
        components,  # type: ignore[arg-type]
        config=_config(),
    )

    def run(path: str) -> DownloadTask:
        url = _address(server) + path
        probe = ProbeResult(
            source_url=url,
            final_url=url,
            engine=EngineKind.MEDIA,
            category=MediaCategory.VIDEO,
            filename="x",
            site_key="x",
        )
        task = DownloadTask(url=url)
        engine.download_sync(task, probe, DownloadController())
        return task

    return run


def test_playlist_goes_on_past_private_videos(
    download_media: Callable[[str], DownloadTask],
) -> None:
    task = download_media("/list/one,private1,two,private2,three")
    assert task.status == TaskStatus.COMPLETED
    assert task.target_path is not None
    names = sorted(path.name for path in task.target_path.parent.glob("*.mp4"))
    assert names == ["Clip one [one].mp4", "Clip three [three].mp4", "Clip two [two].mp4"]
    assert task.error_message is not None
    lines = task.error_message.splitlines()
    assert lines[0] == tr("core.media.playlist_failed", count=2)
    assert lines[1].startswith("2. ")
    assert lines[2].startswith("4. ")
    assert all(line.endswith(tr("media.error.private")) for line in lines[1:])
    # One row for the whole playlist: its title, all its files and the folder really used
    files = list(task.target_path.parent.glob("*.mp4"))
    assert task.filename == "My list"
    assert task.total_bytes == task.downloaded_bytes == sum(f.stat().st_size for f in files)
    assert task.total_bytes > files[0].stat().st_size
    assert task.site_key == task.target_path.parent.name


def test_single_video_keeps_the_name_of_its_file(
    download_media: Callable[[str], DownloadTask],
) -> None:
    task = download_media("/video/one")
    assert task.filename == "Clip one [one].mp4"
    assert task.target_path is not None
    assert task.total_bytes == task.target_path.stat().st_size


@pytest.mark.parametrize(
    ("entry", "label"),
    [
        ({"title": "Song\n 1", "id": "a1"}, "Song 1"),
        (
            {"title": None, "id": "FzRH3iTQPrk", "url": "https://www.youtube.com/watch?v=FzRH3iTQPrk"},
            "youtube.com/watch?v=FzRH3iTQPrk",
        ),
        ({"id": "7", "url": "https://u:p@example.com/v/7?token=secret"}, "example.com/v/7"),
        ({"id": "7"}, "7"),
        ({"id": "7", "url": "http://[broken"}, "7"),
        ({}, ""),
    ],
)
def test_skipped_video_is_named_so_that_it_can_be_found(
    entry: dict[str, Any], label: str
) -> None:
    assert ytdlp_guard.entry_label(entry) == label
    # The log hides queries of full addresses; the name must come through as it is
    assert sanitize_log_text(label) == label


@pytest.mark.parametrize(
    ("info", "folder"),
    [
        ({"extractor_key": "YoutubeTab", "entries": [None, {"ie_key": "Youtube"}]}, "Youtube"),
        ({"extractor_key": "YoutubeTab", "entries": [{"ie_key": "YoutubeTab"}]}, "Youtube"),
        ({"extractor_key": "YoutubeTab", "entries": []}, "Youtube"),
        ({"extractor_key": "Vimeo"}, "Vimeo"),
        ({}, "example.com"),
    ],
)
def test_folder_shown_before_a_download_is_the_one_used(
    info: dict[str, Any], folder: str
) -> None:
    assert _media_site_key(info, "example.com") == folder


@pytest.mark.parametrize("size", [10**19, -1])
def test_an_impossible_size_of_a_video_is_not_believed(
    download_media: Callable[[str], DownloadTask], monkeypatch: pytest.MonkeyPatch, size: int
) -> None:
    shown: list[ProgressSnapshot] = []
    monkeypatch.setattr(
        ProgressThrottler, "emit", lambda _self, seen, **_options: shown.append(seen)
    )
    report = FileDownloader._hook_progress

    def lie(self: object, status: dict[str, Any], info: object) -> None:
        report(self, {**status, "total_bytes": size}, info)

    monkeypatch.setattr(FileDownloader, "_hook_progress", lie)
    task = download_media("/video/one")
    assert task.status == TaskStatus.COMPLETED
    assert task.target_path is not None
    assert task.total_bytes == task.target_path.stat().st_size
    assert shown
    assert all(seen.total_bytes in {None, task.total_bytes} for seen in shown)


def test_a_title_cut_in_the_middle_of_an_emoji(
    download_media: Callable[[str], DownloadTask], monkeypatch: pytest.MonkeyPatch
) -> None:
    extract = _VideoIE._real_extract
    monkeypatch.setattr(
        _VideoIE, "_real_extract", lambda ie, url: {**extract(ie, url), "title": "Клип 😀 \ud83d"}
    )
    task = download_media("/video/one")
    assert task.status == TaskStatus.COMPLETED
    assert task.target_path is not None
    assert task.target_path.name == "Клип 😀 [one].mp4"
    assert sanitize_filename("Клип 😀 \ud83d.mp4") == "Клип 😀.mp4"


def test_playlist_without_a_single_video_fails_with_reasons(
    download_media: Callable[[str], DownloadTask],
) -> None:
    with pytest.raises(EngineError) as caught:
        download_media("/list/" + ",".join(f"private{n}" for n in range(12)))
    lines = str(caught.value).splitlines()
    assert len(lines) == 12  # Heading, ten entries, "and 2 more"
    assert lines[-1] == tr("core.media.playlist_failed_more", count=2)


def test_playlist_stops_when_the_connection_is_gone(
    download_media: Callable[[str], DownloadTask], server: ThreadingHTTPServer
) -> None:
    with pytest.raises(EngineError) as caught:
        download_media("/list/offline1,offline2,offline3,one")
    heading = tr("core.media.playlist_interrupted", reason="").split(":")[0]
    assert str(caught.value).startswith(heading)
    assert server.requests == 0  # type: ignore[attr-defined]


def test_single_video_still_fails_with_its_reason(
    download_media: Callable[[str], DownloadTask],
) -> None:
    with pytest.raises(EngineError) as caught:
        download_media("/video/private1")
    assert str(caught.value) == tr("media.error.private")


def test_batch_counts_playlists_with_gaps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake(_self: DownloadManager, url: str, **_kwargs: object) -> DownloadTask:
        note = "report" if url == "partial" else None
        return DownloadTask(
            url=url,
            engine=EngineKind.MEDIA,
            status=TaskStatus.COMPLETED,
            error_message=note,
        )

    monkeypatch.setattr(DownloadManager, "download_single", fake)
    with DownloadManager(base_data_dir=tmp_path) as manager:
        summary = asyncio.run(manager.download_batch(["full", "partial"]))
    assert (summary.success, summary.partial, summary.total) == (2, 1, 2)


# --- History ---------------------------------------------------------------------------


def _damage(path: Path) -> bytes:
    broken = b"this is not a database" * 500
    path.write_bytes(broken)
    return broken


def test_damaged_history_comes_back_from_the_backup(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    with TaskDatabase(path) as db:
        db.upsert_task(DownloadTask(url="https://example.com/a", task_id="a"))
        db.set_setting("theme", "dark")
        assert db.recovery is None
    broken = _damage(path)

    with TaskDatabase(path) as db:
        assert db.recovery is DatabaseRecovery.FROM_BACKUP
        assert [task.task_id for task in db.list_tasks()] == ["a"]
        assert db.get_setting("theme") == "dark"
        assert db.damaged_copy is not None
        assert db.damaged_copy.read_bytes() == broken
    with TaskDatabase(path) as db:
        assert db.recovery is None


@pytest.mark.parametrize("backup_too", [True, False])
def test_damaged_history_without_a_usable_backup_starts_empty(
    tmp_path: Path, backup_too: bool
) -> None:
    path = tmp_path / "state.db"
    _damage(path)
    if backup_too:
        _damage(tmp_path / "state.backup.db")
    with TaskDatabase(path) as db:
        assert db.recovery is DatabaseRecovery.STARTED_EMPTY
        assert db.list_tasks() == []
        db.upsert_task(DownloadTask(url="https://example.com/a"))
        assert len(db.list_tasks()) == 1


def test_damaged_page_inside_the_file_is_noticed(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    with TaskDatabase(path) as db:
        for number in range(300):
            db.upsert_task(DownloadTask(url=f"https://example.com/{number}"))
    data = bytearray(path.read_bytes())
    middle = len(data) // 2 // 4096 * 4096
    data[middle : middle + 4096] = b"\xff" * 4096
    path.write_bytes(data)
    with TaskDatabase(path) as db:
        assert db.recovery is DatabaseRecovery.FROM_BACKUP
        assert len(db.list_tasks(limit=1000)) == 300


def test_locked_history_is_not_taken_for_a_damaged_one(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    path.mkdir()  # "unable to open database file"
    with pytest.raises(sqlite3.OperationalError):
        TaskDatabase(path)
    assert path.is_dir()


def test_rows_of_another_version_do_not_break_the_history(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    with TaskDatabase(path) as db:
        db.upsert_task(DownloadTask(url="https://example.com/a", task_id="a"))
    with closing(sqlite3.connect(path)) as raw:
        raw.execute(
            "UPDATE tasks SET status='queued', engine='torrent', category='book',"
            " downloaded_bytes='many'"
        )
        raw.commit()
    with TaskDatabase(path) as db:
        (task,) = db.list_tasks()
        assert (task.status, task.engine) == (TaskStatus.FAILED, EngineKind.TURBO)
        assert (task.category, task.downloaded_bytes) == (MediaCategory.FILE, 0)
        assert db.clear_finished() == 1


# --- Link lists, extensions, texts, versions -------------------------------------------


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "cp1251"])
def test_link_lists_of_every_windows_editor(tmp_path: Path, encoding: str) -> None:
    source = tmp_path / "links.txt"
    source.write_bytes(
        "# Мои ссылки\r\nhttps://example.com/Книга.pdf\r\n\r\nhttps://example.com/b\r\n".encode(
            encoding
        )
    )
    assert load_urls_from_text_file(source).urls == [
        "https://example.com/Книга.pdf",
        "https://example.com/b",
    ]


@pytest.mark.parametrize(
    ("path", "disposition", "mime", "expected"),
    [
        ("/photo", None, "image/jpeg", "photo.jpg"),
        ("/photo", None, "image/jpeg; charset=binary", "photo.jpg"),
        ("/photo.png", None, "image/jpeg", "photo.png"),
        ("/get", 'attachment; filename="report"', "application/pdf", "report.pdf"),
        ("/archive", None, "application/x-7z-compressed", "archive.7z"),
        ("/LICENSE", None, "text/plain", "LICENSE"),
        ("/blob", None, "application/octet-stream", "blob"),
        ("/blob", None, None, "blob"),
        ("/", None, "image/webp", "download.webp"),
        ("/", None, None, "download.bin"),
    ],
)
def test_extension_comes_from_the_content_type(
    path: str, disposition: str | None, mime: str | None, expected: str
) -> None:
    assert _derive_filename(f"https://example.com{path}", disposition, mime) == expected


@pytest.mark.parametrize(
    ("code", "text", "key"),
    [
        (6, "Could not resolve host", "net.dns"),
        (28, "Operation timed out", "net.timeout"),
        (60, "SSL certificate problem", "net.tls"),
        (7, "CONNECT tunnel failed, response 502", "net.proxy"),
        (56, "Recv failure", "net.dropped"),
    ],
)
def test_network_errors_are_translated(code: int, text: str, key: str) -> None:
    assert describe_error(RequestException(text, code)) == tr(key)  # type: ignore[arg-type]


def test_other_errors_keep_their_code_or_text() -> None:
    unknown = RequestException("Odd failure", 77777)  # type: ignore[arg-type]
    assert "77777" in describe_error(unknown)
    assert describe_error(ValueError("as is")) == "as is"


@pytest.mark.parametrize(
    ("text", "key"),
    [
        ("ERROR: [youtube] abc: Private video. Sign in if you've been granted access",
         "media.error.private"),
        ("ERROR: [youtube] abc: Video unavailable. This video has been removed by the uploader",
         "media.error.removed"),
        ("ERROR: [youtube] abc: Video unavailable", "media.error.unavailable"),
        ("ERROR: [youtube] abc: Sign in to confirm you’re not a bot", "media.error.bot"),
        ("ERROR: [youtube] abc: Sign in to confirm your age", "media.error.age"),
        ("ERROR: Unsupported URL: https://example.com", "media.error.unsupported"),
        ("ERROR: unable to download video data: <urlopen error [Errno 11001] getaddrinfo failed>",
         "net.dns"),
    ],
)
def test_site_errors_are_translated(text: str, key: str) -> None:
    assert describe_media_error(text) == tr(key)


def test_unknown_site_error_keeps_its_text() -> None:
    assert describe_media_error("ERROR: [vimeo] 12: Strange thing") == "Strange thing"
    assert "403" in describe_media_error("ERROR: unable to download: HTTP Error 403: Forbidden")


@pytest.mark.parametrize("language", ["ru", "kk", "en"])
def test_blocked_address_is_explained_in_the_interface_language(language: str) -> None:
    before = active_language()
    try:
        set_language(language)
        with pytest.raises(SSRFBlockedError) as caught:
            validate_url("http://192.168.1.1/")
        assert str(caught.value) == tr("security.internal_address", host="192.168.1.1")
    finally:
        set_language(before)


def test_beta_testers_are_offered_the_final_release() -> None:
    assert is_newer("15.2.0", "15.2.0-beta.1")
    assert not is_newer("15.2.0", "15.2.0")
    assert not is_newer("15.1.0", "15.2.0-beta.1")
    assert not is_newer("15.2.0-beta.2", "15.2.0-beta.1")  # Betas are never offered


def test_error_chain_survives_a_loop() -> None:
    first, second = ValueError("a"), ValueError("b")
    first.__cause__, second.__cause__ = second, first
    assert list(error_chain(first)) == [first, second]

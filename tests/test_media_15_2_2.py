"""Version 15.2.2: videos, the proxy of the system, and web pages instead of files."""

from __future__ import annotations

import http.server
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yt_dlp
from yt_dlp.extractor.common import InfoExtractor

from tests.file_site import (
    OLD,
    Answer,
    Folder,
    Site,
    busy_error,
    content_of,
    download,
    login_page,
    open_manager,
    running_site,
)
from uniload_core import ytdlp_guard
from uniload_core.child_processes import ProcessGroup
from uniload_core.components import ComponentManager
from uniload_core.config import CoreConfig
from uniload_core.engines import DownloadController, connection
from uniload_core.i18n import tr
from uniload_core.manager import DownloadManager
from uniload_core.models import TaskStatus
from uniload_core.security import HostNotFoundError, SSRFBlockedError, prepare_request_target
from uniload_core.system_proxy import system_proxy

PUBLIC = "93.184.215.14"


@pytest.fixture
def manager(tmp_path: Path) -> Iterator[DownloadManager]:
    with open_manager(tmp_path, allow_private_ips=False) as opened:
        yield opened


@pytest.fixture
def names(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Addresses of made-up sites; others do not exist, except numbers."""
    known = {"files.example": PUBLIC, "home.example": "192.168.1.1"}
    real = socket.getaddrinfo

    def resolve(host: str, *args: object, **kwargs: object) -> object:
        address = known.get(host, host)
        if not address.replace(".", "").isdigit():
            raise socket.gaierror(socket.EAI_NONAME, "getaddrinfo failed")
        return real(address, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    return known


# --- The proxy of the system (В5) ----------------------------------------------------


@contextmanager
def _vpn(answer: Callable[[str], tuple[str, bytes]]) -> Iterator[tuple[str, list[str]]]:
    """A VPN program: a proxy on this computer. Gives its address and what it was asked for."""
    asked: list[str] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args: object) -> None:
            return

        def do_GET(self) -> None:  # noqa: N802
            asked.append(self.path)
            mime, body = answer(self.path)
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    try:
        yield f"127.0.0.1:{server.server_address[1]}", asked
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize(
    ("setting", "expected"),
    [
        ("127.0.0.1:7890", "http://127.0.0.1:7890"),
        ("http://127.0.0.1:7890/", "http://127.0.0.1:7890"),
        ("socks://127.0.0.1:1080", "socks4a://127.0.0.1:1080"),
        ("socks5://127.0.0.1:1080", "socks5h://127.0.0.1:1080"),
        ("ftp://127.0.0.1:21", None),
        ("http://127.0.0.1:port", None),
        ("", None),
    ],
)
def test_address_of_the_system_proxy(
    monkeypatch: pytest.MonkeyPatch, setting: str, expected: str | None
) -> None:
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {"http": setting})
    assert system_proxy("http://files.example/a.bin") == expected
    assert system_proxy("https://files.example/a.bin") == expected


def test_a_site_excluded_in_windows_goes_without_the_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(urllib.request, "getproxies", lambda: {"http": "127.0.0.1:7890"})
    monkeypatch.setattr(urllib.request, "proxy_bypass", lambda host: host == "files.example")
    assert system_proxy("http://files.example/a.bin") is None
    assert system_proxy("http://other.example/a.bin") is not None


@pytest.mark.parametrize("site", ["files.example", "known-only-to-the-proxy.example"])
def test_a_file_comes_through_the_system_proxy(
    manager: DownloadManager,
    names: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    site: str,
) -> None:
    del names
    with _vpn(lambda _url: ("application/octet-stream", OLD)) as (address, asked):
        monkeypatch.setattr(urllib.request, "getproxies", lambda: {"http": address})
        task = download(manager, f"http://{site}/data.bin")
    assert content_of(task) == OLD
    assert set(asked) == {f"http://{site}/data.bin"}


def test_ytdlp_uses_the_system_proxy(
    names: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    del names
    with _vpn(lambda _url: ("text/plain", b"hello")) as (address, asked):
        monkeypatch.setattr(urllib.request, "getproxies", lambda: {"http": address})
        with ytdlp_guard.open_youtube_dl({"quiet": True}, enforce_ssrf=True) as ydl:
            assert ydl.urlopen("http://files.example/page").read() == b"hello"
    assert asked == ["http://files.example/page"]


@pytest.mark.parametrize("target", ["http://192.168.1.1/", "http://home.example/", "itself"])
def test_the_proxy_does_not_open_the_home_network_for_a_site(
    names: dict[str, str], monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    del names
    with _vpn(lambda _url: ("text/plain", b"secret")) as (address, asked):
        monkeypatch.setattr(urllib.request, "getproxies", lambda: {"http": address})
        if target == "itself":
            target = f"http://{address}/control"
            monkeypatch.setattr(
                urllib.request, "proxy_bypass", lambda host: host.startswith("127.")
            )
        with (
            ytdlp_guard.open_youtube_dl({"quiet": True}, enforce_ssrf=True) as ydl,
            pytest.raises(Exception, match=urllib.parse.urlsplit(target).hostname or ""),
        ):
            ydl.urlopen(target)
        with pytest.raises(SSRFBlockedError):
            prepare_request_target(target, via_proxy=True)
    assert asked == []


def test_an_unknown_name_is_an_error_only_without_a_proxy(names: dict[str, str]) -> None:
    del names
    prepare_request_target("http://nowhere.example/", via_proxy=True)
    with pytest.raises(HostNotFoundError):
        prepare_request_target("http://nowhere.example/")


# --- Web pages (В6) ------------------------------------------------------------------


def test_a_web_page_without_a_video_is_not_saved(tmp_path: Path) -> None:
    with running_site() as site, open_manager(tmp_path) as manager:
        site.on_request = login_page
        task = download(manager, site.url)
        assert task.status == TaskStatus.FAILED
        assert task.error_message == tr("core.inspect.page_without_video")
        assert not [path for path in (tmp_path / "files").rglob("*") if path.is_file()]


def test_the_reason_why_a_video_cannot_be_found_is_shown(tmp_path: Path) -> None:
    page = b"<html><video src='/clip.mp4'></video></html>"

    def answer(number: int) -> tuple[int, dict[str, str], bytes]:
        # The first request is the check of the link, then yt-dlp comes
        return (200, {"Content-Type": "text/html"}, page) if number == 0 else (403, {}, b"")

    with running_site() as site, open_manager(tmp_path) as manager:
        site.on_request = answer
        task = download(manager, site.url)
    assert task.status == TaskStatus.FAILED
    reason = tr("core.turbo.http_error", status=403)
    assert task.error_message == tr("core.inspect.page_video_failed", reason=reason)


def test_a_page_that_the_site_offers_as_a_file_is_saved(tmp_path: Path) -> None:
    page = b"<html>report</html>"
    headers = {"Content-Type": "text/html", "Content-Disposition": 'attachment; filename="r.html"'}
    with running_site() as site, open_manager(tmp_path) as manager:
        site.on_request = lambda _number: (200, headers, page)
        assert content_of(download(manager, site.url)) == page


# --- Interrupted videos (В2, В12) ----------------------------------------------------


class _VideoIE(InfoExtractor):  # type: ignore[misc]
    """Finds a video at every address of the test server; `extra` changes what it says."""

    IE_NAME = "test:video"
    _VALID_URL = r"https?://127\.0\.0\.1:\d+/(?P<id>\w+)"
    extra: dict[str, Any] = {}  # noqa: RUF012

    def _real_extract(self, url: str) -> dict[str, Any]:
        return {"id": "one", "title": "Clip", "url": url, "ext": "mp4", **self.extra}


@pytest.fixture
def site() -> Iterator[Site]:
    with running_site() as running:
        yield running


@pytest.fixture
def videos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[DownloadManager]:
    """A manager that takes every page of the test server for one with a video."""

    def prepare(ydl: Any, *args: Any, **kwargs: Any) -> None:
        original(ydl, *args, **kwargs)
        ydl._ies = {}
        ydl.add_info_extractor(_VideoIE())

    original = ytdlp_guard.GuardedYoutubeDL.__init__
    monkeypatch.setattr(ytdlp_guard.GuardedYoutubeDL, "__init__", prepare)
    monkeypatch.setattr("uniload_core.engines.media_engine._DISK_RECHECK_INTERVAL_SEC", 0.0)
    monkeypatch.setattr(_VideoIE, "extra", {})
    tool = tmp_path / "ffmpeg.exe"
    status = SimpleNamespace(ffmpeg_path=tool, ffprobe_path=tool, deno_path=None)
    monkeypatch.setattr(ComponentManager, "inspect_status", lambda _self: status)
    videos_dir = tmp_path / "videos"
    monkeypatch.setattr("uniload_core.inspector.MEDIA_SITE_DOMAINS", frozenset({"127.0.0.1"}))
    with open_manager(tmp_path) as opened:
        opened.apply_settings(
            type(opened.settings)(threads=4, video_dir=videos_dir, files_dir=tmp_path / "files")
        )
        yield opened


def _files_in(folder: Path) -> list[Path]:
    return sorted(path for path in folder.rglob("*") if path.is_file())


def test_a_video_goes_on_after_a_break(videos: DownloadManager, site: Site) -> None:
    site.piece = 400_000
    task = download(videos, site.url)
    assert content_of(task) == OLD
    assert _files_in(videos.paths.staging_dir) == []
    assert _files_in(videos.paths.videos_dir) == [task.target_path]


def test_pauses_between_tries_grow(videos: DownloadManager, site: Site) -> None:
    site.on_request = lambda _number: (500, {}, b"")
    started = time.monotonic()
    assert download(videos, site.url).status == TaskStatus.FAILED
    # 0.02 seconds, then no more than 0.05: the limits of the test configuration
    assert time.monotonic() - started > 0.02 + 0.04 + 0.05


def test_a_part_of_a_video_is_kept_away_from_the_user(
    videos: DownloadManager, site: Site
) -> None:
    site.piece = 400_000
    site.on_request = lambda number: (500, {}, b"") if number else None
    failed = download(videos, site.url)
    assert failed.status == TaskStatus.FAILED
    assert failed.error_message == tr("core.turbo.http_error", status=500)
    assert _files_in(videos.paths.videos_dir) == []
    (part,) = _files_in(videos.paths.staging_dir)
    kept = part.stat().st_size
    assert kept > 0

    site.on_request, site.piece, site.sent = None, 0, 0
    assert content_of(download(videos, site.url, task_id=failed.task_id)) == OLD
    assert site.sent == len(OLD) - kept


def test_cancel_removes_the_part_and_does_not_wait_for_the_pause(
    videos: DownloadManager, site: Site
) -> None:
    # Pauses as long as in the real program
    videos._media._config = CoreConfig(allow_private_ips=True, min_disk_space_mb=1)
    controller = DownloadController()

    def cancel_soon(_number: int) -> None:
        threading.Timer(0.3, controller.request_cancel).start()

    site.piece, site.on_request = 400_000, cancel_soon
    started = time.monotonic()
    task = download(videos, site.url, controller=controller)
    assert task.status == TaskStatus.CANCELLED
    assert time.monotonic() - started < 1.5
    assert _files_in(videos.paths.videos_dir) == _files_in(videos.paths.staging_dir) == []


def test_a_missing_piece_is_named_as_the_reason(
    videos: DownloadManager, site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    pieces = "".join(f"#EXTINF:2,\n/{n}.ts\n" for n in range(12))
    playlist = f"#EXTM3U\n#EXT-X-TARGETDURATION:2\n{pieces}#EXT-X-ENDLIST\n".encode()

    def answer(_number: int) -> tuple[int, dict[str, str], bytes]:
        path = site.paths[-1]
        if path == "/7.ts":
            return 404, {}, b""
        return 200, {}, b"x" * 1000 if path.endswith(".ts") else playlist

    monkeypatch.setattr(_VideoIE, "extra", {"protocol": "m3u8_native"})
    site.on_request = answer
    task = download(videos, site.url)
    assert task.status == TaskStatus.FAILED
    assert task.error_message == tr("core.turbo.http_error", status=404)
    assert _files_in(videos.paths.videos_dir) == []


def test_a_finished_video_waits_for_a_busy_folder(
    videos: DownloadManager, site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = Folder(monkeypatch)
    folder.answers = [busy_error(), busy_error()]
    seen: list[Any] = []
    assert content_of(download(videos, site.url, seen)) == OLD
    assert folder.tries == 3
    assert [shown.notice for shown in seen if shown.notice] == [
        tr("core.turbo.file_busy", name="Clip [one].mp4")
    ]


def test_a_video_never_replaces_another_file(videos: DownloadManager, site: Site) -> None:
    first = download(videos, site.url)
    assert first.target_path is not None
    first.target_path.write_bytes(b"changed by the user")
    assert download(videos, site.url).status == TaskStatus.SKIPPED
    assert first.target_path.read_bytes() == b"changed by the user"


# --- Cancel, exit and live streams (В3, В4) ------------------------------------------

_SLEEPER = [sys.executable, "-c", "import time; time.sleep(60)"]


def test_cancel_ends_the_programs_that_ytdlp_has_started() -> None:
    controller = DownloadController()
    processes = ProcessGroup()
    with (
        controller.on_cancel(processes.stop),
        ytdlp_guard.open_youtube_dl({"quiet": True}, enforce_ssrf=True, processes=processes),
    ):
        first = yt_dlp.utils.Popen(_SLEEPER)
        controller.request_cancel()
        assert first.wait(10) != 0
        late = yt_dlp.utils.Popen(_SLEEPER)
        assert late.wait(10) != 0


def test_cancel_of_one_video_leaves_the_programs_of_another() -> None:
    processes, others = ProcessGroup(), ProcessGroup()
    with ytdlp_guard.open_youtube_dl({"quiet": True}, enforce_ssrf=True, processes=others):
        process = yt_dlp.utils.Popen(_SLEEPER)
        processes.stop()
        assert process.poll() is None
        others.stop()
        assert process.wait(10) != 0


@pytest.mark.skipif(sys.platform != "win32", reason="job objects exist only in Windows")
def test_a_crash_of_the_program_ends_its_ffmpeg(tmp_path: Path) -> None:
    """The child holds a file open; the file can be deleted once the child is gone."""
    held = tmp_path / "held.txt"
    child = f"import time; f = open({str(held)!r}, 'w'); f.write('x'); f.flush(); time.sleep(60)"
    program = (
        "import os, subprocess, sys, time, pathlib\n"
        "from uniload_core.child_processes import ProcessGroup\n"
        f"ProcessGroup().add(subprocess.Popen([sys.executable, '-c', {child!r}]))\n"
        f"held = pathlib.Path({str(held)!r})\n"
        "while not held.exists(): time.sleep(0.05)\n"
        "os._exit(3)\n"
    )
    assert subprocess.run([sys.executable, "-c", program], timeout=40, check=False).returncode == 3
    deadline = time.monotonic() + 15
    while held.exists():
        assert time.monotonic() < deadline, "the child is still running"
        try:
            held.unlink()
        except PermissionError:
            time.sleep(0.1)


@pytest.mark.parametrize("sign", [{"is_live": True}, {"live_status": "is_live"}])
def test_a_live_stream_is_refused(
    videos: DownloadManager, site: Site, sign: dict[str, Any]
) -> None:
    _VideoIE.extra = sign
    task = download(videos, site.url)
    assert task.error_message == tr("media.error.live")
    assert site.ranges == []


def _playlist(*pieces: str) -> Answer:
    lines = ["#EXTM3U", "#EXT-X-TARGETDURATION:1"]
    for piece in pieces:
        lines += ["#EXTINF:1,", piece]
    return 200, {"Content-Type": "application/vnd.apple.mpegurl"}, "\n".join(lines).encode()


@pytest.mark.parametrize("is_growing", [True, False])
def test_a_playlist_without_an_end_is_live_only_if_it_grows(
    videos: DownloadManager, site: Site, is_growing: bool
) -> None:
    """Some sites forget the mark of the end in the playlists of finished videos."""

    def answer(number: int) -> Answer:
        if site.paths[-1] != "/data.bin":
            return 200, {"Content-Type": "video/mp4"}, OLD
        return _playlist("1.mp4", "2.mp4" if number and is_growing else "1.mp4?key=new")

    site.on_request = answer
    _VideoIE.extra = {"protocol": "m3u8_native", "fixup": "never"}
    task = download(videos, site.url)
    pieces = [path for path in site.paths if path != "/data.bin"]
    if is_growing:
        assert task.error_message == tr("media.error.live")
        assert pieces == []
    else:
        assert task.error_message is None
        assert len(pieces) == 2


# --- Waiting for the internet (В1) ---------------------------------------------------


@pytest.mark.parametrize("breaks_at", ["page", "data"])
def test_a_video_waits_for_the_internet(
    videos: DownloadManager, site: Site, monkeypatch: pytest.MonkeyPatch, breaks_at: str
) -> None:
    answers: list[bool] = []

    def is_online() -> bool:
        answers.append(len(answers) >= 12)
        site.is_down = not answers[-1]
        if answers[-1]:
            site.piece = 0
        return answers[-1]

    monkeypatch.setattr(connection, "is_online", is_online)
    monkeypatch.setattr(connection, "_MAX_PAUSE_SEC", 0.05)
    site.is_down = breaks_at == "page"
    site.piece = 300_000
    seen: list[Any] = []
    task = download(videos, site.url, seen)
    assert content_of(task) == OLD
    assert len(answers) > 12
    assert [snapshot.notice for snapshot in seen if snapshot.notice] == [
        tr("core.progress.offline")
    ]


def test_a_site_that_stumbles_is_asked_again(
    videos: DownloadManager, site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []
    original = _VideoIE._real_extract

    def extract(self: _VideoIE, url: str) -> dict[str, Any]:
        calls.append(1)
        if len(calls) < 3:
            self._download_webpage(url, "one")
        return original(self, url)

    monkeypatch.setattr(_VideoIE, "_real_extract", extract)
    site.on_request = lambda number: (503, {}, b"") if number < 2 else None
    assert content_of(download(videos, site.url)) == OLD
    assert len(calls) == 3

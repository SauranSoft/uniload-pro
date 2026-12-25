"""Names, addresses and one-time links (С5, С6, С7, С8, С14, С16)."""

from __future__ import annotations

import asyncio
import socket
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.file_site import OLD, Answer, Site, content_of, download, open_manager, running_site
from uniload_core.error_text import describe_media_error
from uniload_core.i18n import tr
from uniload_core.inspector import _derive_filename
from uniload_core.manager import DownloadManager
from uniload_core.models import EngineKind, TaskStatus
from uniload_core.security import complete_url, extract_filename_from_disposition


@pytest.fixture
def site() -> Iterator[Site]:
    with running_site() as running:
        yield running


@pytest.fixture
def manager(tmp_path: Path) -> Iterator[DownloadManager]:
    with open_manager(tmp_path) as opened:
        yield opened


def _as_latin(text: str, encoding: str) -> str:
    """How a header with other letters arrives."""
    return text.encode(encoding).decode("latin-1")


@pytest.mark.parametrize(
    ("header", "name"),
    [
        ("attachment; filename=\"old.zip\"; filename*=UTF-8''%D0%BE%D1%82%D1%87.zip", "отч.zip"),
        ("attachment; filename*=windows-1251''%EE%F2%F7.zip", "отч.zip"),
        ("attachment; filename=my annual report.pdf", "my annual report.pdf"),
        ("attachment; filename=my report.pdf; size=5", "my report.pdf"),
        (_as_latin('attachment; filename="Отчёт за год.pdf"', "cp1251"), "Отчёт за год.pdf"),
        (_as_latin('attachment; filename="Отчёт.pdf"', "utf-8"), "Отчёт.pdf"),
        (_as_latin('attachment; filename="Café Müller.pdf"', "latin-1"), "Café Müller.pdf"),
        ('attachment; filename="say \\"hi\\".txt"', "say _hi_.txt"),
        ('attachment; filename="a;b.txt"', "a;b.txt"),
        ('attachment; filename="=?UTF-8?B?0L7RgtGHLnppcA==?="', "отч.zip"),
        ('attachment; filename="../../etc/pass.txt"', "pass.txt"),
        ('attachment; filename=""', None),
        ("attachment; filename=", None),
        ('attachment; filename="..."', None),
        ("attachment", None),
    ],
)
def test_names_from_the_server(header: str, name: str | None) -> None:
    assert extract_filename_from_disposition(header) == name


@pytest.mark.parametrize(
    ("url", "header", "mime", "name"),
    [
        ("https://a.example/download.php?id=5", None, "application/zip", "download.zip"),
        ("https://a.example/get.aspx", None, "application/pdf", "get.pdf"),
        ("https://a.example/download.php", None, "application/octet-stream", "download.php"),
        ("https://a.example/film.mkv", None, "video/mp4", "film.mkv"),
        ("https://a.example/real.bin", 'attachment; filename=""', "application/zip", "real.bin"),
    ],
)
def test_names_of_files(url: str, header: str | None, mime: str, name: str) -> None:
    assert _derive_filename(url, header, mime) == name


@pytest.mark.parametrize(
    ("typed", "address"),
    [
        ("example.com/file.zip", "https://example.com/file.zip"),
        (" www.example.com ", "https://www.example.com"),
        ("example.com:8443/a?b=c:d", "https://example.com:8443/a?b=c:d"),
        ("пример.рф/файл", "https://пример.рф/файл"),
        ("http://example.com/", "http://example.com/"),
        ("ftp://example.com/", "ftp://example.com/"),
        ("javascript:alert(1)", "javascript:alert(1)"),
        ("C:\\Users\\file.txt", "C:\\Users\\file.txt"),
        ("just words", "just words"),
        ("user@example.com", "user@example.com"),
        ("file", "file"),
    ],
)
def test_an_address_without_a_scheme(typed: str, address: str) -> None:
    assert complete_url(typed) == address


def test_the_history_keeps_the_complete_address(
    manager: DownloadManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args: object, **_options: object) -> None:
        raise socket.gaierror(socket.EAI_NONAME, "getaddrinfo failed")

    monkeypatch.setattr(socket, "getaddrinfo", fail)
    task = download(manager, "nowhere.example/file.zip")
    assert task.url == "https://nowhere.example/file.zip"
    assert task.error_message == tr("net.dns") or "nowhere.example" in str(task.error_message)


@pytest.mark.parametrize(
    ("text", "is_login"),
    [
        ("ERROR: catalog info is missing", False),
        ("ERROR: blog index not found", False),
        ("ERROR: You need to log in to see this", True),
        ("ERROR: Login required", True),
        ("ERROR: Only for logged-in users", True),
    ],
)
def test_the_hint_about_an_account(text: str, is_login: bool) -> None:
    assert (describe_media_error(text) == tr("media.error.login")) is is_login


@pytest.mark.parametrize("threads", [1, 4])
def test_a_one_time_link(tmp_path: Path, site: Site, threads: int) -> None:
    """The link leads to a new address every time, and every address works once."""
    used: set[str] = set()
    count = iter(range(1000))
    lock = threading.Lock()

    def answer(_number: int) -> Answer | None:
        path = site.paths[-1]
        with lock:
            if "token" not in path:
                return 302, {"Location": f"{site.url}?token={next(count)}"}, b""
            if path in used:
                return 403, {}, b""
            used.add(path)
            return None

    site.on_request = answer
    with open_manager(tmp_path, threads=threads) as manager:
        assert content_of(download(manager, site.url)) == OLD


def test_an_expired_link_is_still_an_error(manager: DownloadManager, site: Site) -> None:
    site.on_request = lambda number: None if number == 0 else (403, {}, b"")
    task = download(manager, site.url)
    assert task.status is TaskStatus.FAILED
    assert len(site.ranges) <= 5


def test_a_file_of_unknown_size_is_marked(manager: DownloadManager) -> None:
    """HTTP/1.0 without a length: a broken connection looks like the end of the file."""
    with socket.create_server(("127.0.0.1", 0)) as server:

        def serve() -> None:
            while True:
                try:
                    connection, _address = server.accept()
                except OSError:
                    return
                with connection:
                    connection.recv(65536)
                    connection.sendall(
                        b"HTTP/1.0 200 OK\r\nContent-Type: application/zip\r\n\r\n" + OLD
                    )

        threading.Thread(target=serve, daemon=True).start()
        url = f"http://127.0.0.1:{server.getsockname()[1]}/a.zip"
        task = download(manager, url)
        assert content_of(task) == OLD
        assert task.error_message == tr("core.turbo.size_unknown")
        summary = asyncio.run(manager.download_batch([url]))
        assert (summary.success, summary.partial, summary.unverified) == (1, 0, 1)


@pytest.mark.parametrize(
    ("tail", "mime", "engine"),
    [
        ("film.m3u8", "text/plain", EngineKind.MEDIA),
        ("get", "application/vnd.apple.mpegurl", EngineKind.MEDIA),
        ("radio.m3u", "audio/x-mpegurl", EngineKind.TURBO),
    ],
)
def test_a_playlist_of_pieces_is_a_video(
    manager: DownloadManager, site: Site, tail: str, mime: str, engine: EngineKind
) -> None:
    site.body = b"#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\n1.ts\n#EXT-X-ENDLIST\n"
    site.mime = mime
    url = site.url.replace("data.bin", tail)
    probe = asyncio.run(manager.inspect_url(url, fetch_media_formats=False))
    assert probe.engine is engine

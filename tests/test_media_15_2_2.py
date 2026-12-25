"""Version 15.2.2: videos, the proxy of the system, and web pages instead of files."""

from __future__ import annotations

import http.server
import socket
import threading
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from tests.file_site import OLD, content_of, download, login_page, open_manager, running_site
from uniload_core import ytdlp_guard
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

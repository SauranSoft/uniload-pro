"""Regression tests for the second audit (2026-12-18): SSRF in yt-dlp, credentials, UI."""

from __future__ import annotations

import ipaddress
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest
import yt_dlp
from curl_cffi.requests import AsyncSession
from curl_cffi.requests.errors import RequestsError
from yt_dlp.networking.exceptions import RequestError

import uniload_ui.v13_app as app_module
from uniload_core.components import ComponentError
from uniload_core.engines.media_engine import build_ytdlp_http_headers
from uniload_core.manager import DownloadManager
from uniload_core.models import TaskStatus
from uniload_core.netpin import apply_scoped_cookies
from uniload_core.security import (
    _is_forbidden_ip,
    cookie_domain_for_url,
    sanitize_filename,
    sanitize_url_for_log,
    strip_credentials_on_redirect,
    validate_media_info_urls,
)
from uniload_core.ytdlp_guard import (
    SSRFConnectionBlocked,
    _GuardedCurlSession,
    guard_is_available,
    open_youtube_dl,
    resolve_checked_addresses,
)


class _Handler(BaseHTTPRequestHandler):
    seen_auth: ClassVar[list[str | None]] = []

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        type(self).seen_auth.append(self.headers.get("Authorization"))
        body = b"ok"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def local_server() -> Iterator[str]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}/"
    finally:
        srv.shutdown()
        srv.server_close()


# --- File names and log redaction ----------------------------------------------------


def test_bidi_and_zero_width_characters_removed_from_filenames() -> None:
    # "invoice<RLO>gpj.exe" is displayed by Explorer as "invoiceexe.jpg"
    assert sanitize_filename("invoice\u202egpj.exe") == "invoicegpj.exe"
    assert sanitize_filename("file\u200b\u200d.txt") == "file.txt"
    assert sanitize_filename("a\u2028b.mp4") == "ab.mp4"
    assert sanitize_filename("Привет мир.mp3") == "Привет мир.mp3"


def test_jwt_like_path_segments_are_redacted_in_logs() -> None:
    url = "https://cdn.example.com/f/eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl/a.zip"
    redacted = sanitize_url_for_log(url)
    assert "eyJ" not in redacted
    assert redacted.endswith("/a.zip")


def test_deprecated_site_local_ipv6_is_blocked() -> None:
    assert _is_forbidden_ip(ipaddress.ip_address("fec0::1"))
    assert not _is_forbidden_ip(ipaddress.ip_address("2a00:1450:4001:80b::200e"))


def test_non_http_media_urls_are_checked() -> None:
    with pytest.raises(ValueError):
        validate_media_info_urls({"formats": [{"url": "rtmp://127.0.0.1/live/x"}]})


# --- Credentials across redirects ----------------------------------------------------


def test_credentials_dropped_only_on_origin_change() -> None:
    headers = {"Authorization": "Bearer x", "Cookie": "a=1", "Referer": "https://a.com/"}
    same = strip_credentials_on_redirect(headers, "https://a.com/1", "https://a.com/2")
    assert same == headers
    other = strip_credentials_on_redirect(headers, "https://a.com/1", "https://cdn.b.com/2")
    assert other == {"Referer": "https://a.com/"}
    downgrade_port = strip_credentials_on_redirect(
        headers, "https://a.com/1", "https://a.com:8443/2"
    )
    assert "Authorization" not in downgrade_port


def test_cookie_domain_scoping_rules() -> None:
    assert cookie_domain_for_url("https://www.example.com/x") == (".example.com", True)
    assert cookie_domain_for_url("http://media.example.com/x") == (".media.example.com", False)
    assert cookie_domain_for_url("http://192.168.1.5/x") == ("192.168.1.5", False)
    assert cookie_domain_for_url("http://nas/x") == ("nas", False)


async def test_curl_session_cookies_are_bound_to_site() -> None:
    async with AsyncSession() as session:
        assert apply_scoped_cookies(session, "https://www.example.com/f", {"sid": "1"}) == 1
        (cookie,) = list(session.cookies.jar)
        assert cookie.domain == ".example.com"
        assert cookie.secure is True


def test_ytdlp_never_receives_global_credential_headers() -> None:
    headers = build_ytdlp_http_headers(
        {"Authorization": "Bearer x", "Cookie": "a=1", "User-Agent": "UA", "Range": "x"},
        "https://ref.example/",
    )
    assert headers == {"User-Agent": "UA", "Referer": "https://ref.example/"}


# --- yt-dlp connection guard ---------------------------------------------------------


def test_guard_installs_on_bundled_ytdlp() -> None:
    assert guard_is_available(), "yt-dlp internals changed: SSRF guard cannot hook them"


def test_resolve_checked_addresses_blocks_loopback() -> None:
    with pytest.raises(SSRFConnectionBlocked):
        resolve_checked_addresses("localhost", 80)


def test_ytdlp_blocked_from_local_network_when_protected(local_server: str) -> None:
    with (
        open_youtube_dl({"quiet": True}, enforce_ssrf=True) as ydl,
        pytest.raises(RequestError) as excinfo,
    ):
        ydl.urlopen(local_server).read()
    assert "внутреннему адресу" in str(excinfo.value) or isinstance(
        excinfo.value.__cause__, OSError
    )


def test_ytdlp_reaches_local_network_in_lan_mode_and_after_guard(local_server: str) -> None:
    with open_youtube_dl({"quiet": True}, enforce_ssrf=False) as ydl:
        assert ydl.urlopen(local_server).read() == b"ok"
    # Enforcement ends with the guarded session: plain yt-dlp use is unaffected afterwards
    with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
        assert ydl.urlopen(local_server).read() == b"ok"


def test_guarded_curl_session_blocks_private_hosts(local_server: str) -> None:
    session = _GuardedCurlSession(uniload_enforce=True)
    try:
        with pytest.raises(RequestsError):
            session.request("GET", local_server)
    finally:
        session.close()
    open_session = _GuardedCurlSession(uniload_enforce=False)
    try:
        assert open_session.request("GET", local_server).content == b"ok"
    finally:
        open_session.close()


def test_guarded_ytdlp_uses_policy_enforcing_curl_handler() -> None:
    with open_youtube_dl({"quiet": True}, enforce_ssrf=True) as ydl:
        handler = ydl._request_director.handlers.get("CurlCFFI")
        if handler is None:
            pytest.skip("curl_cffi handler not registered in this yt-dlp build")
        assert getattr(handler, "uniload_enforce", None) is True
        assert isinstance(handler._create_instance(), _GuardedCurlSession)


# --- Manager never leaves stuck tasks ------------------------------------------------


@pytest.mark.parametrize(
    "error",
    [ComponentError("ffmpeg download failed"), RuntimeError("unexpected")],
)
async def test_unexpected_errors_mark_task_failed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
) -> None:
    with DownloadManager(base_data_dir=tmp_path) as manager:

        async def _boom(*args: object, **kwargs: object) -> None:
            raise error

        monkeypatch.setattr(manager._inspector, "inspect", _boom)
        task = await manager.download_single("https://example.com/file.bin?token=SECRET")
        assert task.status == TaskStatus.FAILED
        stored = manager.db.get_task(task.task_id)
        assert stored is not None
        assert stored.status == TaskStatus.FAILED
        assert stored.error_message and "SECRET" not in stored.error_message


# --- UI hardening --------------------------------------------------------------------


def test_untrusted_labels_render_as_plain_text() -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QLabel

    from uniload_ui.details_panel import DetailsPanel

    _app = QApplication.instance() or QApplication([])
    panel = DetailsPanel()
    labels = panel.findChildren(QLabel)
    assert labels
    assert all(label.textFormat() == Qt.TextFormat.PlainText for label in labels)
    del _app


def test_second_instance_is_refused(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from PySide6.QtWidgets import QApplication

    from uniload_ui.v13_app import _acquire_single_instance_lock

    _app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    first = _acquire_single_instance_lock()
    assert first is not None
    try:
        assert _acquire_single_instance_lock() is None
    finally:
        first.unlock()
    again = _acquire_single_instance_lock()
    assert again is not None
    again.unlock()
    del _app


@pytest.mark.parametrize("content", [b"", b"\0" * 40])
def test_a_lock_damaged_by_a_power_cut_does_not_stop_the_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: bytes
) -> None:
    monkeypatch.setattr(app_module, "get_local_data_dir", lambda: tmp_path)
    (tmp_path / "uniload.lock").write_bytes(content)
    lock = app_module._acquire_single_instance_lock()
    assert lock is not None
    lock.unlock()


def test_a_closed_data_folder_is_not_taken_for_a_running_program(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_module, "get_local_data_dir", lambda: tmp_path / "missing")
    with pytest.raises(OSError, match="missing"):
        app_module._acquire_single_instance_lock()

"""Downloads that the browser hands over: its login, files that only it gets, the link field."""

from __future__ import annotations

import http.cookiejar
import sqlite3
import threading
import time
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from uniload_core.browser_file import BrowserFile, BrowserFileState, Wish
from uniload_core.config import CoreConfig
from uniload_core.engines import DownloadController
from uniload_core.i18n import tr
from uniload_core.manager import DownloadManager
from uniload_core.models import RequestContext, SiteCookie, TaskStatus
from uniload_core.security import SSRFBlockedError
from uniload_core.settings import AppSettings
from uniload_core.site_session import cookies_for, fill_cookie_jar
from uniload_ui import messages, v13_app
from uniload_ui.add_dialog import AddDownloadDialog
from uniload_ui.browser_login import BrowserLogin
from uniload_ui.browser_page import BrowserPage, BrowserSession
from uniload_ui.v13_app import UniLoadV13Window
from uniload_ui.workers import DownloadRequest

_FILE = b"z" * 50_000
_SECRET = "s3cret-value"


class _Handler(BaseHTTPRequestHandler):
    """/private.zip needs a login, /page is a page, /closed refuses, /open.zip is for all."""

    seen: list[dict[str, str]]

    def log_message(self, *_args: object) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        self.seen.append({name.lower(): value for name, value in self.headers.items()})
        is_member = f"sid={_SECRET}" in self.headers.get("Cookie", "")
        if self.path.startswith("/closed"):
            self.send_error(403)
            return
        is_file = self.path == "/open.zip" or (self.path == "/private.zip" and is_member)
        body = _FILE if is_file else b"<html><title>Page</title><p>Hello</p></html>"
        self.send_response(200)
        self.send_header("Content-Type", "application/zip" if is_file else "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def seen(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, str]]:
    requests: list[dict[str, str]] = []
    monkeypatch.setattr(_Handler, "seen", requests, raising=False)
    return requests


@pytest.fixture
def site(seen: list[dict[str, str]]) -> Iterator[str]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()
    httpd.server_close()


class SignedInPage(BrowserPage):
    """Knows the cookies of a signed-in user and nothing else."""

    def read_session(self, done: Callable[[BrowserSession], None]) -> None:
        cookies = (
            SiteCookie("sid", _SECRET, "127.0.0.1"),
            SiteCookie("other", "x", ".elsewhere.example"),
        )
        done(BrowserSession(cookies, "Browser/1"))


def _wait(app: QApplication, is_done: Callable[[], bool], seconds: float = 20) -> None:
    until = time.monotonic() + seconds
    while not is_done():
        assert time.monotonic() < until
        app.processEvents()
        time.sleep(0.01)


@pytest.fixture
def qt_app() -> QApplication:
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


def _open_manager(folder: Path) -> DownloadManager:
    settings = AppSettings(
        video_dir=folder / "video", music_dir=folder / "music", files_dir=folder / "files"
    )
    manager = DownloadManager(
        config=CoreConfig(allow_private_ips=True), base_data_dir=folder / "data"
    )
    manager.apply_settings(settings)
    return manager


@pytest.fixture
def window(
    qt_app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[UniLoadV13Window]:
    for name in ("info", "warning", "critical"):
        monkeypatch.setattr(messages, name, lambda *_args, **_options: None)
    monkeypatch.setattr(messages, "confirm_destructive", lambda *_args, **_options: True)
    monkeypatch.setattr(v13_app, "get_local_data_dir", lambda: tmp_path)
    manager = _open_manager(tmp_path)
    main = UniLoadV13Window(manager)
    monkeypatch.setattr(main._login, "_open_page", SignedInPage)
    main.show()
    yield main
    _wait(qt_app, lambda: main.close() or main._active_worker is None)
    main.deleteLater()
    manager.close()


# --- Login ------------------------------------------------------------------------------


def test_cookies_go_only_to_the_sites_of_the_download() -> None:
    cookies = [
        SiteCookie("site", "1", ".example.com"),
        SiteCookie("host", "1", "www.example.com"),
        SiteCookie("files", "1", ".files.example.com"),
        SiteCookie("fake", "1", ".notexample.com"),
        SiteCookie("other", "1", "other.example"),
    ]
    chosen = cookies_for(cookies, "https://cdn.example.net/a", "https://www.example.com/page")
    assert [cookie.name for cookie in chosen] == ["site", "host", "files"]
    assert cookies_for(cookies, "https://cdn.example.net/a", None) == ()


@pytest.mark.parametrize(
    ("address", "names"),
    [
        ("https://example.com/", {"site", "host", "safe"}),
        ("http://example.com/", {"site", "host"}),
        # Python, unlike curl, also sends the cookies of a host to its subdomains
        ("https://a.example.com/", {"site", "host", "safe"}),
        ("https://example.org/", set()),
    ],
)
def test_jar_keeps_the_rules_of_the_browser(address: str, names: set[str]) -> None:
    jar = http.cookiejar.CookieJar()
    fill_cookie_jar(
        jar,
        [
            SiteCookie("site", "1", ".example.com"),
            SiteCookie("host", "1", "example.com"),
            SiteCookie("safe", "1", ".example.com", secure=True),
        ],
    )
    request = urllib.request.Request(address)
    jar.add_cookie_header(request)
    sent = request.get_header("Cookie") or ""
    assert {part.split("=")[0] for part in sent.split("; ") if part} == names


def test_download_uses_the_login_and_leaves_no_trace_of_it(
    qt_app: QApplication,
    window: UniLoadV13Window,
    site: str,
    seen: list[dict[str, str]],
    tmp_path: Path,
) -> None:
    context = RequestContext(referer=f"{site}/page", title="Lesson", from_browser=True)
    window.start_single_download(DownloadRequest(f"{site}/private.zip", context=context))
    _wait(qt_app, lambda: window._active_worker is None)
    (task,) = window.manager.list_history()
    assert task.status is TaskStatus.COMPLETED, task.error_message
    assert task.target_path is not None and task.target_path.read_bytes() == _FILE
    assert (task.page_url, task.page_title) == (f"{site}/page", "Lesson")
    assert {request["user-agent"] for request in seen} == {"Browser/1"}
    assert {request["cookie"] for request in seen} == {f"sid={_SECRET}"}
    assert not any("sec-ch-ua" in request for request in seen)
    for path in (tmp_path / "data").rglob("*"):
        assert not path.is_file() or _SECRET.encode() not in path.read_bytes(), path


def test_waiting_download_takes_the_login_after_a_restart(
    qt_app: QApplication, window: UniLoadV13Window, site: str
) -> None:
    manager = window.manager
    context = RequestContext(referer=f"{site}/page", from_browser=True)
    (task,) = manager.enqueue([f"{site}/private.zip"], context=context)
    window._held = [task.task_id]
    window._continue_held()
    _wait(qt_app, lambda: window._active_worker is None)
    row = manager.get_task(task.task_id)
    assert row is not None and row.status is TaskStatus.COMPLETED, row


def test_login_that_nobody_answers_does_not_hold_a_cancelled_download(
    qt_app: QApplication, tmp_path: Path
) -> None:
    class SilentPage(BrowserPage):
        def read_session(self, done: Callable[[BrowserSession], None]) -> None:
            pass

    login = BrowserLogin(tmp_path / "browser", SilentPage, lambda: True)
    controller = DownloadController()
    context = RequestContext(from_browser=True)
    answers: list[RequestContext] = []
    thread = threading.Thread(
        target=lambda: answers.append(login.add_to(context, "https://a.example/", controller))
    )
    thread.start()
    qt_app.processEvents()
    controller.request_cancel()
    thread.join(2)
    assert answers == [context]


def test_history_of_an_older_version_gets_the_new_columns(tmp_path: Path) -> None:
    with _open_manager(tmp_path) as manager:
        manager.enqueue(["https://a.example/a.zip"])
        path = manager.paths.db_path
    with closing(sqlite3.connect(path)) as raw:
        raw.execute("ALTER TABLE tasks DROP COLUMN page_url")
        raw.execute("ALTER TABLE tasks DROP COLUMN page_title")
        raw.execute("PRAGMA user_version = 3")
        raw.commit()
    with _open_manager(tmp_path) as manager:
        (task,) = manager.list_history()
        assert task.page_url is None
        context = RequestContext(from_browser=True)
        (added,) = manager.enqueue(["https://a.example/b.zip"], context=context)
        row = manager.get_task(added.task_id)
        assert row is not None and row.page_url == ""


# --- Files that only the browser gets ----------------------------------------------------


class FakeBrowser:
    """The browser's side of a file; the test says how far it is."""

    def __init__(self, address: str, size: int = len(_FILE)) -> None:
        self.calls: list[str] = []
        self.file = BrowserFile(
            "Отчёт.zip",
            address,
            size,
            "application/zip",
            begin=lambda path: self.calls.append(path.name),
            refuse=lambda: self.calls.append("refuse"),
            stop=lambda: self.calls.append("stop"),
        )

    def write(self, data: bytes) -> None:
        assert self.file.path is not None
        self.file.path.write_bytes(data)
        self.file.received = len(data)

    def finish(self) -> None:
        self.write(_FILE)
        self.file.state = BrowserFileState.DONE

    def request(self) -> DownloadRequest:
        context = RequestContext(from_browser=True)
        return DownloadRequest(self.file.address, context=context, browser_file=self.file)


def test_file_of_the_browser_is_an_ordinary_download(
    qt_app: QApplication, window: UniLoadV13Window, site: str
) -> None:
    browser = FakeBrowser(f"{site}/once")
    window.start_single_download(browser.request())
    (task,) = window.manager.list_history()
    assert task.filename == "Отчёт.zip"
    browser.write(_FILE[:20_000])
    _wait(qt_app, lambda: window._active_downloaded == 20_000)
    window.toggle_pause_active()
    _wait(qt_app, lambda: browser.file.wish is Wish.PAUSE)
    window.toggle_pause_active()
    _wait(qt_app, lambda: browser.file.wish is Wish.GO_ON)
    browser.finish()
    _wait(qt_app, lambda: window._active_worker is None)
    row = window.manager.get_task(task.task_id)
    assert row is not None and row.status is TaskStatus.COMPLETED, row
    assert row.target_path is not None
    assert row.target_path.name == "Отчёт.zip"
    assert row.target_path.read_bytes() == _FILE
    assert row.sha256
    assert not window.manager.staging_dir_of(task.task_id).exists()


def test_browser_downloads_while_the_row_waits_and_stops_when_it_is_removed(
    qt_app: QApplication, window: UniLoadV13Window, site: str
) -> None:
    first, second, third = (FakeBrowser(f"{site}/{name}") for name in "abc")
    for browser in (first, second, third):
        window.start_single_download(browser.request())
    assert second.calls == ["browser.tmp"]
    second.finish()
    window.delete_task_by_id(window._queue[1])
    assert third.calls[-1] == "stop"
    assert third.file.wish is Wish.CANCEL
    first.finish()
    _wait(qt_app, lambda: window._active_worker is None)
    tasks = window.manager.list_history()
    assert [task.status for task in tasks] == [TaskStatus.COMPLETED] * 2


def test_cancel_and_failure_of_a_file_of_the_browser(
    qt_app: QApplication, window: UniLoadV13Window, site: str
) -> None:
    browser = FakeBrowser(f"{site}/once")
    window.start_single_download(browser.request())
    browser.write(b"half")
    _wait(qt_app, lambda: window._active_downloaded == 4)
    window.cancel_active_download()
    _wait(qt_app, lambda: browser.file.wish is Wish.CANCEL)
    browser.file.state = BrowserFileState.FAILED
    _wait(qt_app, lambda: window._active_worker is None)
    (task,) = window.manager.list_history()
    assert task.status is TaskStatus.CANCELLED
    assert not window.manager.staging_dir_of(task.task_id).exists()

    failing = FakeBrowser(f"{site}/page")
    window.start_single_download(failing.request())
    failing.file.state = BrowserFileState.FAILED
    _wait(qt_app, lambda: window._active_worker is None)
    failed = next(t for t in window.manager.list_history() if t.status is TaskStatus.FAILED)
    assert failed.error_message == tr("core.turbo.browser_failed")
    # The link alone gives a page, which must not be taken for the file
    window.retry_task_by_id(failed.task_id)
    _wait(qt_app, lambda: window._active_worker is None)
    row = window.manager.get_task(failed.task_id)
    assert row is not None and row.error_message == tr("core.turbo.page_instead")


async def test_browser_does_not_bring_files_from_the_home_network(tmp_path: Path) -> None:
    with DownloadManager(base_data_dir=tmp_path / "data") as manager:
        browser = FakeBrowser("http://192.168.1.1/config.bin")
        browser.file.stop = lambda: None
        browser.file.start(tmp_path)
        browser.write(b"half")
        browser.file.state = BrowserFileState.DONE
        (task,) = manager.enqueue([browser.file.address])
        with pytest.raises(SSRFBlockedError):
            await manager._turbo.take_from_browser(task, browser.file, DownloadController())
        assert browser.file.path is not None
        assert not browser.file.path.exists()


def test_no_room_for_a_file_of_the_browser(
    qt_app: QApplication, window: UniLoadV13Window, site: str
) -> None:
    browser = FakeBrowser(f"{site}/once", size=10**17)
    window.start_single_download(browser.request())
    assert browser.calls == ["refuse"]
    _wait(qt_app, lambda: window._active_worker is None)
    (task,) = window.manager.list_history()
    assert task.status is TaskStatus.FAILED


async def test_complete_file_of_the_browser_outlives_the_program(tmp_path: Path) -> None:
    with _open_manager(tmp_path) as manager:
        (task,) = manager.enqueue(
            ["https://a.example/once"], context=RequestContext(from_browser=True)
        )
        browser = FakeBrowser("https://a.example/once")
        manager.describe_browser_file(task, browser.file)
        browser.file.start(manager.staging_dir_of(task.task_id))
        browser.finish()
        browser.file.keep()
    with _open_manager(tmp_path) as manager:
        done = await manager.download_single(task.url, task_id=task.task_id)
        assert done.status is TaskStatus.COMPLETED, done.error_message
        assert done.target_path is not None and done.target_path.read_bytes() == _FILE


# --- Link field ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "opens"),
    [
        ("/open.zip", "dialog"),
        ("/page", "browser"),
        ("/closed", "browser"),
        ("", "browser"),
        (":1/nothing", "dialog"),
    ],
)
def test_link_field_decides_what_opens(
    qt_app: QApplication,
    window: UniLoadV13Window,
    site: str,
    monkeypatch: pytest.MonkeyPatch,
    path: str,
    opens: str,
) -> None:
    opened: list[str] = []

    def run_dialog(dialog: QWidget) -> int:
        assert isinstance(dialog, AddDownloadDialog)
        opened.append("dialog")
        assert (dialog._probe is not None) == (path == "/open.zip")
        return int(QDialog.DialogCode.Rejected)

    def open_browser(text: str) -> bool:
        assert text == typed
        opened.append("browser")
        return True

    monkeypatch.setattr(messages, "run_dialog", run_dialog)
    monkeypatch.setattr(window, "_open_browser", open_browser)
    typed = "http://127.0.0.1:1/nothing" if path.startswith(":") else site + path
    window.quick_url_input.setText(typed)
    window.btn_add.click()
    if path:
        window.btn_add.click()  # Impatience does not open two windows
    _wait(qt_app, lambda: bool(opened))
    assert opened == [opens]
    assert window.quick_url_input.text() == ("" if opens == "browser" else typed)


def test_changed_link_field_forgets_the_check(window: UniLoadV13Window, site: str) -> None:
    window.quick_url_input.setText(f"{site}/open.zip")
    window.btn_add.click()
    worker = window._link_check
    assert worker is not None
    window.quick_url_input.textEdited.emit("x")
    assert window._link_check is None
    window._on_link_checked(worker, "x", None)  # A late answer opens nothing

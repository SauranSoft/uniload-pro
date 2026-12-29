"""The built-in browser: typed addresses, tabs, keyboard and the button on the main window."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from uniload_core.database import TaskDatabase
from uniload_core.i18n import tr
from uniload_core.manager import DownloadManager
from uniload_core.web_address import DEFAULT_HOME_PAGE, address_to_open
from uniload_ui import browser_window, messages, v13_app, webview2
from uniload_ui.browser_page import BrowserPage, PermissionRequest, PopupRequest
from uniload_ui.browser_window import BrowserWindow
from uniload_ui.v13_app import UniLoadV13Window


@pytest.fixture
def qt_app() -> QApplication:
    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


class FakePage(BrowserPage):
    """A page without an engine that writes down what it is told."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.calls: list[tuple[object, ...]] = []

    def open(self, address: str) -> None:
        self.calls.append(("open", address))
        self.address = address
        self.address_changed.emit(address)

    def go_back(self) -> None:
        self.calls.append(("back",))

    def go_forward(self) -> None:
        self.calls.append(("forward",))

    def reload(self) -> None:
        self.calls.append(("reload",))

    def stop(self) -> None:
        self.calls.append(("stop",))

    def search(self, text: str, *, backwards: bool = False) -> None:
        self.calls.append(("find", text, backwards))

    def set_zoom(self, percent: int) -> None:
        self.zoom = percent
        self.zoom_changed.emit(percent)

    def say(self, text: str) -> None:
        self.calls.append(("say", text))

    def shut_down(self) -> None:
        self.calls.append(("shut_down",))


@pytest.fixture
def db(tmp_path: Path) -> Iterator[TaskDatabase]:
    database = TaskDatabase(tmp_path / "browser.sqlite3")
    yield database
    database.close()


@pytest.fixture
def spoken(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    said: list[str] = []
    monkeypatch.setattr(browser_window, "announce", lambda _widget, text: said.append(text))
    return said


@pytest.fixture
def window(
    qt_app: QApplication, db: TaskDatabase, tmp_path: Path, spoken: list[str]
) -> Iterator[BrowserWindow]:
    browser = BrowserWindow(db, tmp_path / "browser", FakePage)
    browser.open_tab()
    browser.show()
    browser.activateWindow()
    browser.focus_address()
    qt_app.processEvents()
    yield browser
    browser.close()
    browser.deleteLater()


def _page(window: BrowserWindow) -> FakePage:
    page = window.page
    assert isinstance(page, FakePage)
    return page


@pytest.mark.parametrize(
    ("typed", "address"),
    [
        ("https://example.com/a?b=1#c", "https://example.com/a?b=1#c"),
        ("example.com", "https://example.com"),
        ("example.com/видео", "https://example.com/видео"),
        ("http://example.com", "http://example.com"),
        (
            "кошки и собаки",
            (
                "https://duckduckgo.com/?q=%D0%BA%D0%BE%D1%88%D0%BA%D0%B8+%D0%B8+"
                "%D1%81%D0%BE%D0%B1%D0%B0%D0%BA%D0%B8"
            ),
        ),
        ("c++ & c#", "https://duckduckgo.com/?q=c%2B%2B+%26+c%23"),
        (
            "что такое example.com",
            (
                "https://duckduckgo.com/?q=%D1%87%D1%82%D0%BE+"
                "%D1%82%D0%B0%D0%BA%D0%BE%D0%B5+example.com"
            ),
        ),
        ("javascript:alert(1)", "https://duckduckgo.com/?q=javascript%3Aalert%281%29"),
        ("file:///C:/Windows", "https://duckduckgo.com/?q=file%3A%2F%2F%2FC%3A%2FWindows"),
        ("https://", "https://duckduckgo.com/?q=https%3A%2F%2F"),
        ("http://[bad", "https://duckduckgo.com/?q=http%3A%2F%2F%5Bbad"),
        ("   ", None),
    ],
)
def test_typed_text_becomes_an_address_or_a_search(typed: str, address: str | None) -> None:
    assert address_to_open(typed) == address


def test_another_search_engine_is_used_and_an_unknown_one_is_not() -> None:
    assert address_to_open("a b", "bing") == "https://www.bing.com/search?q=a+b"
    assert address_to_open("a b", "gone") == "https://duckduckgo.com/?q=a+b"


def test_first_tab_opens_the_home_page(window: BrowserWindow) -> None:
    assert _page(window).calls == [("open", DEFAULT_HOME_PAGE)]
    assert window.address.text() == DEFAULT_HOME_PAGE


def test_enter_in_the_address_field_opens_the_page_and_gives_it_the_keyboard(
    window: BrowserWindow,
) -> None:
    window.focus_address()
    window.address.setText("example.com")
    QTest.keyClick(window.address, Qt.Key.Key_Return)
    assert _page(window).calls[-1] == ("open", "https://example.com")
    assert _page(window).hasFocus()


def test_typed_address_is_not_lost_when_the_page_changes(window: BrowserWindow) -> None:
    window.focus_address()
    QTest.keyClicks(window.address, "exam")
    _page(window).open("https://redirected.example/")
    assert window.address.text() == "exam"


def test_tabs_and_pages_stay_together(window: BrowserWindow) -> None:
    first = _page(window)
    window.open_tab("example.com")
    second = _page(window)
    assert second is not first
    window._step_tab(1)
    assert _page(window) is first
    window.close_tab(0)
    assert _page(window) is second
    assert ("shut_down",) in first.calls
    assert window.tabs.count() == window.pages.count() == 1
    assert window.address.text() == "https://example.com"


def test_the_page_speaks_while_it_has_the_keyboard(
    window: BrowserWindow, spoken: list[str]
) -> None:
    page = _page(window)
    page.setFocus()
    page.certificate_refused.emit("bad.example")
    assert page.calls[-1] == ("say", tr("browser.certificate", host="bad.example"))
    assert spoken == []


def test_closing_a_tab_from_the_address_field_names_the_next_one(
    window: BrowserWindow, spoken: list[str]
) -> None:
    first = _page(window)
    first.title = "Mail & news"
    first.title_changed.emit(first.title)
    window.new_tab()
    window.close_current_tab()
    assert spoken == ["Mail & news"]


def test_closing_the_last_tab_closes_the_window(window: BrowserWindow) -> None:
    ended: list[bool] = []
    window.closed.connect(lambda: ended.append(True))
    page = _page(window)
    window.close_current_tab()
    assert ended == [True]
    assert not window.isVisible()
    assert page.calls.count(("shut_down",)) == 1


def test_title_of_a_site_cannot_break_the_tab(window: BrowserWindow) -> None:
    page = _page(window)
    page.title = "A & B\n" + "x" * 200
    page.title_changed.emit(page.title)
    text = window.tabs.tabText(0)
    assert text.startswith("A && B x")
    assert len(text) < 70
    assert window.windowTitle().startswith("A & B x")


def test_every_window_key_is_passed_on_by_the_page(window: BrowserWindow) -> None:
    page = _page(window)
    known = set(webview2._KEY_NAMES.values())
    for sequence in page.window_shortcuts:
        key = "+" if sequence.endswith("++") else sequence.rsplit("+", 1)[-1]
        assert key in known, sequence
    page.shortcut_pressed.emit("Ctrl+T")
    assert window.tabs.count() == 2
    assert window.address.hasFocus()


def test_f6_goes_between_the_page_and_the_address(window: BrowserWindow) -> None:
    page = _page(window)
    page.setFocus()
    window.switch_area()
    assert window.address.hasFocus()
    window.switch_area()
    assert page.hasFocus()


def test_tab_leaves_the_page_at_both_ends(window: BrowserWindow) -> None:
    page = _page(window)
    page.setFocus()
    page.left.emit(True)
    assert window.tabs.hasFocus()
    page.setFocus()
    page.left.emit(False)
    assert window.address.hasFocus()


def test_back_button_does_not_take_the_keyboard_with_it(window: BrowserWindow) -> None:
    page = _page(window)
    page.can_go_back = True
    page.history_changed.emit()
    window.btn_back.setFocus()
    page.can_go_back = False
    page.history_changed.emit()
    assert not window.btn_back.isEnabled()
    assert window.btn_reload.hasFocus()


def test_reload_button_stops_a_loading_page(window: BrowserWindow) -> None:
    page = _page(window)
    page.is_loading = True
    page.loading_changed.emit(True)
    assert window.btn_reload.text() == tr("browser.stop")
    window.btn_reload.click()
    assert page.calls[-1] == ("stop",)
    page.is_loading = False
    page.loading_changed.emit(False)
    window.btn_reload.click()
    assert page.calls[-1] == ("reload",)


def test_search_in_the_page_tells_the_result(
    qt_app: QApplication, window: BrowserWindow, spoken: list[str]
) -> None:
    page = _page(window)
    window.open_find()
    assert window.find_text.hasFocus()
    window.find_text.setText("cat")
    QTest.keyClick(window.find_text, Qt.Key.Key_Return)
    assert page.calls[-1] == ("find", "cat", False)
    page.found.emit(1, 4)
    page.found.emit(1, 5)
    QTest.qWait(250)
    assert spoken == [tr("browser.find.result", number=1, count=5)]
    QTest.keyClick(window.find_text, Qt.Key.Key_Escape)
    assert not window.find_bar.isVisible()
    assert page.calls[-1] == ("find", "", False)
    assert page.hasFocus()


def test_zoom_goes_in_steps_and_is_spoken(window: BrowserWindow, spoken: list[str]) -> None:
    page = _page(window)
    window._step_zoom(1)
    assert page.zoom == 110
    window._step_zoom(-1)
    window._step_zoom(-1)
    assert page.zoom == 90
    window._step_zoom(0)
    assert page.zoom == 100
    assert spoken[-1] == tr("browser.zoom", percent=100)


def test_window_of_a_site_opens_as_a_tab_only_after_a_click(
    window: BrowserWindow, spoken: list[str]
) -> None:
    shown: list[BrowserPage] = []
    refused: list[bool] = []

    def ask(is_wanted: bool) -> None:
        request = PopupRequest(
            "https://login.example/", is_wanted, shown.append, lambda: refused.append(True)
        )
        _page(window).popup_requested.emit(request)

    ask(False)
    assert (shown, refused, window.tabs.count()) == ([], [True], 1)
    assert spoken == [tr("browser.popup_refused")]
    ask(True)
    assert shown == [_page(window)]
    # The engine opens the address itself, or the page would lose the one that opened it
    assert _page(window).calls == []
    _page(window).close_requested.emit()
    assert window.tabs.count() == 1


def test_devices_are_given_only_after_a_yes(
    window: BrowserWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    questions: list[str] = []
    answers: list[bool] = []

    def answer(_parent: object, _title: str, text: str, **_options: object) -> bool:
        questions.append(text)
        return len(questions) == 2

    monkeypatch.setattr(messages, "ask_yes_no", answer)
    for device in ("microphone", "camera"):
        _page(window).permission_requested.emit(
            PermissionRequest("example.com", device, answers.append)
        )
    assert answers == [False, True]
    assert "example.com" in questions[0]
    assert tr("browser.device.microphone") in questions[0]


def test_refused_certificate_and_failed_page_are_spoken(
    window: BrowserWindow, spoken: list[str]
) -> None:
    _page(window).certificate_refused.emit("bad.example")
    _page(window).load_failed.emit("https://gone.example/x")
    assert spoken == [
        tr("browser.certificate", host="bad.example"),
        tr("browser.load_failed", host="gone.example"),
    ]


def test_crash_of_the_engine_closes_the_window(
    window: BrowserWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown: list[str] = []
    monkeypatch.setattr(messages, "warning", lambda _parent, _title, text: shown.append(text))
    _page(window).crashed.emit(True)
    assert shown == [tr("browser.engine_crashed")]
    assert not window.isVisible()


@pytest.fixture
def main_window(
    qt_app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, spoken: list[str]
) -> Iterator[UniLoadV13Window]:
    monkeypatch.setattr(
        v13_app,
        "BrowserWindow",
        lambda db, data_dir: BrowserWindow(db, data_dir, FakePage),
    )
    monkeypatch.setattr(v13_app, "get_local_data_dir", lambda: tmp_path)
    manager = DownloadManager(base_data_dir=tmp_path / "appdata")
    main = UniLoadV13Window(manager, owns_manager=False)
    main.show()
    yield main
    main.close()
    main.deleteLater()
    manager.close()


def test_browser_button_is_next_to_download_and_opens_the_link(
    main_window: UniLoadV13Window,
) -> None:
    assert main_window.btn_add.nextInFocusChain() is main_window.btn_browser
    assert main_window.btn_browser.nextInFocusChain() is main_window.btn_import
    main_window.quick_url_input.setText("example.com")
    main_window.btn_browser.click()
    browser = main_window._browser
    assert browser is not None
    assert _page(browser).calls == [("open", "https://example.com")]
    assert main_window.quick_url_input.text() == ""

    main_window.btn_browser.click()
    assert main_window._browser is browser
    assert browser.tabs.count() == 1
    browser.close()
    assert main_window._browser is None


def test_browser_closes_with_the_program(main_window: UniLoadV13Window) -> None:
    main_window.btn_browser.click()
    browser = main_window._browser
    assert browser is not None
    page = _page(browser)
    main_window.close()
    assert page.calls[-1] == ("shut_down",)


def test_missing_engine_is_explained(
    main_window: UniLoadV13Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(_self: BrowserWindow) -> None:
        raise webview2.WebViewError("none")

    shown: list[str] = []
    monkeypatch.setattr(BrowserWindow, "start", fail)
    monkeypatch.setattr(messages, "warning", lambda _parent, _title, text: shown.append(text))
    main_window.quick_url_input.setText("example.com")
    main_window.btn_browser.click()
    assert shown == [tr("browser.no_engine")]
    assert main_window._browser is None
    assert main_window.quick_url_input.text() == "example.com"


@pytest.mark.skipif(sys.platform != "win32", reason="The engine is a part of Windows")
def test_interfaces_of_the_engine_are_built_in_memory() -> None:
    files = set(webview2._ASSETS.iterdir())
    api = webview2._api()
    assert api.ICoreWebView2_28 is not None
    # Code that another program could change must never be loaded from a cache folder
    assert sys.modules["comtypes.gen"].__path__ == [str(webview2._ASSETS)]
    assert set(webview2._ASSETS.iterdir()) == files

"""The built-in browser: typed addresses, tabs, keyboard and the button on the main window."""

from __future__ import annotations

import dataclasses
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from uniload_core.browser_file import BrowserFile
from uniload_core.engines import DownloadController
from uniload_core.i18n import tr
from uniload_core.manager import DownloadManager
from uniload_core.media_find import NetworkReply
from uniload_core.models import (
    EngineKind,
    MediaCategory,
    MediaFormat,
    ProbeResult,
    RequestContext,
    SiteCookie,
)
from uniload_core.places import Places
from uniload_core.settings import load_settings
from uniload_core.web_address import DEFAULT_HOME_PAGE, address_to_open
from uniload_core.webview_setup import WebViewSetupError
from uniload_ui import (
    browser_window,
    media_watch,
    messages,
    v13_app,
    webview2,
    webview_setup_dialog,
)
from uniload_ui.add_dialog import AddDownloadDialog
from uniload_ui.browser_data_dialog import BrowserDataDialog
from uniload_ui.browser_page import (
    BrowserData,
    BrowserPage,
    BrowserSession,
    FileOffer,
    PermissionRequest,
    PopupRequest,
)
from uniload_ui.browser_window import BrowserWindow
from uniload_ui.found_dialog import FoundDialog
from uniload_ui.places_dialog import PlacesDialog
from uniload_ui.settings_dialog import SettingsDialog
from uniload_ui.v13_app import UniLoadV13Window
from uniload_ui.webview_setup_dialog import WebViewSetupDialog
from uniload_ui.workers import DownloadRequest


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
        self.cookies: tuple[SiteCookie, ...] = ()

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

    def read_session(self, done: Callable[[BrowserSession], None]) -> None:
        self.calls.append(("read_session",))
        done(BrowserSession(self.cookies, "Browser/1"))

    def rest(self) -> None:
        self.calls.append(("rest",))

    def save_passwords(self, is_on: bool) -> None:
        self.saves_passwords = is_on

    def clear_data(self, kinds: frozenset[BrowserData], done: Callable[[bool], None]) -> None:
        self.calls.append(("clear", kinds))
        done(True)

    def shut_down(self) -> None:
        self.calls.append(("shut_down",))


@pytest.fixture
def manager(tmp_path: Path) -> Iterator[DownloadManager]:
    with DownloadManager(base_data_dir=tmp_path / "browser-data") as opened:
        yield opened


@pytest.fixture
def spoken(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    said: list[str] = []
    monkeypatch.setattr(browser_window, "announce", lambda _widget, text: said.append(text))
    return said


@pytest.fixture
def window(
    qt_app: QApplication, manager: DownloadManager, tmp_path: Path, spoken: list[str]
) -> Iterator[BrowserWindow]:
    browser = BrowserWindow(manager, tmp_path / "browser", FakePage)
    browser.open_tab()
    browser.show()
    browser.activateWindow()
    browser.focus_address()
    qt_app.processEvents()
    yield browser
    browser.close()
    browser.deleteLater()


def _wait(is_done: Callable[[], bool]) -> None:
    for _ in range(250):
        if is_done():
            return
        QTest.qWait(20)
    raise AssertionError("It took too long")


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
        lambda manager, data_dir, login: BrowserWindow(manager, data_dir, FakePage, login),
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


def test_login_of_a_closed_browser_stays_for_the_queue(main_window: UniLoadV13Window) -> None:
    main_window.btn_browser.click()
    browser = main_window._browser
    assert browser is not None
    page = _page(browser)
    context = RequestContext(from_browser=True)
    (task,) = main_window.manager.enqueue(["https://site.example/a.zip"], context=context)
    main_window._held = [task.task_id]
    browser.close()
    assert page.calls[-1] == ("rest",)
    assert main_window._page_with_login() is page
    main_window._forget_waiting([task.task_id])
    QTest.qWait(20)
    assert page.calls[-1] == ("shut_down",)
    assert main_window._page_with_login() is None


def test_results_reach_the_user_in_the_browser(
    main_window: UniLoadV13Window, monkeypatch: pytest.MonkeyPatch, spoken: list[str]
) -> None:
    monkeypatch.setattr(v13_app, "announce", lambda _widget, text: spoken.append(text))
    boxes: list[str] = []
    monkeypatch.setattr(messages, "info", lambda _parent, title, _text: boxes.append(title))
    monkeypatch.setattr(v13_app, "play_ui_sound", lambda _name: None)
    main_window.btn_browser.click()
    browser = main_window._browser
    assert browser is not None
    monkeypatch.setattr(browser, "isActiveWindow", lambda: True)
    main_window._report("Done", "2 files", is_problem=False)
    assert boxes == []
    assert browser.lbl_status.text() == "Done. 2 files"
    assert spoken.count("Done. 2 files") == 1
    monkeypatch.setattr(browser, "isActiveWindow", lambda: False)
    main_window._report("Done", "2 files", is_problem=False)
    assert boxes == ["Done"]


# --- Bookmarks, history and settings ------------------------------------------------------


def test_bookmark_of_the_page_is_added_and_removed(
    window: BrowserWindow, spoken: list[str]
) -> None:
    page = _page(window)
    page.open("https://news.example/")
    page.title = "News"
    window.toggle_bookmark()
    window._show_menu_state()
    assert window.action_bookmark.text().startswith(tr("browser.bookmark.remove"))
    assert [place.title for place in window._places.bookmarks()] == ["News"]
    window.toggle_bookmark()
    assert window._places.bookmarks() == []
    assert spoken == [tr("browser.bookmark.added"), tr("browser.bookmark.removed")]


def test_menu_opens_at_its_first_command(window: BrowserWindow) -> None:
    menu = window.btn_menu.menu()
    # Nothing to save on an empty page, so the first command is off
    _page(window).address = "about:blank"
    menu.popup(window.pos())
    _wait(lambda: menu.activeAction() is not None)
    assert menu.activeAction() is menu.actions()[1]
    menu.close()


def test_visited_pages_are_in_the_history_and_open_from_it(
    window: BrowserWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = _page(window)
    for name in ("first", "second"):
        page.open(f"https://{name}.example/")
        page.visited.emit()
        page.title = name
        page.title_changed.emit(name)
    page.open("https://failed.example/")

    def choose(dialog: PlacesDialog) -> int:
        assert dialog.list.count() == 2
        assert dialog.list.item(0).text().startswith("second, second.example")
        dialog.search.setText("FIRST")
        assert dialog.list.count() == 1
        return int(QDialog.DialogCode.Accepted)

    monkeypatch.setattr(messages, "run_dialog", choose)
    window.show_history()
    assert page.calls[-1] == ("open", "https://first.example/")
    assert page.hasFocus()


def test_places_are_deleted_with_the_keyboard(
    qt_app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    places = Places(tmp_path)
    for name in ("a", "b", "c"):
        places.add_visit(f"https://{name}.example/", "")
    dialog = PlacesDialog(places, is_history=True)
    dialog.show()
    dialog.activateWindow()
    qt_app.processEvents()
    dialog.list.setFocus()
    dialog.list.setCurrentRow(1)
    QTest.keyClick(dialog.list, Qt.Key.Key_Delete)
    assert [place.address for place in places.visits()] == [
        "https://c.example/",
        "https://a.example/",
    ]
    assert dialog.chosen == "https://a.example/"
    monkeypatch.setattr(messages, "confirm_destructive", lambda *_args, **_options: True)
    dialog.btn_delete_all.click()
    assert places.visits() == []
    assert not dialog.btn_open.isEnabled()
    assert dialog.btn_close.hasFocus()
    dialog.close()
    assert not PlacesDialog(places, is_history=False).btn_delete_all.isVisibleTo(dialog)


def test_browser_follows_the_settings(window: BrowserWindow, manager: DownloadManager) -> None:
    page = _page(window)
    assert not page.saves_passwords
    settings = dataclasses.replace(manager.settings, search_engine="bing", saves_passwords=True)
    manager.apply_settings(settings)
    window.apply_settings()
    assert page.saves_passwords
    window.go_home()
    assert page.address == "https://www.bing.com/"
    window.address.setText("a b")
    window._on_address_entered()
    assert page.address == "https://www.bing.com/search?q=a+b"
    manager.apply_settings(dataclasses.replace(settings, home_page="https://home.example/"))
    window.new_tab()
    assert _page(window).address == "https://home.example/"


def test_risk_for_the_account_is_told_once(
    window: BrowserWindow, manager: DownloadManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown: list[str] = []
    monkeypatch.setattr(messages, "warning", lambda _parent, _title, text: shown.append(text))
    page = _page(window)
    page.open("https://accounts.google.com.evil.example/")
    for _ in range(2):
        page.open("https://accounts.google.com/v3/signin")
        QTest.qWait(10)
    assert shown == [tr("browser.account_warning")]
    assert manager.db.get_setting("browser.account_warned") == "1"


def test_browser_settings_are_checked_and_saved(
    main_window: UniLoadV13Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown: list[str] = []
    monkeypatch.setattr(messages, "warning", lambda _parent, _title, text: shown.append(text))

    def edit(dialog: SettingsDialog) -> int:
        assert dialog.section_list.currentItem().text() == tr("settings.section.browser")
        dialog.edit_home_page.setText("not an address")
        dialog.btn_ok.click()
        assert dialog.result_settings is None
        assert shown == [tr("settings.browser.home.wrong")]
        dialog.edit_home_page.setText("home.example")
        dialog.combo_search.setCurrentIndex(dialog.combo_search.findData("google"))
        dialog.check_shares_login.setChecked(False)
        dialog.check_saves_passwords.setChecked(True)
        dialog.btn_ok.click()
        return dialog.result()

    monkeypatch.setattr(messages, "run_dialog", edit)
    main_window.btn_browser.click()
    browser = main_window._browser
    assert browser is not None
    browser.settings_requested.emit()
    saved = load_settings(main_window.manager.db)
    assert saved.home_page == saved.start_address == "https://home.example"
    assert (saved.search_engine, saved.shares_login, saved.saves_passwords) == (
        "google",
        False,
        True,
    )
    assert _page(browser).saves_passwords


def test_login_stays_in_the_browser_if_the_user_wants_it(main_window: UniLoadV13Window) -> None:
    main_window.btn_browser.click()
    assert main_window._browser is not None
    page = _page(main_window._browser)
    manager = main_window.manager
    manager.apply_settings(dataclasses.replace(manager.settings, shares_login=False))
    context = RequestContext(from_browser=True)
    controller = DownloadController()
    assert main_window._login.add_to(context, "https://a.example/", controller) is context
    assert ("read_session",) not in page.calls
    (task,) = manager.enqueue(["https://site.example/a.zip"], context=context)
    main_window._held = [task.task_id]
    assert not main_window._needs_login()


def test_chosen_data_of_the_browser_is_erased(
    main_window: UniLoadV13Window, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    main_window.btn_browser.click()
    assert main_window._browser is not None
    page = _page(main_window._browser)
    page.visited.emit()
    places = Places(tmp_path / "browser")
    assert places.visits()
    shown: list[str] = []
    monkeypatch.setattr(messages, "info", lambda _parent, _title, text: shown.append(text))

    def clear(dialog: BrowserDataDialog) -> int:
        assert not dialog.boxes[BrowserData.SITES].isChecked()
        assert not dialog.boxes[BrowserData.PASSWORDS].isChecked()
        dialog.boxes[BrowserData.SITES].setChecked(True)
        dialog.boxes[BrowserData.CACHE].setChecked(False)
        dialog.btn_clear.click()
        return dialog.result()

    monkeypatch.setattr(messages, "run_dialog", clear)
    main_window._clear_browser(main_window)
    assert page.calls[-1] == ("clear", frozenset({BrowserData.HISTORY, BrowserData.SITES}))
    assert places.visits() == []
    assert shown == [tr("browser.clear.done")]


def test_missing_engine_is_offered(
    main_window: UniLoadV13Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    is_installed = False

    def start(_self: BrowserWindow) -> None:
        if not is_installed:
            raise webview2.WebViewMissingError("none")

    def install(dialog: WebViewSetupDialog) -> int:
        nonlocal is_installed
        is_installed = answer
        return int(QDialog.DialogCode.Accepted if answer else QDialog.DialogCode.Rejected)

    monkeypatch.setattr(BrowserWindow, "start", start)
    monkeypatch.setattr(messages, "run_dialog", install)
    monkeypatch.setattr(v13_app, "runtime_version", lambda: "1.0" if is_installed else None)
    main_window.quick_url_input.setText("example.com")
    answer = False
    main_window.btn_browser.click()
    assert main_window._browser is None
    assert main_window.quick_url_input.text() == "example.com"
    answer = True
    main_window.btn_browser.click()
    assert main_window._browser is not None
    assert _page(main_window._browser).address == "https://example.com"


def test_setup_window_tells_about_a_failure_and_can_be_tried_again(
    qt_app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown: list[str] = []
    errors = ["No connection"]

    def install(_folder: Path, progress: Callable[[str], None], _monitor: object) -> None:
        progress("working")
        if errors:
            raise WebViewSetupError(errors.pop())

    monkeypatch.setattr(webview_setup_dialog, "install_webview", install)
    monkeypatch.setattr(messages, "warning", lambda _parent, _title, text: shown.append(text))
    dialog = WebViewSetupDialog(tmp_path)
    dialog.show()
    dialog.btn_install.click()
    assert not dialog.btn_close.isEnabled()
    _wait(lambda: bool(shown))
    assert shown == ["No connection"]
    assert dialog.btn_install.isEnabled()
    dialog.btn_install.click()
    _wait(lambda: not dialog.isVisible())
    assert dialog.result() == QDialog.DialogCode.Accepted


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


@pytest.mark.parametrize("is_enabled", [True, False])
def test_page_under_an_opening_dialog_leaves_the_focus_alone(
    monkeypatch: pytest.MonkeyPatch, is_enabled: bool
) -> None:
    moved: list[int] = []
    user32 = SimpleNamespace(IsWindowEnabled=lambda _handle: is_enabled)
    monkeypatch.setattr(webview2, "_windll", lambda _name: user32)
    page = SimpleNamespace(
        window=lambda: SimpleNamespace(winId=lambda: 1),
        _controller=SimpleNamespace(MoveFocus=moved.append),
        _focus_timer=SimpleNamespace(start=lambda: None),
    )
    webview2.WebPage._move_focus(page, 0)  # type: ignore[arg-type]
    assert moved == ([0] if is_enabled else [])


@pytest.mark.skipif(sys.platform != "win32", reason="The engine is a part of Windows")
def test_interfaces_of_the_engine_are_built_in_memory() -> None:
    files = set(webview2._ASSETS.iterdir())
    api = webview2._api()
    assert api.ICoreWebView2_28 is not None
    # Code that another program could change must never be loaded from a cache folder
    assert sys.modules["comtypes.gen"].__path__ == [str(webview2._ASSETS)]
    assert set(webview2._ASSETS.iterdir()) == files


# --- Downloads from pages ---------------------------------------------------------------

_MB = 1024 * 1024


def _reply(url: str, mime: str = "video/mp4", size: int = 50 * _MB) -> NetworkReply:
    return NetworkReply(
        url=url,
        status=206,
        resource_type="Media",
        headers={"content-range": f"bytes 0-99/{size}"},
        content_type=mime,
        referer="https://site.example/page",
    )


class FakeInspector:
    """Stands for the workers that ask servers; answers when the test says so."""

    made: list[FakeInspector]

    def __init__(self, _manager: object, url: str, **options: object) -> None:
        self.url, self.options, self.is_cancelled = url, options, False
        self.probe_ready, self.probe_failed = FakeSignal(), FakeSignal()
        self.made.append(self)

    def start(self) -> None:
        pass

    def cancel(self) -> None:
        self.is_cancelled = True


class FakeSignal:
    def __init__(self) -> None:
        self._slots: list[Callable[..., None]] = []

    def connect(self, slot: Callable[..., None]) -> None:
        self._slots.append(slot)

    def emit(self, *args: object) -> None:
        for slot in self._slots:
            slot(*args)


@pytest.fixture
def inspectors(monkeypatch: pytest.MonkeyPatch) -> list[FakeInspector]:
    made: list[FakeInspector] = []
    monkeypatch.setattr(FakeInspector, "made", made, raising=False)
    monkeypatch.setattr(browser_window, "InspectWorker", FakeInspector)
    monkeypatch.setattr(media_watch, "PageInspectWorker", FakeInspector)
    return made


@pytest.fixture
def requested(window: BrowserWindow) -> list[DownloadRequest]:
    asked: list[DownloadRequest] = []
    window.download_requested.connect(asked.append)
    return asked


def _file_probe(url: str, size: int | None) -> ProbeResult:
    return ProbeResult(
        source_url=url,
        final_url=url,
        engine=EngineKind.TURBO,
        category=MediaCategory.FILE,
        filename="a.zip",
        site_key="site.example",
        total_bytes=size,
    )


def _video_probe(url: str) -> ProbeResult:
    video = MediaFormat("137", "1080p (MP4)", "mp4", MediaCategory.VIDEO, height=1080, width=1920)
    return ProbeResult(
        source_url=url,
        final_url=url,
        engine=EngineKind.MEDIA,
        category=MediaCategory.VIDEO,
        filename="Кот.mp4",
        site_key="Youtube",
        title="Кот",
        duration_sec=635,
        formats=[video],
    )


def test_download_button_lights_up_and_the_first_find_is_spoken_once(
    window: BrowserWindow, spoken: list[str]
) -> None:
    page = _page(window)
    assert not window.btn_download.isEnabled()
    assert window.btn_download.text() == tr("browser.download")
    page.reply_seen.emit(_reply("https://cdn.example/a.mp4"))
    page.reply_seen.emit(_reply("https://cdn.example/b.mp4"))
    assert window.btn_download.isEnabled()
    assert window.btn_download.text() == tr("browser.download.found", count=2)
    assert spoken == [tr("browser.download.found", count=1)]
    page.document_changed.emit()
    assert not window.btn_download.isEnabled()
    page.reply_seen.emit(_reply("https://cdn.example/c.mp4"))
    assert spoken == [tr("browser.download.found", count=1)] * 2


def test_button_belongs_to_the_tab_in_front(window: BrowserWindow, spoken: list[str]) -> None:
    first = _page(window)
    window.open_tab("example.com")
    first.reply_seen.emit(_reply("https://cdn.example/a.mp4"))
    assert not window.btn_download.isEnabled()
    assert spoken == []
    window.tabs.setCurrentIndex(0)
    assert window.btn_download.isEnabled()


def test_keyboard_reaches_the_lit_button_and_does_not_get_lost_with_it(
    window: BrowserWindow,
) -> None:
    page = _page(window)
    page.reply_seen.emit(_reply("https://cdn.example/a.mp4"))
    page.setFocus()
    window.switch_area()
    assert window.btn_download.hasFocus()
    window.switch_area()
    assert window.address.hasFocus()
    page.left.emit(True)
    assert window.btn_download.hasFocus()
    page.document_changed.emit()
    assert page.hasFocus()


def test_chosen_file_goes_to_the_downloads_with_its_referer(
    window: BrowserWindow, requested: list[DownloadRequest], monkeypatch: pytest.MonkeyPatch
) -> None:
    lines: list[str] = []

    def choose(dialog: FoundDialog) -> int:
        lines.extend(dialog.list.item(row).text() for row in range(dialog.list.count()))
        dialog.list.setCurrentRow(1)
        return int(FoundDialog.DialogCode.Accepted)

    monkeypatch.setattr(messages, "run_dialog", choose)
    page = _page(window)
    page.reply_seen.emit(_reply("https://cdn.example/a.mp4?token=1"))
    page.reply_seen.emit(_reply("https://cdn.example/b.mp3", "audio/mpeg", 5 * _MB))
    window.btn_download.click()
    assert [line.split(", ")[0] for line in lines] == ["a.mp4", "b.mp3"]
    assert "MP3" in lines[1] and "5.0" in lines[1]
    (request,) = requested
    assert request.url == "https://cdn.example/b.mp3"
    assert request.context is not None
    assert request.context.referer == "https://site.example/page"


def test_video_of_a_known_site_is_offered_with_its_qualities(
    window: BrowserWindow,
    inspectors: list[FakeInspector],
    requested: list[DownloadRequest],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = _page(window)
    page.open("https://www.youtube.com/watch?v=aqz-KE-bpKQ")
    window._watches[page]._ask_about_page()
    (worker,) = inspectors
    probe = _video_probe(worker.url)
    worker.probe_ready.emit(probe)
    assert window.btn_download.isEnabled()
    lines: list[str] = []

    def run(dialog: QDialog) -> int:
        if isinstance(dialog, FoundDialog):
            lines.append(dialog.list.item(0).text())
        else:
            assert isinstance(dialog, AddDownloadDialog)
            assert dialog.combo_format.count() == 2
            dialog._accept_download()
        return int(QDialog.DialogCode.Accepted)

    monkeypatch.setattr(messages, "run_dialog", run)
    window.btn_download.click()
    assert lines[0].startswith("Кот, ")
    assert "1080p, 10:35" in lines[0]
    assert requested[0].probe is probe
    assert len(inspectors) == 1


def test_next_video_of_the_same_document_replaces_the_previous_one(
    window: BrowserWindow, inspectors: list[FakeInspector]
) -> None:
    page = _page(window)
    page.open("https://www.youtube.com/watch?v=aqz-KE-bpKQ")
    watch = window._watches[page]
    watch._ask_about_page()
    page.open("https://www.youtube.com/watch?v=bbbbbbbbbbb")
    assert inspectors[0].is_cancelled
    inspectors[0].probe_ready.emit(_video_probe("https://late.example/"))
    assert watch.items == []
    watch._ask_about_page()
    inspectors[1].probe_ready.emit(_video_probe(inspectors[1].url))
    assert len(watch.items) == 1


def test_players_of_other_sites_are_asked_about_after_the_page(
    window: BrowserWindow, inspectors: list[FakeInspector]
) -> None:
    page = _page(window)
    page.open("https://blog.example/post")
    first, second = "https://ads.example/1", "https://www.youtube.com/embed/aqz-KE-bpKQ"
    for address in (first, second, first, "about:blank"):
        page.frame_opened.emit(address)
    assert inspectors == []
    watch = window._watches[page]
    watch._ask_about_page()
    inspectors[0].probe_failed.emit("")
    inspectors[1].probe_failed.emit("")
    inspectors[2].probe_ready.emit(_video_probe(second))
    assert [worker.url for worker in inspectors] == ["https://blog.example/post", first, second]
    (item,) = watch.items
    assert item.referer == "https://blog.example/post"
    assert watch.probe_of(item) is not None
    page.document_changed.emit()
    assert watch.items == []


def _offer(
    url: str, calls: list[str], *, size: int | None = 100, is_form: bool = False
) -> FileOffer:
    def hand_over(address: str) -> BrowserFile:
        calls.append("hand_over")
        return BrowserFile("a.zip", address, size)

    return FileOffer(url, "a.zip", size, is_form, lambda: calls.append("refuse"), hand_over)


def test_file_of_a_site_goes_to_the_queue_if_the_program_gets_the_same(
    window: BrowserWindow, inspectors: list[FakeInspector], requested: list[DownloadRequest]
) -> None:
    calls: list[str] = []
    url = "https://site.example/a.zip"
    _page(window).file_offered.emit(_offer(url, calls))
    assert calls == []
    inspectors[0].probe_ready.emit(_file_probe(url, 100))
    assert calls == ["refuse"]
    (request,) = requested
    assert request.url == url
    assert request.browser_file is None
    assert request.context is not None and request.context.from_browser


@pytest.mark.parametrize("answer", ["other size", "page", "refused", "blob", "form"])
def test_file_that_only_the_browser_gets_goes_to_the_queue_too(
    window: BrowserWindow,
    inspectors: list[FakeInspector],
    requested: list[DownloadRequest],
    spoken: list[str],
    answer: str,
) -> None:
    calls: list[str] = []
    url = "https://site.example/a.zip"
    page = _page(window)
    page.open("https://site.example/page")
    if answer == "blob":
        page.file_offered.emit(_offer("blob:https://site.example/1", calls))
    else:
        page.file_offered.emit(_offer(url, calls, is_form=answer == "form"))
    if answer in {"blob", "form"}:
        assert inspectors == []
    elif answer == "refused":
        inspectors[0].probe_failed.emit("403")
    else:
        is_page = answer == "page"
        inspectors[0].probe_ready.emit(_video_probe(url) if is_page else _file_probe(url, 7))
    assert calls == ["hand_over"]
    (request,) = requested
    assert request.url == ("https://site.example/page" if answer == "blob" else url)
    assert request.browser_file is not None
    assert request.browser_file.address == request.url
    assert tr("browser.download.added") in spoken


def test_closed_tab_stays_until_its_file_is_complete(window: BrowserWindow) -> None:
    window.open_tab("example.com")
    page = _page(window)
    page.has_files = True
    window.close_current_tab()
    assert window.tabs.count() == 1
    assert page.calls[-1] == ("rest",)
    page.document_changed.emit()  # The empty page that comes instead
    page.address_changed.emit("about:blank")
    ended: list[bool] = []
    window.released.connect(lambda: ended.append(True))
    window.close()
    assert window.is_in_use
    assert window.isHidden()
    assert window.testAttribute(Qt.WidgetAttribute.WA_WState_Created)  # The engine needs it
    page.has_files = False
    page.files_ended.emit()
    assert not window.is_in_use
    QTest.qWait(20)
    assert page.calls[-1] == ("shut_down",)
    assert ended == [True]


def test_request_of_the_browser_starts_in_the_main_window(
    main_window: UniLoadV13Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[DownloadRequest] = []
    monkeypatch.setattr(main_window, "start_single_download", asked.append)
    main_window.btn_browser.click()
    assert main_window._browser is not None
    request = DownloadRequest(url="https://site.example/a.zip")
    main_window._browser.download_requested.emit(request)
    assert asked == [request]

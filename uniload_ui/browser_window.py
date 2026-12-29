"""The browser window: tabs, address field, search in the page."""

from __future__ import annotations

import logging
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Final

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QKeySequence, QMoveEvent, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QStackedWidget,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from uniload_core.config import APP_NAME
from uniload_core.i18n import tr
from uniload_core.manager import DownloadManager
from uniload_core.media_find import FoundKind, FoundMedia
from uniload_core.models import EngineKind, ProbeResult, RequestContext
from uniload_core.places import Places
from uniload_core.web_address import address_to_open, is_web_address
from uniload_ui import messages
from uniload_ui.add_dialog import AddDownloadDialog
from uniload_ui.browser_page import BrowserPage, FileOffer, PermissionRequest, PopupRequest
from uniload_ui.found_dialog import FoundDialog
from uniload_ui.help_window import TOPIC_BROWSER, open_help
from uniload_ui.icons import icon, on_accent_icon
from uniload_ui.media_watch import MediaWatch
from uniload_ui.places_dialog import PlacesDialog
from uniload_ui.theme import scaled, text_scale
from uniload_ui.webview2 import WebEnvironment, WebPage
from uniload_ui.widgets import FlowLayout, IconLineEdit, announce, describe_button
from uniload_ui.window_place import restore_place, save_place
from uniload_ui.workers import DownloadRequest, InspectWorker, LoginSource

logger = logging.getLogger(__name__)

_GEOMETRY_KEY: Final[str] = "browser.geometry"
_WARNED_KEY: Final[str] = "browser.account_warned"
# Whoever signs in here signs in to YouTube as well
_GOOGLE_LOGIN: Final[str] = "accounts.google.com"
# From this text size on the address field gets a row of its own
_WRAP_TEXT_SCALE: Final[float] = 1.5
_MAX_TAB_TEXT: Final[int] = 60
# The browser waits so long for the program to check a file; then it gets the file itself
_FILE_CHECK_MS: Final[int] = 15_000
_ZOOM_STEPS: Final[tuple[int, ...]] = (25, 50, 75, 90, 100, 110, 125, 150, 175, 200, 250, 300, 400)


def _host(address: str) -> str:
    try:
        return urllib.parse.urlsplit(address).hostname or ""
    except ValueError:
        return ""


def _one_line(text: str) -> str:
    """Make a title from a site fit for a tab: no line breaks and no keys marked with &."""
    line = " ".join(text.split())
    if len(line) > _MAX_TAB_TEXT:
        line = f"{line[:_MAX_TAB_TEXT]}…"
    return line.replace("&", "&&")


class BrowserWindow(QWidget):
    """A window of its own, so that the downloads stay in sight."""

    closed = Signal()
    released = Signal()  # The queue does not need the closed window any more
    download_requested = Signal(object)  # DownloadRequest
    settings_requested = Signal()

    def __init__(
        self,
        manager: DownloadManager,
        data_dir: Path,
        make_page: Callable[[QWidget], BrowserPage] | None = None,
        login: LoginSource | None = None,
    ) -> None:
        super().__init__()
        self._manager = manager
        self._login = login
        # Closed tabs whose file is not complete yet: the engine downloads only with its page
        self._resting: set[BrowserPage] = set()
        # Sites forget many logins when the last page is closed, but the queue may need them
        self.needs_login: Callable[[], bool] = lambda: False
        self._login_page: BrowserPage | None = None
        self._watches: dict[BrowserPage, MediaWatch] = {}
        self._environment: WebEnvironment | None = None
        if make_page is None:
            self._environment = WebEnvironment(data_dir, self._on_engine_failed)
        self._make_page = make_page
        self._is_closing = False
        self._was_maximized = False
        self._places = Places(data_dir)
        self._is_warned = manager.db.get_setting(_WARNED_KEY) is not None
        self._build_ui()
        self._bind_shortcuts()
        self.setWindowTitle(self._window_title(""))
        self.resize(scaled(1160), scaled(780))
        restore_place(self, manager.db, _GEOMETRY_KEY)

    def start(self) -> None:
        """Start the engine. Raises WebViewError if there is none."""
        if self._environment is not None:
            self._environment.start()

    # Layout

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.bar = QFrame()
        self.bar.setObjectName("CommandBar")
        bar_layout = QVBoxLayout(self.bar)
        bar_layout.setContentsMargins(10, 6, 10, 6)
        bar_layout.setSpacing(6)

        tab_row = QHBoxLayout()
        self.tabs = QTabBar()
        self.tabs.setAccessibleName(tr("browser.tabs"))
        self.tabs.setTabsClosable(True)
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.setElideMode(Qt.TextElideMode.ElideRight)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        tab_row.addWidget(self.tabs, 1)
        self.btn_new_tab = self._button("browser.new_tab", "Ctrl+T", self.new_tab)
        tab_row.addWidget(self.btn_new_tab)
        bar_layout.addLayout(tab_row)

        self.btn_back = self._button("browser.back", "Alt+Left", self.go_back)
        self.btn_forward = self._button("browser.forward", "Alt+Right", self.go_forward)
        self.btn_reload = self._button("browser.reload", "F5", self.reload_or_stop)
        self.btn_home = self._button("browser.home", "Alt+Home", self.go_home)
        self.address = IconLineEdit(icon("search"))
        self.address.setPlaceholderText(tr("browser.address"))
        self.address.setAccessibleName(tr("browser.address"))
        self.address.setAccessibleDescription(tr("browser.address.description"))
        self.address.returnPressed.connect(self._on_address_entered)
        self.btn_menu = self._build_menu()
        buttons = (self.btn_back, self.btn_forward, self.btn_reload, self.btn_home)
        if text_scale() < _WRAP_TEXT_SCALE:
            row = QHBoxLayout()
            row.setSpacing(6)
            for button in buttons:
                row.addWidget(button)
            row.addWidget(self.address, 1)
            row.addWidget(self.btn_menu)
            bar_layout.addLayout(row)
        else:
            flow = FlowLayout()
            for button in buttons:
                flow.addWidget(button)
            flow.addWidget(self.btn_menu)
            bar_layout.addLayout(flow)
            bar_layout.addWidget(self.address)
        layout.addWidget(self.bar)
        layout.addWidget(self._build_find_bar())

        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 1)

        self.bottom = QFrame()
        self.bottom.setObjectName("CommandBar")
        bottom_row = QHBoxLayout(self.bottom)
        bottom_row.setContentsMargins(10, 4, 10, 4)
        self.lbl_status = QLabel("")
        self.lbl_status.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_status.setWordWrap(True)
        self.btn_download = QPushButton(tr("browser.download"))
        self.btn_download.setObjectName("PrimaryButton")
        self.btn_download.setIcon(on_accent_icon("download"))
        describe_button(self.btn_download, tr("browser.download.accessible"))
        self.btn_download.setEnabled(False)
        self.btn_download.clicked.connect(self.show_found)
        bottom_row.addWidget(self.btn_download)
        bottom_row.addWidget(self.lbl_status, 1)
        layout.addWidget(self.bottom)

    def _build_menu(self) -> QPushButton:
        button = QPushButton(tr("browser.menu"))
        menu = QMenu(button)
        self.action_bookmark = menu.addAction("", self.toggle_bookmark)
        self.action_bookmark.setText(self._with_key("browser.bookmark.add", "Ctrl+D"))
        menu.addAction(self._with_key("browser.bookmarks", "Ctrl+Shift+O"), self.show_bookmarks)
        menu.addAction(self._with_key("browser.history", "Ctrl+H"), self.show_history)
        menu.addSeparator()
        menu.addAction(tr("browser.settings"), self.settings_requested.emit)
        menu.addAction(self._with_key("browser.help", "F1"), self.show_help)
        menu.aboutToShow.connect(self._show_menu_state)
        button.setMenu(menu)
        return button

    @staticmethod
    def _with_key(key: str, shortcut: str) -> str:
        """Name the keys beside the text; the window itself listens to them."""
        return f"{tr(key)}\t{shortcut}"

    def _show_menu_state(self) -> None:
        page = self.page
        address = page.address if page is not None else ""
        is_saved = self._places.is_bookmark(address)
        self.action_bookmark.setText(
            self._with_key(f"browser.bookmark.{'remove' if is_saved else 'add'}", "Ctrl+D")
        )
        self.action_bookmark.setEnabled(is_web_address(address))
        QTimer.singleShot(0, self._select_first_command)

    def _select_first_command(self) -> None:
        """Say that the menu is open: until something is selected, a screen reader is silent."""
        menu = self.btn_menu.menu()
        if menu.isVisible() and menu.activeAction() is None:
            first = next(action for action in menu.actions() if action.isEnabled())
            menu.setActiveAction(first)

    def _build_find_bar(self) -> QFrame:
        self.find_bar = QFrame()
        self.find_bar.setObjectName("CommandBar")
        row = QHBoxLayout(self.find_bar)
        row.setContentsMargins(10, 4, 10, 4)
        self.find_text = IconLineEdit(icon("search"))
        self.find_text.setPlaceholderText(tr("browser.find"))
        self.find_text.setAccessibleName(tr("browser.find"))
        self.find_text.returnPressed.connect(self.find_next)
        row.addWidget(self.find_text, 1)
        self.lbl_found = QLabel("")
        row.addWidget(self.lbl_found)
        self.btn_find_previous = self._button(
            "browser.find.previous", "Shift+F3", self.find_previous
        )
        self.btn_find_next = self._button("browser.find.next", "F3", self.find_next)
        self.btn_find_close = self._button("browser.find.close", "Esc", self.close_find)
        for button in (self.btn_find_previous, self.btn_find_next, self.btn_find_close):
            row.addWidget(button)
        escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self.find_bar)
        escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        escape.activated.connect(self.close_find)
        self.find_bar.setVisible(False)
        return self.find_bar

    def _button(self, key: str, shortcut: str, action: Callable[[], None]) -> QPushButton:
        button = QPushButton(tr(key))
        describe_button(button, shortcut)
        button.setToolTip(f"{tr(key)} ({shortcut})")
        button.clicked.connect(lambda: action())
        return button

    def _bind_shortcuts(self) -> None:
        """Keys that work in the whole window; the page passes them on while it is in use."""
        self._commands: dict[str, Callable[[], None]] = {
            "Ctrl+T": self.new_tab,
            "Ctrl+W": self.close_current_tab,
            "Ctrl+Tab": lambda: self._step_tab(1),
            "Ctrl+Shift+Tab": lambda: self._step_tab(-1),
            "Ctrl+L": self.focus_address,
            "F6": self.switch_area,
            "Shift+F6": self.switch_area,
            "Alt+Left": self.go_back,
            "Alt+Right": self.go_forward,
            "Alt+Home": self.go_home,
            "F5": self.reload,
            "Ctrl+R": self.reload,
            "Ctrl+F": self.open_find,
            "F3": self.find_next,
            "Shift+F3": self.find_previous,
            "Ctrl++": lambda: self._step_zoom(1),
            "Ctrl+=": lambda: self._step_zoom(1),
            "Ctrl+Shift+=": lambda: self._step_zoom(1),
            "Ctrl+-": lambda: self._step_zoom(-1),
            "Ctrl+0": lambda: self._step_zoom(0),
            "F11": self.toggle_full_screen,
            "Ctrl+D": self.toggle_bookmark,
            "Ctrl+Shift+O": self.show_bookmarks,
            "Ctrl+H": self.show_history,
            "F1": self.show_help,
        }
        for sequence, action in self._commands.items():
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(action)

    # Tabs

    @property
    def page(self) -> BrowserPage | None:
        """The tab in front."""
        widget = self.pages.currentWidget()
        return widget if isinstance(widget, BrowserPage) else None

    def _page_at(self, index: int) -> BrowserPage | None:
        widget = self.pages.widget(index)
        return widget if isinstance(widget, BrowserPage) else None

    def _add_page(self) -> BrowserPage:
        """Add an empty tab and show it. Tabs and pages have the same numbers."""
        if self._make_page is not None:
            page = self._make_page(self)
        else:
            assert self._environment is not None
            page = WebPage(self._environment, self)
        page.setAccessibleName(tr("browser.page"))
        watch = MediaWatch(page, self._manager, self._login)
        watch.changed.connect(lambda: self._show_found_count(page))
        self._watches[page] = watch
        page.file_offered.connect(lambda offer: self._on_file(page, offer))
        page.window_shortcuts = frozenset(self._commands)
        page.shortcut_pressed.connect(self._on_page_shortcut)
        page.left.connect(self._on_page_left)
        page.address_changed.connect(lambda _text: self._show_page_state(page))
        page.history_changed.connect(lambda: self._show_page_state(page))
        page.loading_changed.connect(lambda _on: self._on_loading(page))
        page.title_changed.connect(lambda _text: self._show_title(page))
        page.title_changed.connect(lambda text: self._places.name_visit(page.address, text))
        page.visited.connect(lambda: self._places.add_visit(page.address, page.title))
        page.address_changed.connect(self._warn_about_account)
        page.save_passwords(self._manager.settings.saves_passwords)
        page.load_failed.connect(
            lambda address: self.tell(tr("browser.load_failed", host=_host(address) or address))
        )
        page.certificate_refused.connect(
            lambda host: self.tell(tr("browser.certificate", host=host))
        )
        page.popup_requested.connect(self._on_popup)
        page.permission_requested.connect(self._on_permission)
        page.close_requested.connect(lambda: self._close_page(page))
        page.crashed.connect(lambda is_whole: self._on_crashed(page, is_whole))
        page.full_screen_changed.connect(self._show_full_screen)
        page.found.connect(self._on_found)
        page.zoom_changed.connect(lambda percent: self.tell(tr("browser.zoom", percent=percent)))
        index = self.pages.addWidget(page)
        self.tabs.addTab(tr("browser.new_tab"))
        self.tabs.setCurrentIndex(index)
        self._show_page(index)
        return page

    def open_tab(self, text: str = "") -> None:
        """Open an address, or search for a text, in a new tab; without a text the home page."""
        page = self._add_page()
        page.open(self._address_to_open(text) or self.home_page)
        page.setFocus()

    def new_tab(self) -> None:
        self._add_page().open(self.home_page)
        self.focus_address()

    def close_current_tab(self) -> None:
        self.close_tab(self.pages.currentIndex())

    def close_tab(self, index: int) -> None:
        page = self._page_at(index)
        if page is not None:
            self._close_page(page)

    def _close_page(self, page: BrowserPage) -> None:
        index = self.pages.indexOf(page)
        if index < 0:
            return
        if self.pages.count() == 1:
            self.close()
            return
        had_focus = page.isAncestorOf(self.focusWidget() or self) or page.hasFocus()
        self.pages.removeWidget(page)
        self.tabs.removeTab(index)
        self._shut_down(page)
        self._show_page(self.tabs.currentIndex())
        if had_focus and self.page is not None:
            self.page.setFocus()
        else:
            self._say_tab()

    def _shut_down(self, page: BrowserPage, *, keep: bool = False) -> None:
        self._watches.pop(page).stop()
        if keep or page.has_files:
            self._resting.add(page)
            page.files_ended.connect(lambda: self._let_go(page))
            page.rest()
            return
        page.shut_down()
        page.deleteLater()

    def _let_go(self, page: BrowserPage) -> None:
        if page not in self._resting or page is self._login_page or page.has_files:
            return
        self._resting.remove(page)
        # Not from inside a call of the page
        QTimer.singleShot(0, page.shut_down)
        QTimer.singleShot(0, page.deleteLater)
        if not self._resting:
            QTimer.singleShot(0, self.released.emit)

    @property
    def is_in_use(self) -> bool:
        """Tell if the queue still needs a closed window: for a file or for its login."""
        return bool(self._resting)

    @property
    def resting_page(self) -> BrowserPage | None:
        """A page of a closed window that still knows the login."""
        return next(iter(self._resting), None)

    def release_login(self) -> None:
        """No download will ask for the login any more."""
        page, self._login_page = self._login_page, None
        if page is not None:
            self._let_go(page)

    def stop_files(self) -> None:
        """The program ends: nobody waits for the files any more."""
        for page in self._resting:
            page.shut_down()
        self._resting.clear()

    def _step_tab(self, step: int) -> None:
        count = self.tabs.count()
        if count < 2:
            return
        page = self.page
        in_page = page is not None and page.hasFocus()
        self.tabs.setCurrentIndex((self.tabs.currentIndex() + step) % count)
        if in_page and self.page is not None:
            self.page.setFocus()
        else:
            self._say_tab()

    def _on_tab_changed(self, index: int) -> None:
        if index < self.pages.count():
            self._show_page(index)

    def _show_page(self, index: int) -> None:
        page = self._page_at(index)
        if page is None:
            return
        self.pages.setCurrentIndex(index)
        if self.find_bar.isVisible():
            self.find_bar.setVisible(False)
        self.lbl_status.clear()
        # What was typed belongs to the tab that was in front
        self.address.setText(page.address)
        self._show_page_state(page)
        self._show_title(page)
        self._show_found_count(page)

    # State of the page

    def _show_page_state(self, page: BrowserPage) -> None:
        if page is not self.page:
            return
        if not (self.address.hasFocus() and self.address.isModified()):
            self.address.setText(page.address)
        # A button that goes grey while it has the keyboard would lose it
        for button, is_on, other in (
            (self.btn_back, page.can_go_back, self.btn_forward),
            (self.btn_forward, page.can_go_forward, self.btn_back),
        ):
            if not is_on and button.hasFocus():
                (other if other.isEnabled() else self.btn_reload).setFocus()
            button.setEnabled(is_on)
        self.btn_reload.setText(tr("browser.stop" if page.is_loading else "browser.reload"))

    def _on_loading(self, page: BrowserPage) -> None:
        if page is self.page:
            self.lbl_status.setText(tr("browser.loading") if page.is_loading else "")
        self._show_page_state(page)

    def _show_title(self, page: BrowserPage) -> None:
        index = self.pages.indexOf(page)
        title = page.title or _host(page.address) or tr("browser.new_tab")
        self.tabs.setTabText(index, _one_line(title))
        self.tabs.setTabToolTip(index, "")
        if page is self.page:
            self.setWindowTitle(self._window_title(title))

    @staticmethod
    def _window_title(title: str) -> str:
        name = f"{tr('browser.name')} {APP_NAME}"
        return f"{' '.join(title.split())} - {name}" if title else name

    def tell(self, text: str) -> None:
        """Show a message and have a screen reader speak it, also in the page."""
        self.lbl_status.setText(text)
        self._say(text)

    def _say(self, text: str) -> None:
        page = self.page
        if page is not None and page.hasFocus():
            page.say(text)
        else:
            announce(self, text)

    def _say_tab(self) -> None:
        self._say(self.tabs.tabText(self.tabs.currentIndex()).replace("&&", "&"))

    # Bookmarks, history and settings

    @property
    def home_page(self) -> str:
        return self._manager.settings.start_address

    def _address_to_open(self, text: str) -> str | None:
        return address_to_open(text, self._manager.settings.search_engine)

    def apply_settings(self) -> None:
        """Tell the open pages what the user has changed in the settings."""
        for page in self._watches:
            page.save_passwords(self._manager.settings.saves_passwords)

    def toggle_bookmark(self) -> None:
        page = self.page
        if page is None or not is_web_address(page.address):
            return
        if self._places.is_bookmark(page.address):
            is_done = self._places.remove_bookmark(page.address)
            key = "removed"
        else:
            is_done = self._places.add_bookmark(page.address, page.title)
            key = "added"
        self.tell(tr(f"browser.bookmark.{key}" if is_done else "browser.bookmark.failed"))

    def show_bookmarks(self) -> None:
        self._show_places(is_history=False)

    def show_history(self) -> None:
        self._show_places(is_history=True)

    def _show_places(self, *, is_history: bool) -> None:
        dialog = PlacesDialog(self._places, is_history=is_history, parent=self)
        is_chosen = messages.run_dialog(dialog) == PlacesDialog.DialogCode.Accepted
        page = self.page
        if is_chosen and dialog.chosen is not None and page is not None and not self._is_closing:
            page.open(dialog.chosen)
            page.setFocus()

    def show_help(self) -> None:
        open_help(self, TOPIC_BROWSER)

    def _warn_about_account(self, address: str) -> None:
        """Say once what a login means for downloads from YouTube."""
        is_login = _host(address) == _GOOGLE_LOGIN
        if self._is_warned or not is_login or not self._manager.settings.shares_login:
            return
        self._is_warned = True
        # Not from inside a call of the page
        QTimer.singleShot(0, self._show_account_warning)

    def _show_account_warning(self) -> None:
        if self._is_closing:
            return
        self._manager.db.set_setting(_WARNED_KEY, "1")
        messages.warning(self, tr("browser.name"), tr("browser.account_warning"))

    # Commands

    def _on_address_entered(self) -> None:
        address = self._address_to_open(self.address.text())
        page = self.page
        if address is None or page is None:
            return
        self.address.setModified(False)
        page.open(address)
        page.setFocus()

    def go_back(self) -> None:
        if self.page is not None and self.page.can_go_back:
            self.page.go_back()

    def go_forward(self) -> None:
        if self.page is not None and self.page.can_go_forward:
            self.page.go_forward()

    def go_home(self) -> None:
        if self.page is not None:
            self.page.open(self.home_page)
            self.page.setFocus()

    def reload(self) -> None:
        if self.page is not None:
            self.page.reload()

    def reload_or_stop(self) -> None:
        if self.page is not None and self.page.is_loading:
            self.page.stop()
        else:
            self.reload()

    def _step_zoom(self, step: int) -> None:
        page = self.page
        if page is None:
            return
        if step > 0:
            percent = next((z for z in _ZOOM_STEPS if z > page.zoom), _ZOOM_STEPS[-1])
        elif step < 0:
            percent = next((z for z in reversed(_ZOOM_STEPS) if z < page.zoom), _ZOOM_STEPS[0])
        else:
            percent = 100
        if percent == page.zoom:
            self.tell(tr("browser.zoom", percent=percent))
        else:
            page.set_zoom(percent)

    # Search in the page

    def open_find(self) -> None:
        self.find_bar.setVisible(True)
        self.find_text.setFocus()
        self.find_text.selectAll()

    def find_next(self) -> None:
        self._find(backwards=False)

    def find_previous(self) -> None:
        self._find(backwards=True)

    def _find(self, *, backwards: bool) -> None:
        text = self.find_text.text()
        if self.page is None:
            return
        if not text or not self.find_bar.isVisible():
            self.open_find()
            return
        self.page.search(text, backwards=backwards)

    def close_find(self) -> None:
        self.find_bar.setVisible(False)
        self.lbl_found.clear()
        if self.page is not None:
            self.page.search("")
            self.page.setFocus()

    def _on_found(self, number: int, count: int) -> None:
        text = (
            tr("browser.find.result", number=number, count=count)
            if count
            else tr("browser.find.nothing")
        )
        if self.sender() is self.page and text != self.lbl_found.text():
            self.lbl_found.setText(text)
            # Several counts may come while the engine looks through the page
            QTimer.singleShot(150, lambda: self._say_found(text))

    def _say_found(self, text: str) -> None:
        if self.lbl_found.text() == text:
            self._say(text)

    # Keyboard

    def focus_address(self) -> None:
        self.address.setFocus()
        self.address.selectAll()

    def switch_area(self) -> None:
        """Go round: the page, the download button if it is on, the address field."""
        page = self.page
        if page is None:
            return
        if page.hasFocus() and self.btn_download.isEnabled():
            self.btn_download.setFocus()
        elif page.hasFocus() or self.btn_download.hasFocus():
            self.focus_address()
        else:
            page.setFocus()

    def _on_page_shortcut(self, sequence: str) -> None:
        self._commands[sequence]()

    def _on_page_left(self, is_forward: bool) -> None:
        if is_forward and self.btn_download.isEnabled():
            self.btn_download.setFocus(Qt.FocusReason.TabFocusReason)
        elif is_forward:
            self.tabs.setFocus(Qt.FocusReason.TabFocusReason)
        elif self.find_bar.isVisible():
            self.btn_find_close.setFocus(Qt.FocusReason.BacktabFocusReason)
        else:
            self.address.setFocus(Qt.FocusReason.BacktabFocusReason)

    # What can be downloaded

    def _show_found_count(self, page: BrowserPage) -> None:
        if page is not self.page:
            return
        watch = self._watches[page]
        count = len(watch.items)
        text = tr("browser.download.found", count=count) if count else tr("browser.download")
        if not count and self.btn_download.hasFocus():
            page.setFocus()
        self.btn_download.setText(text)
        self.btn_download.setEnabled(bool(count))
        if count and not watch.is_announced:
            watch.is_announced = True
            self._say(text)

    def show_found(self) -> None:
        page = self.page
        if page is None or not (items := self._watches[page].items):
            return
        watch = self._watches[page]
        dialog = FoundDialog(items, watch.title, self)
        if messages.run_dialog(dialog) != FoundDialog.DialogCode.Accepted or self._is_closing:
            return
        if (item := dialog.chosen) is not None:
            self._download(watch, item)

    def _download(self, watch: MediaWatch, item: FoundMedia) -> None:
        context = watch.context_of(item)
        if item.kind in {FoundKind.VIDEO, FoundKind.AUDIO}:
            self._request(DownloadRequest(url=item.url, context=context))
            return
        # There are qualities to choose from
        dialog = AddDownloadDialog(
            self._manager,
            initial_url=item.url,
            auto_inspect=True,
            probe=watch.probe_of(item),
            context=context,
            login=self._login,
            parent=self,
        )
        accepted = messages.run_dialog(dialog) == AddDownloadDialog.DialogCode.Accepted
        if accepted and dialog.download_request is not None:
            self._request(dialog.download_request)

    def _request(self, request: DownloadRequest) -> None:
        self.download_requested.emit(request)
        if not self._is_closing:
            self.tell(tr("browser.download.added"))

    def _on_file(self, page: BrowserPage, offer: FileOffer) -> None:
        """A site gives a file. The program downloads it if it gets the same by the link."""
        if offer.is_form or not is_web_address(offer.url):
            self._receive(page, offer)
            return
        context = self._context(page)
        worker = InspectWorker(self._manager, offer.url, context=context, login=self._login)
        timer = QTimer(self)
        timer.setSingleShot(True)
        is_open = True

        def decide(result: object) -> None:
            nonlocal is_open
            if not is_open:
                return
            is_open = False
            timer.deleteLater()
            worker.cancel()
            if (
                not isinstance(result, ProbeResult)
                or result.engine is not EngineKind.TURBO
                or (offer.size is not None and result.total_bytes not in {None, offer.size})
            ):
                self._receive(page, offer)
            else:
                offer.refuse()
                self._request(DownloadRequest(url=offer.url, probe=result, context=context))
            # The site has opened a tab only for the file
            is_empty = page.address in {"", "about:blank"}
            if is_empty and self.pages.count() > 1 and page in self._watches:
                self._close_page(page)

        worker.probe_ready.connect(decide)
        worker.probe_failed.connect(decide)
        timer.timeout.connect(lambda: decide(None))
        timer.start(_FILE_CHECK_MS)
        worker.start()

    def _receive(self, page: BrowserPage, offer: FileOffer) -> None:
        """Only the browser can get this file, so it does that for the queue."""
        address = next(
            (
                text
                for text in (offer.url, page.address, offer.url.removeprefix("blob:"))
                if is_web_address(text)
            ),
            offer.url,
        )
        file = offer.hand_over(address)
        self._request(DownloadRequest(url=address, context=self._context(page), browser_file=file))

    @staticmethod
    def _context(page: BrowserPage) -> RequestContext:
        referer = page.address if is_web_address(page.address) else None
        return RequestContext(referer=referer, from_browser=True)

    # What sites ask for

    def _on_popup(self, request: PopupRequest) -> None:
        if self._is_closing or not request.is_wanted:
            request.refuse()
            if not self._is_closing:
                self.tell(tr("browser.popup_refused"))
            return
        page = self._add_page()
        request.show_in(page)
        page.setFocus()

    def _on_permission(self, request: PermissionRequest) -> None:
        if self._is_closing:
            request.answer(False)
            return
        text = tr(
            "browser.permission",
            host=request.host,
            device=tr(f"browser.device.{request.device}"),
        )
        request.answer(messages.ask_yes_no(self, tr("browser.name"), text))

    def _on_crashed(self, page: BrowserPage, is_whole: bool) -> None:
        if self._is_closing or page not in self._watches:
            return
        if is_whole:
            self._on_engine_failed("")
        elif messages.ask_yes_no(
            self, tr("browser.name"), tr("browser.page_crashed"), default_yes=True
        ):
            page.reload()

    def _on_engine_failed(self, _reason: str) -> None:
        if self._is_closing:
            return
        self.close()
        messages.warning(None, tr("browser.name"), tr("browser.engine_crashed"))

    # Window

    def bring_to_front(self) -> None:
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def toggle_full_screen(self) -> None:
        self._show_full_screen(not self.isFullScreen())

    def _show_full_screen(self, is_on: bool) -> None:
        """Give the whole screen to the page: a video, or F11."""
        if is_on == self.isFullScreen():
            return
        for part in (self.bar, self.bottom):
            part.setVisible(not is_on)
        if is_on:
            self.find_bar.setVisible(False)
            self._was_maximized = self.isMaximized()
            self.showFullScreen()
            if self.page is not None:
                self.page.setFocus()
        elif self._was_maximized:
            self.showMaximized()
        else:
            self.showNormal()

    def moveEvent(self, event: QMoveEvent) -> None:  # noqa: N802
        super().moveEvent(event)
        if self.page is not None:
            self.page.window_moved()

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() is QEvent.Type.WindowStateChange and self.page is not None:
            self.page.window_moved()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self._is_closing:
            super().closeEvent(event)
            return
        self._is_closing = True
        if self.isFullScreen():
            self._show_full_screen(False)
        save_place(self, self._manager.db, _GEOMETRY_KEY)
        if self.needs_login():
            self._login_page = self.page
        for page in list(self._watches):
            self._shut_down(page, keep=page is self._login_page)
        if self._resting:
            # Qt destroys the window of Windows after a close, and the engine draws into it
            event.ignore()
            self.hide()
        else:
            super().closeEvent(event)
        self.closed.emit()

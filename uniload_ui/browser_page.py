"""What the browser window needs from a page, whatever engine draws it."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget

from uniload_core.browser_file import BrowserFile
from uniload_core.models import SiteCookie


class BrowserData(StrEnum):
    """What the engine keeps about the user and can erase."""

    HISTORY = "history"
    SITES = "sites"  # Cookies and whatever else the sites have saved
    PASSWORDS = "passwords"  # nosec B105 - the name of a kind of data
    CACHE = "cache"


@dataclass(frozen=True, slots=True)
class PopupRequest:
    """A page wants a window of its own, for example to sign in."""

    url: str
    is_wanted: bool  # Follows a click or a key press
    show_in: Callable[[BrowserPage], None]
    refuse: Callable[[], None]


@dataclass(frozen=True, slots=True)
class PermissionRequest:
    """A site wants to use a device of the computer."""

    host: str
    device: str  # "microphone", "camera", "location" or "clipboard"
    answer: Callable[[bool], None]


@dataclass(frozen=True, slots=True)
class FileOffer:
    """A site gives a file. The browser waits until one of the functions is called."""

    url: str
    name: str
    size: int | None
    is_form: bool  # The reply to a form: the link alone does not give it
    refuse: Callable[[], None]  # The program gets the file by its link, or nobody does
    # The browser gets it for the program; the argument is the address to remember
    hand_over: Callable[[str], BrowserFile]


@dataclass(frozen=True, slots=True)
class BrowserSession:
    """How the sites know the browser."""

    cookies: tuple[SiteCookie, ...] = field(default=(), repr=False)
    user_agent: str = ""


class BrowserPage(QWidget):
    """One tab. The address and the title come from the site and may hold any text."""

    address_changed = Signal(str)
    title_changed = Signal(str)
    loading_changed = Signal(bool)
    history_changed = Signal()
    document_changed = Signal()
    frame_opened = Signal(str)  # Address of a page inside the page
    reply_seen = Signal(object)  # NetworkReply with a video or a sound
    playlist_read = Signal(object)  # Its NetworkReply and its text, or None
    file_offered = Signal(object)
    files_ended = Signal()  # The engine downloads nothing any more
    load_failed = Signal(str)
    certificate_refused = Signal(str)
    popup_requested = Signal(object)
    permission_requested = Signal(object)
    close_requested = Signal()
    crashed = Signal(bool)  # True: the engine itself, with all tabs
    full_screen_changed = Signal(bool)
    visited = Signal()  # The page at the present address has opened
    # Tab or Shift+Tab beyond the ends of the page: True is forward
    left = Signal(bool)
    # Number of the match and how many there are; 0, 0 is nothing found
    found = Signal(int, int)
    zoom_changed = Signal(int)
    shortcut_pressed = Signal(str)

    address: str = ""
    title: str = ""
    is_loading: bool = False
    zoom: int = 100
    has_files: bool = False  # The engine downloads a file, or waits for the answer to an offer
    can_go_back: bool = False
    can_go_forward: bool = False
    # Keys of the window that the page must pass on, such as "Ctrl+T"
    window_shortcuts: frozenset[str] = frozenset()

    def open(self, address: str) -> None:
        raise NotImplementedError

    def go_back(self) -> None:
        raise NotImplementedError

    def go_forward(self) -> None:
        raise NotImplementedError

    def reload(self) -> None:
        raise NotImplementedError

    def stop(self) -> None:
        raise NotImplementedError

    def search(self, text: str, *, backwards: bool = False) -> None:
        """Go to the next match of a text; an empty text ends the search."""
        raise NotImplementedError

    def set_zoom(self, percent: int) -> None:
        raise NotImplementedError

    def say(self, text: str) -> None:
        """Have a screen reader speak a text while the page has the keyboard."""
        raise NotImplementedError

    def read_session(self, done: Callable[[BrowserSession], None]) -> None:
        """Read the cookies of all sites and the name of the browser."""
        raise NotImplementedError

    def save_passwords(self, is_on: bool) -> None:
        """Let the engine offer to save passwords, or not."""
        raise NotImplementedError

    def clear_data(self, kinds: frozenset[BrowserData], done: Callable[[bool], None]) -> None:
        """Erase data of all sites; done is told if it worked."""
        raise NotImplementedError

    def rest(self) -> None:
        """Become silent and empty, but go on downloading: the tab is closed."""
        raise NotImplementedError

    def window_moved(self) -> None:
        """Let the lists and menus of the page follow the window."""

    def shut_down(self) -> None:
        """Free the engine; the widget can be deleted afterwards."""
        raise NotImplementedError

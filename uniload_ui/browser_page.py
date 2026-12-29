"""What the browser window needs from a page, whatever engine draws it."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget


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
    take: Callable[[], None]  # The program downloads the file
    leave: Callable[[], None]  # The browser does
    # Called once with True when the browser has saved the file, else with False
    on_end: Callable[[Callable[[bool], None]], None]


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
    load_failed = Signal(str)
    certificate_refused = Signal(str)
    popup_requested = Signal(object)
    permission_requested = Signal(object)
    close_requested = Signal()
    crashed = Signal(bool)  # True: the engine itself, with all tabs
    full_screen_changed = Signal(bool)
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

    def window_moved(self) -> None:
        """Let the lists and menus of the page follow the window."""

    def shut_down(self) -> None:
        """Free the engine; the widget can be deleted afterwards."""
        raise NotImplementedError

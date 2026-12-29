"""Web pages drawn by Microsoft Edge WebView2, the browser engine that Windows keeps up to date.

Everything here runs in the window's thread: the engine calls back through its message loop.
"""

from __future__ import annotations

import base64
import ctypes
import json
import logging
import sys
import tempfile
import time
import types
import urllib.parse
from collections.abc import Callable, Mapping
from ctypes import wintypes
from functools import cache, lru_cache
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAccessible,
    QAccessibleEvent,
    QFocusEvent,
    QHideEvent,
    QResizeEvent,
    QShowEvent,
)
from PySide6.QtWidgets import QApplication, QWidget

from uniload_core.browser_file import BrowserFile, BrowserFileState, Wish
from uniload_core.media_find import MAX_PLAYLIST_CHARS, NetworkReply, is_playlist
from uniload_core.models import SiteCookie
from uniload_ui.browser_page import (
    BrowserData,
    BrowserPage,
    BrowserSession,
    FileOffer,
    PermissionRequest,
    PopupRequest,
)
from uniload_ui.theme import active_palette

logger = logging.getLogger(__name__)

_ASSETS: Final[Path] = Path(__file__).parent / "assets" / "webview2"

_FOCUS_PROGRAMMATIC, _FOCUS_NEXT, _FOCUS_PREVIOUS = 0, 1, 2
_KEY_DOWN, _SYSTEM_KEY_DOWN = 0, 2
_PERMISSION_DEFAULT, _PERMISSION_ALLOW, _PERMISSION_DENY = 0, 1, 2
_CERTIFICATE_CANCEL: Final[int] = 1
_BROWSER_EXITED, _RENDERER_EXITED = 0, 1
# COREWEBVIEW2_WEB_ERROR_STATUS: unknown, a wrong certificate (told apart), aborted, cancelled
_NOT_FAILURES: Final[frozenset[int]] = frozenset({0, 1, 2, 4, 5, 9, 14})
_LIGHT, _DARK = 1, 2
_DOWNLOAD_RUNS, _DOWNLOAD_DONE = 0, 2
# COREWEBVIEW2_DOWNLOAD_INTERRUPT_REASON
_NO_SPACE, _PAUSED = 3, 28
_CONNECTION_LOST: Final[frozenset[int]] = frozenset({12, 13, 14, 15})
_TRANSFER_LOOK_MS: Final[int] = 200
_RESUME_SEC: Final[float] = 5.0

_DATA_REQUESTS: Final[tuple[str, ...]] = ('"type":"Media"', '"type":"XHR"', '"type":"Fetch"')
_PAGE_REQUEST: Final[str] = '"type":"Document"'
_MEDIA_MARKS: Final[tuple[str, ...]] = (
    "video/",
    "audio/",
    "mpegurl",
    "mpegURL",
    "dash+xml",
    ".m3u8",
    ".mpd",
)
_MAX_REQUESTS: Final[int] = 500

# COREWEBVIEW2_PERMISSION_KIND: what the user is asked about, and what needs no question
_DEVICES: Final[dict[int, str]] = {
    1: "microphone",
    2: "camera",
    3: "location",
    6: "clipboard",
    7: "downloads",
}
_HARMLESS_PERMISSIONS: Final[frozenset[int]] = frozenset({9, 13})

# COREWEBVIEW2_BROWSING_DATA_KINDS
_DATA_KINDS: Final[dict[BrowserData, int]] = {
    BrowserData.HISTORY: 0x1000 | 0x200,  # Pages and downloads
    BrowserData.SITES: 0x80,
    BrowserData.PASSWORDS: 0x800 | 0x400,  # Passwords and what was typed into forms
    BrowserData.CACHE: 0x100,
}

_KEY_NAMES: Final[dict[int, str]] = {
    0x09: "Tab",
    0x24: "Home",
    0x25: "Left",
    0x27: "Right",
    0x70: "F1",
    0x72: "F3",
    0x74: "F5",
    0x75: "F6",
    0x7A: "F11",
    0x60: "0",
    0x6B: "+",
    0xBB: "=",
    0x6D: "-",
    0xBD: "-",
    **{code: chr(code) for code in (*range(0x30, 0x3A), *range(0x41, 0x5B))},
}
# The engine reports a focus that it has just lost a little later; then the reader is told again
_FOCUS_REMINDER_MS: Final[int] = 200
# It is silent about a focus that comes back to an unchanged document, so the reader is told
_DOCUMENT_REMINDER_MS: Final[int] = 400
_DOCUMENT_WINDOW: Final[str] = "Chrome_RenderWidgetHostHWND"
_NO_ELEMENT_HAS_FOCUS: Final[str] = "[null, document.body].includes(document.activeElement)"
_EVENT_OBJECT_FOCUS: Final[int] = 0x8005
_OBJID_CLIENT: Final[int] = -4


class WebViewError(RuntimeError):
    """The browser engine does not start."""


class WebViewMissingError(WebViewError):
    """Windows has no browser engine."""


def _windll(name: str) -> Any:
    if sys.platform != "win32":
        raise WebViewError("WebView2 needs Windows.")
    return getattr(ctypes.windll, name)


@lru_cache(maxsize=1)
def _api() -> Any:
    """Return the interfaces of the engine, built in memory from its type library.

    comtypes would keep the generated code in a folder that any program can write to, and
    load it from there the next time.
    """
    if sys.platform != "win32":
        raise WebViewError("WebView2 needs Windows.")
    import comtypes  # noqa: PLC0415 - Windows only

    generated: Any = types.ModuleType("comtypes.gen")
    generated.__path__ = [tempfile.gettempdir()]  # It must be a folder that can be written to
    sys.modules["comtypes.gen"] = comtypes.gen = generated
    import comtypes.client  # noqa: PLC0415 - Windows only

    generated.__path__ = [str(_ASSETS)]
    comtypes.client.gen_dir = None
    return comtypes.client.GetModule(str(_ASSETS / "WebView2.tlb"))


@lru_cache(maxsize=1)
def _loader() -> Any:
    if sys.platform != "win32":
        raise WebViewError("WebView2 needs Windows.")
    return ctypes.WinDLL(str(_ASSETS / "WebView2Loader.dll"))


def _take_text(pointer: ctypes.c_wchar_p) -> str:
    """Return a text of the engine and free its memory, which is the caller's duty."""
    text = pointer.value or ""
    _windll("ole32").CoTaskMemFree(ctypes.cast(pointer, ctypes.c_void_p))
    return text


def _text(source: Any, interface: str, name: str) -> str:
    """Read a text property; comtypes itself would never free the text."""
    kind: Any = type(source)
    pointer = ctypes.c_wchar_p()
    getattr(source, _getter(kind, interface, name))(ctypes.byref(pointer))
    return _take_text(pointer)


@cache
def _getter(kind: Any, interface: str, name: str) -> str:
    wanted = f"_{interface}__com__get_{name}".lower()
    # A type library knows one spelling of a word: Uri here is uri in some interfaces
    return next(item for item in dir(kind) if item.lower() == wanted)


def _as(source: Any, interface: str) -> Any:
    return source.QueryInterface(getattr(_api(), interface))


def _cookie(source: Any) -> SiteCookie:
    interface = "ICoreWebView2Cookie"
    return SiteCookie(
        name=_text(source, interface, "Name"),
        value=_text(source, interface, "Value"),
        domain=_text(source, interface, "Domain"),
        path=_text(source, interface, "Path") or "/",
        secure=bool(source.IsSecure),
        expires=None if source.IsSession else int(source.Expires),
    )


def _handler(interface: str, function: Callable[..., None]) -> Any:
    """Make the COM object that the engine calls; it lives as long as the engine holds it."""
    handler = _handler_class(interface)()
    handler.function = function
    return handler


@cache
def _handler_class(interface: str) -> Any:
    import comtypes  # noqa: PLC0415 - Windows only

    class _Handler(comtypes.COMObject):
        _com_interfaces_ = [getattr(_api(), interface)]
        function: Callable[..., None]

        def Invoke(self, *args: Any) -> int:  # noqa: N802
            try:
                self.function(*args)
            except Exception:
                logger.exception("%s failed.", interface)
            return 0

    return _Handler


def runtime_version() -> str | None:
    """Return the version of the engine in Windows, or None if there is none."""
    pointer = ctypes.c_wchar_p()
    result = _loader().GetAvailableCoreWebView2BrowserVersionString(None, ctypes.byref(pointer))
    return (_take_text(pointer) or None) if result == 0 else None


class WebEnvironment:
    """The engine with its folder of cookies and other data; the tabs share it."""

    def __init__(self, data_dir: Path, on_failed: Callable[[str], None]) -> None:
        self.data_dir = data_dir
        self._on_failed = on_failed
        self._environment: Any = None
        self._waiting: list[tuple[int, Callable[[Any], None]]] = []

    def start(self) -> None:
        """Start the engine. Raises WebViewMissingError if Windows has none."""
        version = runtime_version()
        if version is None:
            raise WebViewMissingError("The WebView2 runtime is not installed.")
        logger.info("WebView2 %s, data in %s.", version, self.data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        done = _handler(
            "ICoreWebView2CreateCoreWebView2EnvironmentCompletedHandler", self._on_environment
        )
        create = _loader().CreateCoreWebView2EnvironmentWithOptions
        create.argtypes = [
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_void_p,
            ctypes.POINTER(_api().ICoreWebView2CreateCoreWebView2EnvironmentCompletedHandler),
        ]
        create.restype = ctypes.c_long
        self._check(create(None, str(self.data_dir), None, done))

    def find_options(self) -> Any:
        return _as(self._environment, "ICoreWebView2Environment15").CreateFindOptions()

    def add_page(self, window_id: int, done: Callable[[Any], None]) -> None:
        """Put a page into a window; done gets its controller."""
        if self._environment is None:
            self._waiting.append((window_id, done))
            return

        def on_controller(code: int, controller: Any) -> None:
            if code < 0 or not controller:
                self._fail(code)
            else:
                done(controller)

        self._environment.CreateCoreWebView2Controller(
            window_id,
            _handler("ICoreWebView2CreateCoreWebView2ControllerCompletedHandler", on_controller),
        )

    def _on_environment(self, code: int, environment: Any) -> None:
        if code < 0 or not environment:
            self._fail(code)
            return
        self._environment = environment
        waiting, self._waiting = self._waiting, []
        for window_id, done in waiting:
            self.add_page(window_id, done)

    def _check(self, code: int) -> None:
        if code < 0:
            raise WebViewError(f"WebView2 error 0x{code & 0xFFFFFFFF:08X}")

    def _fail(self, code: int) -> None:
        reason = f"WebView2 error 0x{code & 0xFFFFFFFF:08X}"
        logger.error("%s", reason)
        # Not from inside a call of the engine: the answer is a message box
        QTimer.singleShot(0, lambda: self._on_failed(reason))


class _Transfer(QObject):
    """A file that the engine downloads for the program."""

    ended = Signal()

    def __init__(self, args: Any, parent: QObject) -> None:
        super().__init__(parent)
        self._args = args
        self._deferral = args.GetDeferral()
        self._operation = args.DownloadOperation
        interface = "ICoreWebView2DownloadOperation"
        size = int(self._operation.TotalBytesToReceive)
        self.file = BrowserFile(
            name=Path(_text(self._operation, interface, "ResultFilePath")).name,
            address="",
            size=size if size > 0 else None,
            content_type=_text(self._operation, interface, "MimeType") or None,
            begin=self._begin,
            refuse=self.refuse,
            stop=self._look,
        )
        self._resume_at = 0.0
        self._is_over = False
        self._timer = QTimer(self)
        self._timer.setInterval(_TRANSFER_LOOK_MS)
        self._timer.timeout.connect(self._look)

    def refuse(self) -> None:
        self._is_over = True
        self._args.Cancel = True
        self._deferral.Complete()
        self.ended.emit()

    def _begin(self, path: Path) -> None:
        self._args.ResultFilePath = str(path)
        self._deferral.Complete()
        self._timer.start()

    def _look(self) -> None:
        """Pass on how far the engine is, and to the engine what the download wants."""
        if self._is_over:
            return
        try:
            state = self._follow()
        except Exception:  # The engine is gone, and its objects with it
            logger.exception("The browser does not answer about a file.")
            state = BrowserFileState.FAILED
        self.file.state = state
        if not self.file.is_active:
            self._is_over = True
            self._timer.stop()
            self.ended.emit()

    @staticmethod
    def _command(command: Callable[[], None]) -> None:
        """Tell the engine; it refuses a command that it is still carrying out."""
        try:
            command()
        except Exception as exc:
            logger.info("The browser is not ready for a command: %s", exc)

    def close(self) -> None:
        """The page is closing, and the engine stops with it."""
        self._is_over = True
        if self.file.is_active:
            self.file.state = BrowserFileState.FAILED

    def _follow(self) -> BrowserFileState:
        file, operation = self.file, self._operation
        if file.wish is Wish.CANCEL:
            self._command(operation.Cancel)
            return BrowserFileState.FAILED
        state = int(operation.State)
        file.received = int(operation.BytesReceived)
        if state == _DOWNLOAD_DONE:
            return BrowserFileState.DONE
        if state == _DOWNLOAD_RUNS:
            if file.wish is Wish.PAUSE:
                self._command(operation.Pause)
            return BrowserFileState.RUNS
        reason = int(operation.InterruptReason)
        if reason == _PAUSED:
            if file.wish is Wish.GO_ON:
                self._command(operation.Resume)
            return BrowserFileState.RUNS
        if reason in _CONNECTION_LOST and operation.CanResume:
            if file.wish is Wish.GO_ON and time.monotonic() >= self._resume_at:
                self._resume_at = time.monotonic() + _RESUME_SEC
                self._command(operation.Resume)
            return BrowserFileState.WAITS
        logger.error("The browser did not download a file: reason %d.", reason)
        file.is_disk_full = reason == _NO_SPACE
        return BrowserFileState.FAILED


class WebPage(BrowserPage):
    """A tab with a page of WebView2."""

    def __init__(self, environment: WebEnvironment, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        # The engine draws into a window of Windows; the widgets around do not need theirs
        self.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors)
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._environment = environment
        self._controller: Any = None
        self._core: Any = None
        self._find: Any = None
        self._find_text = ""
        self._is_shut_down = False
        self._target = ""
        # Requests for data whose reply has not come yet: who has asked
        self._referers: dict[tuple[str, str], str] = {}
        self._playlists: dict[tuple[str, str], NetworkReply] = {}
        self._receivers: list[Any] = []
        self._sent_forms: set[str] = set()
        self._transfers: set[_Transfer] = set()
        self._document = 0  # Number of the document that the page shows
        self._wanted_focus: int | None = None
        self._when_ready: list[Callable[[], None]] = []
        self._is_focus_new = False  # It has come from outside, and nobody has been told
        self._is_focus_lost = False  # A file came instead of a page and hid the focus event
        self._focus_timer = QTimer(self, singleShot=True, interval=_DOCUMENT_REMINDER_MS)
        self._focus_timer.timeout.connect(self._remind_of_document)
        environment.add_page(int(self.winId()), self._on_controller)

    # Commands

    def open(self, address: str) -> None:
        self._run(lambda: self._core.Navigate(address))

    def go_back(self) -> None:
        self._run(lambda: self._core.GoBack())

    def go_forward(self) -> None:
        self._run(lambda: self._core.GoForward())

    def reload(self) -> None:
        self._run(lambda: self._core.Reload())

    def stop(self) -> None:
        self._run(lambda: self._core.Stop())

    def search(self, text: str, *, backwards: bool = False) -> None:
        self._run(lambda: self._find_now(text, backwards))

    def _find_now(self, text: str, backwards: bool) -> None:
        if self._find is None:
            self._find = _as(self._core, "ICoreWebView2_28").Find
            for event in ("MatchCountChanged", "ActiveMatchIndexChanged"):
                getattr(self._find, f"add_{event}")(
                    _handler(f"ICoreWebView2Find{event}EventHandler", self._on_found)
                )
        if text and text == self._find_text:
            if backwards:
                self._find.FindPrevious()
            else:
                self._find.FindNext()
            return
        self._find.Stop()
        self._find_text = text
        if text:
            options = self._environment.find_options()
            options.FindTerm = text
            options.SuppressDefaultFindDialog = True
            options.ShouldHighlightAllMatches = True
            done = _handler("ICoreWebView2FindStartCompletedHandler", self._on_find_started)
            self._find.Start(options, done)

    def _on_find_started(self, code: int) -> None:
        if code < 0:
            logger.warning("The search in the page failed: 0x%08X.", code & 0xFFFFFFFF)
        self._on_found()

    def _on_found(self, *_args: Any) -> None:
        if self._find is not None and self._find_text:
            count = max(0, int(self._find.MatchCount))
            self.found.emit(max(0, int(self._find.ActiveMatchIndex)) if count else 0, count)

    def set_zoom(self, percent: int) -> None:
        def change() -> None:
            self._controller.ZoomFactor = percent / 100
            self._on_zoom()  # The engine reports only the changes that the user makes in the page

        self._run(change)

    def say(self, text: str) -> None:
        # Readers ignore what a program says while the keyboard is in another process, and
        # the page is one. So the page itself has to say it.
        script = f"document.ariaNotify?.({json.dumps(text)}, {{priority: 'high'}})"
        self._run(lambda: self._core.ExecuteScript(script, None))

    def read_session(self, done: Callable[[BrowserSession], None]) -> None:
        interface = "ICoreWebView2Settings2"

        def on_cookies(code: int, items: Any) -> None:
            if code < 0:
                logger.warning("The cookies were not read: 0x%08X.", code & 0xFFFFFFFF)
            count = int(items.Count) if items else 0
            cookies = tuple(_cookie(items.GetValueAtIndex(i)) for i in range(count))
            settings = _as(self._core.Settings, interface)
            done(BrowserSession(cookies, _text(settings, interface, "UserAgent")))

        def read() -> None:
            manager = _as(self._core, "ICoreWebView2_2").CookieManager
            manager.GetCookies("", _handler("ICoreWebView2GetCookiesCompletedHandler", on_cookies))

        self._run(read)

    def _profile(self, interface: str) -> Any:
        return _as(_as(self._core, "ICoreWebView2_13").Profile, interface)

    def save_passwords(self, is_on: bool) -> None:
        def change() -> None:
            self._profile("ICoreWebView2Profile6").IsPasswordAutosaveEnabled = is_on

        self._run(change)

    def clear_data(self, kinds: frozenset[BrowserData], done: Callable[[bool], None]) -> None:
        def on_cleared(code: int) -> None:
            if code < 0:
                logger.error("The browser did not erase its data: 0x%08X.", code & 0xFFFFFFFF)
            done(code >= 0)

        def clear() -> None:
            self._profile("ICoreWebView2Profile2").ClearBrowsingData(
                sum(_DATA_KINDS[kind] for kind in kinds),
                _handler("ICoreWebView2ClearBrowsingDataCompletedHandler", on_cleared),
            )

        self._run(clear)

    def rest(self) -> None:
        def leave() -> None:
            try:
                _as(self._core, "ICoreWebView2_8").IsMuted = True
                self._core.Navigate("about:blank")
            except Exception:  # The whole engine has stopped
                logger.exception("The closed page is not silent.")

        self._run(leave)

    def shut_down(self) -> None:
        self._is_shut_down = True
        self._focus_timer.stop()
        self._find = None
        self._when_ready.clear()
        for transfer in self._transfers:
            transfer.close()
        controller, self._controller, self._core = self._controller, None, None
        if controller is not None:
            controller.Close()

    def _run(self, action: Callable[[], None]) -> None:
        """Do it now, or as soon as the engine has made the page."""
        if self._core is not None:
            action()
        elif not self._is_shut_down:
            self._when_ready.append(action)

    # Start

    def _on_controller(self, controller: Any) -> None:
        if self._is_shut_down:
            controller.Close()
            return
        self._controller, self._core = controller, controller.CoreWebView2
        self._set_up()
        self._listen()
        self._watch_network()
        self._fit()
        controller.IsVisible = self.isVisible()
        waiting, self._when_ready = self._when_ready, []
        for action in waiting:
            action()
        if self._wanted_focus is not None and self.hasFocus():
            self._move_focus(self._wanted_focus)
        self._wanted_focus = None

    def _set_up(self) -> None:
        settings = self._core.Settings
        settings.AreHostObjectsAllowed = False
        settings.IsWebMessageEnabled = False
        settings.AreDevToolsEnabled = False
        settings.IsStatusBarEnabled = False
        profile = _as(self._core, "ICoreWebView2_13").Profile
        # Nothing is written there. The engine gives a file another name if the folder has
        # one like it, so it must not look into that of the user
        profile.DefaultDownloadFolderPath = str(self._environment.data_dir / "files")
        profile.PreferredColorScheme = _DARK if active_palette().is_dark else _LIGHT

    def _listen(self) -> None:
        core, controller = self._core, self._controller
        for source, event, handler, function in (
            (core, "SourceChanged", "SourceChanged", self._on_address),
            (core, "DocumentTitleChanged", "DocumentTitleChanged", self._on_title),
            (core, "HistoryChanged", "HistoryChanged", self._on_history),
            (core, "NavigationStarting", "NavigationStarting", self._on_started),
            (core, "NavigationCompleted", "NavigationCompleted", self._on_completed),
            (core, "ContentLoading", "ContentLoading", self._on_document),
            (core, "FrameNavigationStarting", "NavigationStarting", self._on_frame),
            (core, "NewWindowRequested", "NewWindowRequested", self._on_popup),
            (core, "PermissionRequested", "PermissionRequested", self._on_permission),
            (core, "ProcessFailed", "ProcessFailed", self._on_process_failed),
            (core, "WindowCloseRequested", "WindowCloseRequested", self._on_close_wanted),
            (
                core,
                "ContainsFullScreenElementChanged",
                "ContainsFullScreenElementChanged",
                self._on_full_screen,
            ),
            (
                _as(core, "ICoreWebView2_14"),
                "ServerCertificateErrorDetected",
                "ServerCertificateErrorDetected",
                self._on_certificate_error,
            ),
            (
                _as(core, "ICoreWebView2_4"),
                "DownloadStarting",
                "DownloadStarting",
                self._on_download,
            ),
            (controller, "ZoomFactorChanged", "ZoomFactorChanged", self._on_zoom),
            (controller, "GotFocus", "FocusChanged", self._on_got_focus),
            (controller, "LostFocus", "FocusChanged", self._on_lost_focus),
            (controller, "MoveFocusRequested", "MoveFocusRequested", self._on_leaving),
            (controller, "AcceleratorKeyPressed", "AcceleratorKeyPressed", self._on_key),
        ):
            getattr(source, f"add_{event}")(
                _handler(f"ICoreWebView2{handler}EventHandler", function)
            )

    # Network

    def _watch_network(self) -> None:
        """Listen to the replies of the page, of the players built into it and of its workers.

        Only the DevTools protocol sees them all: every frame of another site and every
        worker is a session of its own.
        """
        for event, function in (
            ("Target.attachedToTarget", self._on_part_attached),
            ("Network.requestWillBeSent", self._on_request),
            ("Network.responseReceived", self._on_response),
            ("Network.loadingFinished", self._on_loaded),
            ("Network.loadingFailed", self._on_loaded),
        ):
            receiver = self._core.GetDevToolsProtocolEventReceiver(event)
            receiver.add_DevToolsProtocolEventReceived(
                _handler("ICoreWebView2DevToolsProtocolEventReceivedEventHandler", function)
            )
            self._receivers.append(receiver)
        self._watch_part("")

    def _watch_part(self, session: str) -> None:
        self._call(session, "Network.enable", {"maxPostDataSize": 0})
        attach = {"autoAttach": True, "waitForDebuggerOnStart": True, "flatten": True}
        self._call(session, "Target.setAutoAttach", attach)

    def _call(
        self,
        session: str,
        method: str,
        params: Mapping[str, object],
        done: Callable[[int, str], None] | None = None,
    ) -> None:
        if self._core is None:
            return
        _as(self._core, "ICoreWebView2_11").CallDevToolsProtocolMethodForSession(
            session,
            method,
            json.dumps(params),
            _handler(
                "ICoreWebView2CallDevToolsProtocolMethodCompletedHandler",
                done or (lambda _code, _result: None),
            ),
        )

    @staticmethod
    def _event(args: Any) -> str:
        interface = "ICoreWebView2DevToolsProtocolEventReceivedEventArgs"
        return _text(args, interface, "ParameterObjectAsJson")

    @staticmethod
    def _session(args: Any) -> str:
        interface = "ICoreWebView2DevToolsProtocolEventReceivedEventArgs2"
        return _text(_as(args, interface), interface, "SessionId")

    def _on_part_attached(self, _sender: Any, args: Any) -> None:
        session = json.loads(self._event(args))["sessionId"]
        try:
            self._watch_part(session)
        finally:
            # It waits for this, so that not one of its requests is missed
            self._call(session, "Runtime.runIfWaitingForDebugger", {})

    def _on_request(self, _sender: Any, args: Any) -> None:
        text = self._event(args)
        if _PAGE_REQUEST in text:
            request = json.loads(text)["request"]
            is_form = request["method"] != "GET"
            (self._sent_forms.add if is_form else self._sent_forms.discard)(request["url"])
            return
        # There are hundreds of others on a page; reading them all would slow the window down
        if not any(kind in text for kind in _DATA_REQUESTS):
            return
        data = json.loads(text)
        headers = data["request"].get("headers", {})
        referer = headers.get("Referer") or data.get("documentURL", "").partition("#")[0]
        self._referers[self._session(args), data["requestId"]] = referer
        while len(self._referers) > _MAX_REQUESTS:
            self._referers.pop(next(iter(self._referers)))

    def _on_response(self, _sender: Any, args: Any) -> None:
        text = self._event(args)
        if not any(mark in text for mark in _MEDIA_MARKS):
            return
        data = json.loads(text)
        response = data["response"]
        key = (self._session(args), data["requestId"])
        if key not in self._referers and f'"type":"{data.get("type")}"' in _DATA_REQUESTS:
            return  # Asked for by the document that was here before
        reply = NetworkReply(
            url=response["url"],
            status=int(response["status"]),
            resource_type=data.get("type", ""),
            headers={name.lower(): value for name, value in response["headers"].items()},
            content_type=response["headers"].get("content-type") or response.get("mimeType", ""),
            referer=self._referers.get(key, ""),
        )
        if is_playlist(reply):
            self._playlists[key] = reply
            while len(self._playlists) > _MAX_REQUESTS:
                self._playlists.pop(next(iter(self._playlists)))
        else:
            self.reply_seen.emit(reply)

    def _on_loaded(self, _sender: Any, args: Any) -> None:
        if not self._playlists:
            return
        request = json.loads(self._event(args))["requestId"]
        session = self._session(args)
        reply = self._playlists.pop((session, request), None)
        if reply is None:
            return

        document = self._document

        def on_body(code: int, result: str) -> None:
            if document != self._document:
                return
            text = None
            if code >= 0 and result and len(result) <= MAX_PLAYLIST_CHARS:
                answer = json.loads(result)
                text = answer.get("body", "")
                if answer.get("base64Encoded"):
                    text = base64.b64decode(text).decode("utf-8", "replace")
            self.playlist_read.emit((reply, text))

        self._call(session, "Network.getResponseBody", {"requestId": request}, on_body)

    def _on_frame(self, _sender: Any, args: Any) -> None:
        interface = "ICoreWebView2NavigationStartingEventArgs"
        self.frame_opened.emit(_text(args, interface, "Uri"))

    def _on_document(self, _sender: Any, _args: Any) -> None:
        self._document += 1
        self._referers.clear()
        self._playlists.clear()
        self._sent_forms.clear()
        self.document_changed.emit()

    def _on_download(self, _sender: Any, args: Any) -> None:
        args.Handled = True  # The browser's own list of downloads stays hidden
        interface = "ICoreWebView2DownloadOperation"
        address = _text(args.DownloadOperation, interface, "Uri")
        transfer = _Transfer(args, self)
        transfer.ended.connect(lambda: self._on_transfer_ended(transfer))
        self._transfers.add(transfer)
        self.has_files = True

        def hand_over(source: str) -> BrowserFile:
            transfer.file.address = source
            return transfer.file

        offer = FileOffer(
            url=address,
            name=transfer.file.name,
            size=transfer.file.size,
            is_form=address in self._sent_forms,
            refuse=transfer.refuse,
            hand_over=hand_over,
        )
        QTimer.singleShot(0, lambda: self.file_offered.emit(offer))

    def _on_transfer_ended(self, transfer: _Transfer) -> None:
        self._transfers.discard(transfer)
        transfer.deleteLater()
        if not self._transfers:
            self.has_files = False
            self.files_ended.emit()

    # Events of the page

    def _on_address(self, _sender: Any, _args: Any) -> None:
        self.address = _text(self._core, "ICoreWebView2", "Source")
        self.address_changed.emit(self.address)
        if not self.is_loading:  # The page itself has changed the address, as YouTube does
            self.visited.emit()

    def _on_title(self, _sender: Any, _args: Any) -> None:
        self.title = _text(self._core, "ICoreWebView2", "DocumentTitle")
        self.title_changed.emit(self.title)

    def _on_history(self, _sender: Any, _args: Any) -> None:
        self.can_go_back = bool(self._core.CanGoBack)
        self.can_go_forward = bool(self._core.CanGoForward)
        self.history_changed.emit()

    def _on_started(self, _sender: Any, args: Any) -> None:
        self._target = _text(args, "ICoreWebView2NavigationStartingEventArgs", "Uri")
        self._set_loading(True)

    def _on_completed(self, _sender: Any, args: Any) -> None:
        self._set_loading(False)
        status = int(args.WebErrorStatus)
        if args.IsSuccess:
            self.visited.emit()
        # A link pressed while the page was loading, or a file instead of a page
        if not args.IsSuccess and status not in _NOT_FAILURES:
            logger.info("A page did not open: status %d.", status)
            self.load_failed.emit(self._target)
        if self._is_focus_new:
            self._is_focus_lost = not args.IsSuccess  # The old document stays
            self._focus_timer.start()

    def _set_loading(self, is_loading: bool) -> None:
        self.is_loading = is_loading
        self.loading_changed.emit(is_loading)

    def _on_popup(self, _sender: Any, args: Any) -> None:
        args.Handled = True  # Or the engine opens a bare window of its own
        deferral = args.GetDeferral()

        def show_in(page: BrowserPage) -> None:
            if not isinstance(page, WebPage):
                raise TypeError("A page of another engine")

            def connect() -> None:
                # The same window for the site: a sign-in page answers the one that opened it
                args.NewWindow = page._core
                deferral.Complete()

            page._run(connect)

        request = PopupRequest(
            _text(args, "ICoreWebView2NewWindowRequestedEventArgs", "Uri"),
            bool(args.IsUserInitiated),
            show_in,
            deferral.Complete,
        )
        QTimer.singleShot(0, lambda: self.popup_requested.emit(request))

    def _on_permission(self, _sender: Any, args: Any) -> None:
        # No answer is kept: there would be no place to take it back
        _as(args, "ICoreWebView2PermissionRequestedEventArgs3").SavesInProfile = False
        kind = int(args.PermissionKind)
        device = _DEVICES.get(kind)
        if device is None:
            is_harmless = kind in _HARMLESS_PERMISSIONS
            args.State = _PERMISSION_DEFAULT if is_harmless else _PERMISSION_DENY
            return
        deferral = args.GetDeferral()

        def answer(is_allowed: bool) -> None:
            args.State = _PERMISSION_ALLOW if is_allowed else _PERMISSION_DENY
            deferral.Complete()

        address = _text(args, "ICoreWebView2PermissionRequestedEventArgs", "Uri")
        request = PermissionRequest(urllib.parse.urlsplit(address).hostname or "", device, answer)
        QTimer.singleShot(0, lambda: self.permission_requested.emit(request))

    def _on_certificate_error(self, _sender: Any, args: Any) -> None:
        args.Action = _CERTIFICATE_CANCEL
        address = _text(args, "ICoreWebView2ServerCertificateErrorDetectedEventArgs", "RequestUri")
        host = urllib.parse.urlsplit(address).hostname or ""
        logger.warning("The certificate of %s is not valid.", host)
        if host == (urllib.parse.urlsplit(self._target).hostname or ""):
            self.certificate_refused.emit(host)

    def _on_process_failed(self, _sender: Any, args: Any) -> None:
        kind = int(args.ProcessFailedKind)
        logger.error("A process of the browser engine failed: kind %d.", kind)
        if kind in {_BROWSER_EXITED, _RENDERER_EXITED}:
            QTimer.singleShot(0, lambda: self.crashed.emit(kind == _BROWSER_EXITED))

    def _on_close_wanted(self, _sender: Any, _args: Any) -> None:
        QTimer.singleShot(0, self.close_requested.emit)

    def _on_zoom(self, *_args: Any) -> None:
        percent = round(float(self._controller.ZoomFactor) * 100)
        if percent != self.zoom:
            self.zoom = percent
            self.zoom_changed.emit(percent)

    def _on_full_screen(self, _sender: Any, _args: Any) -> None:
        self.full_screen_changed.emit(bool(self._core.ContainsFullScreenElement))

    # Keyboard

    def _holds_keyboard(self) -> bool:
        """Ask Windows: the engine tells about its focus late, and sometimes not at all."""
        if self._controller is None:
            return False
        user32 = _windll("user32")
        user32.GetFocus.restype = wintypes.HWND
        focused = wintypes.HWND(user32.GetFocus())
        return bool(user32.IsChild(wintypes.HWND(int(self.winId())), focused))

    def _on_got_focus(self, _sender: Any, _args: Any) -> None:
        if not self.hasFocus():  # A click into the page: Qt does not see it
            self.setFocus()

    def _on_lost_focus(self, _sender: Any, _args: Any) -> None:
        QTimer.singleShot(_FOCUS_REMINDER_MS, self._remind_of_focus)

    def _remind_of_focus(self) -> None:
        """Tell a screen reader again which control has the keyboard.

        The engine reports the document as focused after the keyboard has left it, and the
        reader would go on reading the page while the user types into a field.
        """
        widget = QApplication.focusWidget()
        if widget is not None and widget is not self and not self._holds_keyboard():
            QAccessible.updateAccessibility(QAccessibleEvent(widget, QAccessible.Event.Focus))

    def _remind_of_document(self) -> None:
        """Tell a screen reader that the keyboard is in the document.

        Without this the reader stays at the empty widget around the page and says nothing
        while the user presses the arrows.
        """
        if self._core is None or self.is_loading:
            return
        is_lost, self._is_focus_lost, self._is_focus_new = self._is_focus_lost, False, False
        if not QAccessible.isActive():
            return

        def on_answer(code: int, answer: str | None) -> None:
            # The engine does report a focused field or link, unless a file came
            if (is_lost or (code >= 0 and answer == "true")) and self._holds_keyboard():
                window = self._document_window()
                if window is not None:
                    _windll("user32").NotifyWinEvent(
                        _EVENT_OBJECT_FOCUS, wintypes.HWND(window), _OBJID_CLIENT, 0
                    )

        handler = _handler("ICoreWebView2ExecuteScriptCompletedHandler", on_answer)
        self._core.ExecuteScript(_NO_ELEMENT_HAS_FOCUS, handler)

    def _document_window(self) -> int | None:
        """Return the window in which the engine shows the document to screen readers."""
        if sys.platform != "win32":
            return None
        user32 = _windll("user32")
        found: list[int] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def look(window: int, _data: int) -> bool:
            name = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(wintypes.HWND(window), name, len(name))
            if name.value == _DOCUMENT_WINDOW and user32.IsWindowVisible(wintypes.HWND(window)):
                found.append(window)
            return not found

        user32.EnumChildWindows(wintypes.HWND(int(self.winId())), look, 0)
        return found[0] if found else None

    def _on_leaving(self, _sender: Any, args: Any) -> None:
        reason = int(args.Reason)
        if reason in {_FOCUS_NEXT, _FOCUS_PREVIOUS}:
            args.Handled = True
            QTimer.singleShot(0, lambda: self.left.emit(reason == _FOCUS_NEXT))

    def _on_key(self, _sender: Any, args: Any) -> None:
        if int(args.KeyEventKind) not in {_KEY_DOWN, _SYSTEM_KEY_DOWN}:
            return
        name = _KEY_NAMES.get(int(args.VirtualKey))
        if name is None:
            return
        is_down = _windll("user32").GetKeyState
        held = [
            text
            for text, code in (("Ctrl", 0x11), ("Alt", 0x12), ("Shift", 0x10))
            if is_down(code) & 0x8000
        ]
        sequence = "+".join([*held, name])
        if sequence in self.window_shortcuts:
            args.Handled = True
            QTimer.singleShot(0, lambda: self.shortcut_pressed.emit(sequence))

    def _move_focus(self, reason: int) -> None:
        # Qt gives the focus to the page also while a dialog opens over its window; the engine
        # refuses it in a disabled window. The page gets it again when the dialog closes
        if _windll("user32").IsWindowEnabled(wintypes.HWND(int(self.window().winId()))):
            self._controller.MoveFocus(reason)
            self._is_focus_new = True
            self._focus_timer.start()

    def focusInEvent(self, event: QFocusEvent) -> None:  # noqa: N802
        super().focusInEvent(event)
        reason = {
            Qt.FocusReason.TabFocusReason: _FOCUS_NEXT,
            Qt.FocusReason.BacktabFocusReason: _FOCUS_PREVIOUS,
        }.get(event.reason(), _FOCUS_PROGRAMMATIC)
        if self._controller is None:
            self._wanted_focus = reason
        elif not self._holds_keyboard():
            self._move_focus(reason)

    def focusOutEvent(self, event: QFocusEvent) -> None:  # noqa: N802
        super().focusOutEvent(event)
        if self._holds_keyboard() and event.reason() is not Qt.FocusReason.ActiveWindowFocusReason:
            # Qt moves the focus between its widgets only; Windows still sends the keys here
            _windll("user32").SetFocus(wintypes.HWND(int(self.window().winId())))

    # Place

    def _fit(self) -> None:
        if self._controller is not None:
            ratio = self.devicePixelRatioF()
            self._controller.Bounds = wintypes.RECT(
                0, 0, round(self.width() * ratio), round(self.height() * ratio)
            )

    def window_moved(self) -> None:
        if self._controller is not None:
            self._controller.NotifyParentWindowPositionChanged()

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def event(self, event: QEvent) -> bool:
        if event.type() is QEvent.Type.DevicePixelRatioChange:
            QTimer.singleShot(0, self._fit)
        return super().event(event)

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        if self._controller is not None:
            self._controller.IsVisible = True
            self._fit()

    def hideEvent(self, event: QHideEvent) -> None:  # noqa: N802
        super().hideEvent(event)
        if self._controller is not None:
            self._controller.IsVisible = False

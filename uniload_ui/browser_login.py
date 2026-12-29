"""Gives downloads the cookies of the built-in browser at the moment when they start.

They are kept neither in the history nor in the queue: every download reads them anew.
"""

from __future__ import annotations

import dataclasses
import logging
import queue
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Final

from PySide6.QtCore import QObject, Qt, QTimer, Signal

from uniload_core.engines import DownloadController
from uniload_core.models import RequestContext
from uniload_core.site_session import cookies_for
from uniload_ui.browser_page import BrowserPage, BrowserSession
from uniload_ui.webview2 import WebEnvironment, WebPage, WebViewError

logger = logging.getLogger(__name__)

_ANSWER_SEC: Final[float] = 10.0
# The hidden page of a closed browser stays for the next downloads of the queue
_HIDDEN_PAGE_MS: Final[int] = 60_000

type _Answer = queue.SimpleQueue[BrowserSession | None]


class BrowserLogin(QObject):
    """Reads the cookies in the window's thread for the threads of the downloads."""

    _asked = Signal(object)

    def __init__(
        self,
        data_dir: Path,
        open_page: Callable[[], BrowserPage | None],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._data_dir = data_dir
        self._open_page = open_page
        self._hidden: BrowserPage | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_HIDDEN_PAGE_MS)
        self._timer.timeout.connect(self.close)
        self._asked.connect(self._read, Qt.ConnectionType.QueuedConnection)

    def add_to(
        self, context: RequestContext, url: str, controller: DownloadController
    ) -> RequestContext:
        """Return the context with the login of the site. Not for the window's thread."""
        answer: _Answer = queue.SimpleQueue()
        self._asked.emit(answer)
        until = time.monotonic() + _ANSWER_SEC
        while time.monotonic() < until and not controller.is_cancelled:
            with suppress(queue.Empty):
                session = answer.get(timeout=0.1)
                if session is None:
                    return context
                return dataclasses.replace(
                    context,
                    cookies=cookies_for(session.cookies, url, context.referer),
                    user_agent=session.user_agent or None,
                )
        logger.warning("The browser did not tell its cookies.")
        return context

    def _read(self, answer: _Answer) -> None:
        page = self._open_page() or self._hidden_page()
        if page is None:
            answer.put(None)
            return
        try:
            page.read_session(answer.put)
        except Exception:  # The engine has its own kinds of errors
            logger.exception("The cookies of the browser cannot be read.")
            answer.put(None)

    def _hidden_page(self) -> BrowserPage | None:
        if self._hidden is None:
            if not self._data_dir.is_dir():
                return None  # The browser has never been used
            environment = WebEnvironment(self._data_dir, lambda _reason: self.close())
            try:
                environment.start()
            except (WebViewError, OSError) as exc:
                logger.error("The browser does not start: %s", exc)
                return None
            self._hidden = WebPage(environment)
        self._timer.start()
        return self._hidden

    def close(self) -> None:
        """Let the engine go."""
        self._timer.stop()
        page, self._hidden = self._hidden, None
        if page is not None:
            page.shut_down()
            page.deleteLater()

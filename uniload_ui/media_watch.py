"""Keeps the list of what one tab of the browser plays."""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, QTimer, Signal

from uniload_core.i18n import tr
from uniload_core.inspector import InspectionError
from uniload_core.manager import DownloadManager
from uniload_core.media_find import (
    FoundKind,
    FoundMedia,
    MediaFinder,
    NetworkReply,
    video_page_address,
)
from uniload_core.models import EngineKind, MediaCategory, ProbeResult, RequestContext
from uniload_ui.browser_page import BrowserPage
from uniload_ui.workers import InspectWorker, LoginSource, format_bytes

logger = logging.getLogger(__name__)

# Sites change the address several times while a page opens
_SETTLE_MS = 1500
_MAX_FRAMES = 40


class PageInspectWorker(InspectWorker):
    """Asks yt-dlp about a page, but only if its address is that of a video."""

    def run(self) -> None:
        address = video_page_address(self._url)
        if address is None:
            self.probe_failed.emit("")
            return
        self._url = address
        super().run()

    def _ask(self) -> ProbeResult:
        """Nobody has pressed a button yet, so the login is used only if it is needed."""
        try:
            return self._inspect(self._context)
        except InspectionError:
            if self._login is None:
                raise
        return self._inspect(self._signed_in())


class MediaWatch(QObject):
    """Follows one page. What it finds belongs to the document that the page shows."""

    changed = Signal()

    def __init__(
        self, page: BrowserPage, manager: DownloadManager, login: LoginSource | None = None
    ) -> None:
        super().__init__(page)
        self._page = page
        self._manager = manager
        self._login = login
        self._finder = MediaFinder()
        self._worker: InspectWorker | None = None
        self._current = ""  # Address that the worker asks about
        self._asked = ""  # Address of the page, once it was asked about
        self._page_url = ""  # Address of the video that was found by it
        self._frames: dict[str, bool] = {}  # Players and other frames: was it asked about?
        self._probes: dict[str, ProbeResult] = {}
        self.is_announced = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_SETTLE_MS)
        self._timer.timeout.connect(self._ask_about_page)
        self._connections = [
            page.document_changed.connect(self._on_document),
            page.address_changed.connect(lambda _address: self._on_address()),
            page.frame_opened.connect(self._on_frame),
            page.reply_seen.connect(self._on_reply),
            page.playlist_read.connect(self._on_playlist),
        ]

    @property
    def items(self) -> list[FoundMedia]:
        return self._finder.items

    def context_of(self, item: FoundMedia) -> RequestContext:
        """What a server needs to know to give the same as to the browser."""
        is_stream = item.kind in {FoundKind.HLS, FoundKind.DASH}
        return RequestContext(
            referer=item.referer or None,
            title=self.title if is_stream else None,
            from_browser=True,
        )

    @property
    def title(self) -> str:
        return " ".join(self._page.title.split()) or tr("browser.media.nameless")

    def probe_of(self, item: FoundMedia) -> ProbeResult | None:
        """What yt-dlp has already told about a page."""
        return self._probes.get(item.url)

    def stop(self) -> None:
        """The tab is closing: nothing more is needed."""
        for connection in self._connections:
            QObject.disconnect(connection)
        self._connections.clear()
        self._timer.stop()
        self._forget_all()

    def _forget_all(self) -> None:
        self._frames.clear()
        self._probes.clear()
        self._forget_page()
        self._drop_worker()
        self._finder.clear()

    def _forget_page(self) -> None:
        if self._asked and self._current == self._asked:
            self._drop_worker()
        if self._page_url:
            self._finder.remove_page(self._page_url)
        self._asked = self._page_url = ""

    def _drop_worker(self) -> None:
        worker, self._worker = self._worker, None
        self._current = ""
        if worker is not None:
            worker.cancel()

    def _on_document(self) -> None:
        self._forget_all()
        self.is_announced = False
        self._timer.start()
        self.changed.emit()

    def _on_address(self) -> None:
        """A script may show the next video without opening another document."""
        address = self._page.address.partition("#")[0]
        if address == self._asked:
            return
        if self._asked:
            self._forget_page()
            self.is_announced = bool(self.items)
            self.changed.emit()
        self._timer.start()

    def _on_frame(self, address: str) -> None:
        """A player of another site may be built into the page."""
        if (
            address.startswith(("http://", "https://"))
            and address not in self._frames
            and len(self._frames) < _MAX_FRAMES
        ):
            self._frames[address] = False
            if self._asked:
                self._ask_next()

    def _ask_about_page(self) -> None:
        address = self._page.address.partition("#")[0]
        if address.startswith(("http://", "https://")) and address != self._asked:
            self._asked = address
            self._drop_worker()
            self._ask(address)

    def _ask_next(self) -> None:
        """One at a time: most of the frames are advertisements and take no time."""
        if self._worker is not None:
            return
        for address, is_asked in self._frames.items():
            if not is_asked:
                self._frames[address] = True
                self._ask(address)
                return

    def _ask(self, address: str) -> None:
        context = RequestContext(referer=self._page.address or None, from_browser=True)
        worker = PageInspectWorker(self._manager, address, context=context, login=self._login)
        worker.probe_ready.connect(lambda result: self._on_probe(worker, result))
        worker.probe_failed.connect(lambda reason: self._on_probe_failed(worker, reason))
        self._worker = worker
        self._current = address
        worker.start()

    def _on_probe(self, worker: InspectWorker, result: object) -> None:
        if worker is not self._worker:
            return
        is_page = self._current == self._asked
        self._worker = None
        if (
            isinstance(result, ProbeResult)
            and result.engine is EngineKind.MEDIA
            and (result.formats or result.title)
        ):
            self._probes[result.source_url] = result
            if is_page:
                self._page_url = result.source_url
            self._finder.add_page(self._describe(result))
            self.changed.emit()
        self._ask_next()

    def _describe(self, result: ProbeResult) -> FoundMedia:
        videos = [item for item in result.formats if item.category is MediaCategory.VIDEO]
        best = next(iter(videos or result.formats), None)
        height = best.height if best is not None else None
        width = best.width if best is not None else None
        return FoundMedia(
            url=result.source_url,
            kind=FoundKind.PAGE,
            name=result.title or "",
            height=min(height, width or height) if height else None,
            duration_sec=result.duration_sec,
            size_bytes=(best.filesize_bytes or best.filesize_approx_bytes) if best else None,
            is_size_exact=False,
            is_audio=best is not None and not videos,
            referer=self._page.address,
        )

    def _on_probe_failed(self, worker: InspectWorker, reason: str) -> None:
        if worker is not self._worker:
            return
        self._worker = None
        if reason:
            logger.info("yt-dlp found nothing on the page: %s", reason)
        self._ask_next()

    def _on_reply(self, reply: NetworkReply) -> None:
        count = len(self.items)
        self._finder.add_reply(reply)
        if len(self.items) != count:
            self.changed.emit()

    def _on_playlist(self, found: tuple[NetworkReply, str | None]) -> None:
        self._finder.add_playlist(*found)
        self.changed.emit()


def format_duration(seconds: float) -> str:
    """Write a length as 1:02:03 or 2:03, which a screen reader reads as a time."""
    minutes, rest = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{rest:02}" if hours else f"{minutes}:{rest:02}"


def describe_media(item: FoundMedia, title: str) -> str:
    """One line of the list: name, type, quality, length, size."""
    size = format_bytes(item.size_bytes) if item.size_bytes else tr("browser.media.size_unknown")
    if item.size_bytes and not item.is_size_exact:
        size = tr("browser.media.size_about", size=size)
    name = "page_audio" if item.is_audio else item.kind.value
    kind = tr(f"browser.media.kind.{name}", container=item.container).strip()
    parts = [
        " ".join((item.name or title).split()),
        kind,
        f"{item.height}p" if item.height else "",
        format_duration(item.duration_sec) if item.duration_sec else "",
        size,
    ]
    return ", ".join(part for part in parts if part)

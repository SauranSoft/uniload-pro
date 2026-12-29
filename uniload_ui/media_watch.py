"""Keeps the list of what one tab of the browser plays."""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, QTimer, Signal

from uniload_core.i18n import tr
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
from uniload_ui.workers import InspectWorker, format_bytes

logger = logging.getLogger(__name__)

# Sites change the address several times while a page opens
_SETTLE_MS = 1500


class PageInspectWorker(InspectWorker):
    """Asks yt-dlp about a page, but only if its address is that of a video."""

    def run(self) -> None:
        address = video_page_address(self._url)
        if address is None:
            self.probe_failed.emit("")
            return
        self._url = address
        super().run()


class MediaWatch(QObject):
    """Follows one page. What it finds belongs to the document that the page shows."""

    changed = Signal()

    def __init__(self, page: BrowserPage, manager: DownloadManager) -> None:
        super().__init__(page)
        self._page = page
        self._manager = manager
        self._finder = MediaFinder()
        self._worker: InspectWorker | None = None
        self._asked = ""
        self.page_probe: ProbeResult | None = None
        self.is_announced = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_SETTLE_MS)
        self._timer.timeout.connect(self._ask_about_page)
        page.document_changed.connect(self._on_document)
        page.address_changed.connect(lambda _address: self._on_address())
        page.reply_seen.connect(self._on_reply)
        page.playlist_read.connect(self._on_playlist)

    @property
    def items(self) -> list[FoundMedia]:
        return self._finder.items

    def context_of(self, item: FoundMedia) -> RequestContext:
        """What a server needs to know to give the same as to the browser."""
        is_stream = item.kind in {FoundKind.HLS, FoundKind.DASH}
        return RequestContext(
            referer=item.referer or None,
            title=self.title if is_stream else None,
        )

    @property
    def title(self) -> str:
        return " ".join(self._page.title.split()) or tr("browser.media.nameless")

    def stop(self) -> None:
        """The tab is closing: nothing more is needed."""
        self._timer.stop()
        self._forget_page()

    def _forget_page(self) -> None:
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.cancel()
        self._asked = ""
        self.page_probe = None
        self._finder.set_page(None)

    def _on_document(self) -> None:
        self._forget_page()
        self._finder.clear()
        self.is_announced = False
        self._timer.start()
        self.changed.emit()

    def _on_address(self) -> None:
        """A script may show the next video without opening another document."""
        address = self._page.address.partition("#")[0]
        if address == self._asked:
            return
        if self.page_probe is not None or self._worker is not None:
            self._forget_page()
            self.is_announced = bool(self.items)
            self.changed.emit()
        self._timer.start()

    def _ask_about_page(self) -> None:
        address = self._page.address.partition("#")[0]
        if not address.startswith(("http://", "https://")) or address == self._asked:
            return
        self._asked = address
        worker = PageInspectWorker(self._manager, address)
        worker.probe_ready.connect(lambda result: self._on_probe(worker, result))
        worker.probe_failed.connect(lambda reason: self._on_probe_failed(worker, reason))
        self._worker = worker
        worker.start()

    def _on_probe(self, worker: InspectWorker, result: object) -> None:
        if worker is not self._worker or not isinstance(result, ProbeResult):
            return
        self._worker = None
        if result.engine is not EngineKind.MEDIA or not (result.formats or result.title):
            return
        self.page_probe = result
        videos = [item for item in result.formats if item.category is MediaCategory.VIDEO]
        best = next(iter(videos or result.formats), None)
        self._finder.set_page(
            FoundMedia(
                url=result.source_url,
                kind=FoundKind.PAGE,
                name=result.title or "",
                height=min(best.height, best.width or best.height)
                if best is not None and best.height
                else None,
                duration_sec=result.duration_sec,
                size_bytes=(best.filesize_bytes or best.filesize_approx_bytes) if best else None,
                is_size_exact=False,
            )
        )
        self.changed.emit()

    def _on_probe_failed(self, worker: InspectWorker, reason: str) -> None:
        if worker is self._worker:
            self._worker = None
            if reason:
                logger.info("yt-dlp found nothing on the page: %s", reason)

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
    kind = tr(f"browser.media.kind.{item.kind.value}", container=item.container).strip()
    parts = [
        " ".join((item.name or title).split()),
        kind,
        f"{item.height}p" if item.height else "",
        format_duration(item.duration_sec) if item.duration_sec else "",
        size,
    ]
    return ", ".join(part for part in parts if part)

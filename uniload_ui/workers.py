"""Qt background worker adapters over frozen uniload_core for v13.0 UI."""

from __future__ import annotations

import asyncio
import logging
import sys
import threading
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QThread, Signal

from uniload_core.config import QUALITY_BEST
from uniload_core.engines import DownloadController
from uniload_core.i18n import tr
from uniload_core.inspector import InspectionError
from uniload_core.manager import DownloadManager
from uniload_core.models import (
    ProbeResult,
    ProgressSnapshot,
    RequestContext,
)
from uniload_core.security import SecurityError
from uniload_core.transfer import TransferCancelledError, TransferMonitor

logger = logging.getLogger(__name__)


def _run_async_coro[T](coro: Coroutine[Any, Any, T]) -> T:
    """Run an async coroutine using SelectorEventLoop on Windows for curl_cffi."""
    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    return asyncio.run(coro, loop_factory=loop_factory)


def format_bytes(num_bytes: int | None) -> str:
    """Format a byte count as a compact size in the interface language."""
    if num_bytes is None or num_bytes < 0:
        return tr("unit.unknown")
    if num_bytes < 1024:
        return tr("unit.b", value=num_bytes)
    if num_bytes < 1024 * 1024:
        return tr("unit.kb", value=f"{num_bytes / 1024:.1f}")
    if num_bytes < 1024 * 1024 * 1024:
        return tr("unit.mb", value=f"{num_bytes / (1024 * 1024):.1f}")
    return tr("unit.gb", value=f"{num_bytes / (1024 * 1024 * 1024):.2f}")


def play_ui_sound(event_type: str) -> None:
    """Play lightweight non-blocking audio cues on Windows for accessibility feedback."""
    if sys.platform != "win32":
        return

    def _beep() -> None:
        try:
            import winsound

            if event_type == "start":
                winsound.Beep(880, 90)
                time.sleep(0.04)
                winsound.Beep(1174, 110)
            elif event_type == "success":
                winsound.Beep(784, 140)
                time.sleep(0.06)
                winsound.Beep(1046, 220)
            elif event_type == "error":
                winsound.Beep(220, 350)
            elif event_type == "probe":
                winsound.Beep(660, 80)
        except (ImportError, RuntimeError, OSError) as exc:
            logger.debug("UI sound skipped: %s", exc)

    threading.Thread(target=_beep, daemon=True).start()


@dataclass(frozen=True, slots=True)
class DownloadRequest:
    """User-confirmed download specification produced by AddDownloadDialog."""

    url: str
    requested_mode: str = "video"
    quality_label: str = QUALITY_BEST
    selected_format_id: str | None = None
    probe: ProbeResult | None = None
    context: RequestContext | None = None
    task_id: str | None = None  # Existing history row to retry/restart in place


class InspectWorker(QThread):
    """Background worker that probes a URL via DownloadManager.inspect_url."""

    probe_ready = Signal(object)
    probe_failed = Signal(str)

    def __init__(
        self,
        manager: DownloadManager,
        url: str,
        *,
        requested_mode: str = "video",
        context: RequestContext | None = None,
    ) -> None:
        super().__init__()
        self._manager = manager
        self._url = url
        self._requested_mode = requested_mode
        self._context = context

    def run(self) -> None:
        """Probe the target URL and emit either ProbeResult or a Russian error message."""
        try:
            result = _run_async_coro(
                self._manager.inspect_url(
                    self._url,
                    context=self._context,
                    requested_mode=self._requested_mode,
                    fetch_media_formats=True,
                )
            )
            self.probe_ready.emit(result)
        except (InspectionError, SecurityError, OSError) as exc:
            self.probe_failed.emit(str(exc))
        except Exception as exc:
            logger.exception("Unexpected error during URL inspection")
            self.probe_failed.emit(tr("worker.inspect_failed", error=exc))


class SingleDownloadWorker(QThread):
    """Background worker executing one DownloadRequest via DownloadManager.download_single."""

    progress_updated = Signal(object)
    task_finished = Signal(object)
    worker_failed = Signal(str)

    def __init__(
        self,
        manager: DownloadManager,
        request: DownloadRequest,
    ) -> None:
        super().__init__()
        self._manager = manager
        self._request = request
        self.controller = DownloadController()

    @property
    def is_paused(self) -> bool:
        """Return True while the task is paused."""
        return self.controller.is_paused

    def toggle_pause(self) -> bool:
        """Toggle pause state and return True if now paused."""
        return self.controller.toggle_pause()

    def cancel(self, *, wipe: bool = True) -> None:
        """Cancel the active download and optionally wipe staging files."""
        self.controller.request_cancel(wipe=wipe)

    def _on_snapshot(self, snapshot: ProgressSnapshot) -> None:
        self.progress_updated.emit(snapshot)

    def run(self) -> None:
        """Run the single download task inside a SelectorEventLoop."""
        try:
            task = _run_async_coro(
                self._manager.download_single(
                    self._request.url,
                    requested_mode=self._request.requested_mode,
                    quality_label=self._request.quality_label,
                    selected_format_id=self._request.selected_format_id,
                    context=self._request.context,
                    controller=self.controller,
                    progress_callback=self._on_snapshot,
                    probe=self._request.probe,
                    task_id=self._request.task_id,
                )
            )
            self.task_finished.emit(task)
        except Exception as exc:
            logger.exception("Unhandled error in SingleDownloadWorker")
            self.worker_failed.emit(tr("worker.download_failed", error=exc))


class BatchDownloadWorker(QThread):
    """Background worker executing a batch of imported URLs via DownloadManager.download_batch."""

    progress_updated = Signal(object)
    batch_finished = Signal(object)
    worker_failed = Signal(str)

    def __init__(
        self,
        manager: DownloadManager,
        urls: list[str],
        *,
        requested_mode: str = "video",
        quality_label: str = QUALITY_BEST,
    ) -> None:
        super().__init__()
        self._manager = manager
        self._urls = urls
        self._requested_mode = requested_mode
        self._quality_label = quality_label
        self.controller = DownloadController()

    @property
    def is_paused(self) -> bool:
        """Return True while the batch is paused."""
        return self.controller.is_paused

    def toggle_pause(self) -> bool:
        """Toggle pause state and return True if now paused."""
        return self.controller.toggle_pause()

    def cancel(self, *, wipe: bool = True) -> None:
        """Cancel the active batch download."""
        self.controller.request_cancel(wipe=wipe)

    def _on_snapshot(self, snapshot: ProgressSnapshot) -> None:
        self.progress_updated.emit(snapshot)

    def run(self) -> None:
        """Run batch download inside a SelectorEventLoop."""
        try:
            summary = _run_async_coro(
                self._manager.download_batch(
                    self._urls,
                    requested_mode=self._requested_mode,
                    quality_label=self._quality_label,
                    controller=self.controller,
                    progress_callback=self._on_snapshot,
                )
            )
            self.batch_finished.emit(summary)
        except Exception as exc:
            logger.exception("Unhandled error in BatchDownloadWorker")
            self.worker_failed.emit(tr("worker.batch_failed", error=exc))


ComponentAction = Callable[[Callable[[str], None], TransferMonitor], object]


class ComponentTaskWorker(QThread):
    """Runs one component action (install, reinstall, update) off the UI thread.

    The action receives a progress callback and a TransferMonitor; progress text, percent
    and the moment when cancelling is no longer possible are forwarded to the window.
    """

    progress = Signal(str)
    percent = Signal(int)
    finalizing = Signal()
    finished_ok = Signal(object)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, action: ComponentAction) -> None:
        super().__init__()
        self._action = action
        self._monitor = TransferMonitor(
            on_percent=self.percent.emit, on_finalize=self.finalizing.emit
        )

    def cancel(self) -> bool:
        """Ask the action to stop; False if it is already installing."""
        return self._monitor.cancel()

    def run(self) -> None:
        try:
            result = self._action(self.progress.emit, self._monitor)
        except TransferCancelledError:
            self.cancelled.emit()
            return
        except Exception as exc:  # Reported to the user; the program keeps working
            logger.warning("Component action failed: %s", exc)
            self.failed.emit(str(exc))
            return
        self.finished_ok.emit(result)

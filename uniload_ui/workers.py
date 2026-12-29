"""Qt background worker adapters over frozen uniload_core for v13.0 UI."""

from __future__ import annotations

import asyncio
import logging
import sys
import threading
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol

from PySide6.QtCore import QThread, QTimer, Signal, SignalInstance

from uniload_core.browser_file import BrowserFile
from uniload_core.config import QUALITY_BEST
from uniload_core.engines import DownloadController, EngineCancelledError
from uniload_core.engines.cancellation import CANCEL_GRACE_SEC, until_cancelled
from uniload_core.error_text import describe_error
from uniload_core.i18n import tr
from uniload_core.inspector import InspectionError, RefusedError, WebPageError
from uniload_core.manager import DownloadManager
from uniload_core.models import (
    ProbeResult,
    ProgressSnapshot,
    RequestContext,
    SavedData,
)
from uniload_core.security import SecurityError
from uniload_core.transfer import TransferCancelledError, TransferMonitor

logger = logging.getLogger(__name__)


# A site that refuses the program often opens in the browser
_REFUSALS: Final[frozenset[int]] = frozenset({401, 403})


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
    folder: Path | None = None  # Move the finished file of that row to this folder
    browser_file: BrowserFile | None = None  # The browser itself gets the file


class LoginSource(Protocol):
    """Knows how the sites know the browser."""

    def add_to(
        self, context: RequestContext, url: str, controller: DownloadController
    ) -> RequestContext: ...


# Every started worker is kept here until its thread has really ended. A window drops its own
# reference as soon as the result arrives, a moment before the thread ends, and destroying a
# QThread that is still running aborts the whole program.
_RUNNING: set[BackgroundWorker] = set()


class BackgroundWorker(QThread):
    """QThread that cannot be destroyed while it is running."""

    def start(
        self, priority: QThread.Priority = QThread.Priority.InheritPriority
    ) -> None:
        _RUNNING.add(self)
        self.finished.connect(self._schedule_release)
        super().start(priority)

    def _schedule_release(self) -> None:
        # From a timer: the object must not be deleted inside its own signal handler
        QTimer.singleShot(0, self._release)

    def _release(self) -> None:
        self.wait()
        _RUNNING.discard(self)


def wait_for_running_workers(*, timeout_ms: int) -> bool:
    """Wait at exit until all workers have ended; False if one is still running."""
    deadline = time.monotonic() + timeout_ms / 1000
    for worker in list(_RUNNING):
        left_ms = max(0, int((deadline - time.monotonic()) * 1000))
        if worker.isRunning() and not worker.wait(left_ms):
            return False
        _RUNNING.discard(worker)
    return True


class InspectWorker(BackgroundWorker):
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
        login: LoginSource | None = None,
    ) -> None:
        super().__init__()
        self._manager = manager
        self._url = url
        self._requested_mode = requested_mode
        self._context = context
        self._login = login
        # After a failure: the link leads to a page for a person, not for a download
        self.is_for_browser = False
        self._controller = DownloadController()

    def cancel(self) -> None:
        """The answer is no longer needed: end soon and emit nothing."""
        self._controller.request_cancel()

    def _signed_in(self) -> RequestContext | None:
        """The context with the login of the browser, if the link comes from there."""
        context = self._context
        if context is None or not context.from_browser or self._login is None:
            return context
        return self._login.add_to(context, self._url, self._controller)

    def _inspect(self, context: RequestContext | None) -> ProbeResult:
        return _run_async_coro(
            until_cancelled(
                self._manager.inspect_url(
                    self._url,
                    context=context,
                    requested_mode=self._requested_mode,
                    fetch_media_formats=True,
                ),
                self._controller,
            )
        )

    def _ask(self) -> ProbeResult:
        return self._inspect(self._signed_in())

    def run(self) -> None:
        """Probe the target URL and emit either ProbeResult or a Russian error message."""
        try:
            result = self._ask()
            self.probe_ready.emit(result)
        except EngineCancelledError:
            return
        except (InspectionError, SecurityError, OSError) as exc:
            self.is_for_browser = (
                isinstance(exc, WebPageError) and exc.is_ordinary_page
            ) or (isinstance(exc, RefusedError) and exc.status in _REFUSALS)
            self.probe_failed.emit(describe_error(exc))
        except Exception as exc:
            logger.exception("Unexpected error during URL inspection")
            self.probe_failed.emit(tr("worker.inspect_failed", error=exc))


class SingleDownloadWorker(BackgroundWorker):
    """Background worker executing one DownloadRequest via DownloadManager.download_single."""

    progress_updated = Signal(object)
    task_finished = Signal(object)
    worker_failed = Signal(str)

    def __init__(
        self,
        manager: DownloadManager,
        request: DownloadRequest,
        *,
        item_index: int = 1,
        item_count: int = 1,
        login: LoginSource | None = None,
    ) -> None:
        super().__init__()
        self._manager = manager
        self._request = request
        self._login = login
        self._item_index = item_index
        self._item_count = item_count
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

    def _context(self) -> RequestContext | None:
        """What the server needs to know; the login of the browser as it is now."""
        request = self._request
        context, task_id = request.context, request.task_id
        if (
            context is None
            or not context.from_browser
            or self._login is None
            or request.browser_file is not None
            or (task_id and self._manager.saved_data(task_id) is SavedData.FINISHED)
        ):
            return context
        return self._login.add_to(context, request.url, self.controller)

    def run(self) -> None:
        """Run the single download task inside a SelectorEventLoop."""
        try:
            task = _run_async_coro(
                self._manager.download_single(
                    self._request.url,
                    requested_mode=self._request.requested_mode,
                    quality_label=self._request.quality_label,
                    selected_format_id=self._request.selected_format_id,
                    context=self._context(),
                    controller=self.controller,
                    progress_callback=self._on_snapshot,
                    probe=self._request.probe,
                    task_id=self._request.task_id,
                    folder=self._request.folder,
                    browser_file=self._request.browser_file,
                    item_index=self._item_index,
                    item_count=self._item_count,
                )
            )
            self.task_finished.emit(task)
        except Exception as exc:
            logger.exception("Unhandled error in SingleDownloadWorker")
            self.worker_failed.emit(tr("worker.download_failed", error=exc))


# Workers whose action had to be left behind; there are never more than a few
_ABANDONED: list[QThread] = []

ComponentAction = Callable[[Callable[[str], None], TransferMonitor], object]


class ComponentTaskWorker(BackgroundWorker):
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
        self._live = True
        self._monitor = TransferMonitor(
            on_percent=lambda value: self._forward(self.percent, value),
            on_finalize=lambda: self._forward(self.finalizing),
        )

    def _forward(self, signal: SignalInstance, *args: object) -> None:
        if self._live:
            signal.emit(*args)

    def cancel(self) -> bool:
        """Ask the action to stop; False if it is already installing."""
        return self._monitor.cancel()

    def _run_action(self, outcome: list[Callable[[], None]]) -> None:
        try:
            result = self._action(
                lambda text: self._forward(self.progress, text), self._monitor
            )
        except TransferCancelledError:
            outcome.append(self.cancelled.emit)
        except Exception as exc:  # Reported to the user; the program keeps working
            logger.warning("Component action failed: %s", exc)
            error = str(exc)
            outcome.append(lambda: self.failed.emit(error))
        else:
            outcome.append(lambda: self.finished_ok.emit(result))

    def run(self) -> None:
        """Run the action in its own thread, so Cancel does not wait for a silent server.

        An action left behind stops at its next check and cannot install anything:
        TransferMonitor.finalize() refuses once Cancel has been accepted.
        """
        outcome: list[Callable[[], None]] = []
        action = threading.Thread(
            target=self._run_action, args=(outcome,), name="uniload-action", daemon=True
        )
        action.start()
        while action.is_alive() and not self._monitor.is_cancelled:
            action.join(0.1)
        action.join(CANCEL_GRACE_SEC)
        if outcome:
            outcome[0]()
            return
        self._live = False
        _ABANDONED.append(self)  # Its thread still refers to this object
        self.cancelled.emit()

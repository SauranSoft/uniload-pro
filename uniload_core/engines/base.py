"""Shared engine contracts, thread-safe pause/cancel controls, and progress throttling."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from uniload_core.config import PROGRESS_THROTTLE_SEC
from uniload_core.i18n import tr
from uniload_core.models import ProgressSnapshot

ProgressCallback = Callable[[ProgressSnapshot], None]


class EngineError(RuntimeError):
    """Base error raised when a download engine fails to complete a task."""


class EngineCancelledError(EngineError):
    """Raised internally when a user cancels an active download."""


class RemoteFileChangedError(EngineError):
    """The server now has another file at this address, so the link has to be checked again."""

    def __init__(self, message: str, *, other_size: bool) -> None:
        super().__init__(message)
        # A different size is proof; other marks can also differ between servers of one site
        self.other_size = other_size


class DownloadController:
    """Thread-safe pause and cancellation coordinator shared between UI and engines."""

    def __init__(self) -> None:
        self._cancel_event = threading.Event()
        self._run_event = threading.Event()
        self._run_event.set()  # Set means running; cleared means paused
        self._lock = threading.Lock()
        self._wipe_on_cancel = False
        self._pause_started_at: float | None = None
        self._total_paused_seconds = 0.0
        self._cancel_actions: list[Callable[[], None]] = []

    @contextmanager
    def on_cancel(self, action: Callable[[], None]) -> Iterator[None]:
        """Run an action as soon as Cancel is pressed inside this block, from any thread."""
        with self._lock:
            self._cancel_actions.append(action)
        if self.is_cancelled:
            action()
        try:
            yield
        finally:
            with self._lock:
                self._cancel_actions.remove(action)

    @property
    def is_cancelled(self) -> bool:
        """Return True if cancellation was requested."""
        return self._cancel_event.is_set()

    @property
    def is_paused(self) -> bool:
        """Return True if the download is currently paused."""
        return not self._run_event.is_set()

    @property
    def wipe_on_cancel(self) -> bool:
        """Return True if temporary files must be deleted upon cancellation."""
        with self._lock:
            return self._wipe_on_cancel

    def request_cancel(self, *, wipe: bool = True) -> None:
        """Request immediate cancellation and wake any paused workers."""
        with self._lock:
            self._wipe_on_cancel = wipe
            if self._pause_started_at is not None:
                self._total_paused_seconds += max(0.0, time.monotonic() - self._pause_started_at)
                self._pause_started_at = None
            actions = list(self._cancel_actions)
        self._cancel_event.set()
        self._run_event.set()
        for action in actions:
            action()

    def pause(self) -> None:
        """Pause active download workers."""
        if self._cancel_event.is_set():
            return
        with self._lock:
            if self._run_event.is_set():
                self._pause_started_at = time.monotonic()
                self._run_event.clear()

    def resume(self) -> None:
        """Resume paused download workers."""
        with self._lock:
            if not self._run_event.is_set():
                if self._pause_started_at is not None:
                    self._total_paused_seconds += max(
                        0.0, time.monotonic() - self._pause_started_at
                    )
                    self._pause_started_at = None
                self._run_event.set()

    def toggle_pause(self) -> bool:
        """Toggle pause state and return True if now paused."""
        with self._lock:
            if self._cancel_event.is_set():
                return False
            if self._run_event.is_set():
                self._pause_started_at = time.monotonic()
                self._run_event.clear()
                return True
            if self._pause_started_at is not None:
                self._total_paused_seconds += max(0.0, time.monotonic() - self._pause_started_at)
                self._pause_started_at = None
            self._run_event.set()
            return False

    def paused_duration_seconds(self) -> float:
        """Return cumulative seconds spent paused, including any active pause."""
        with self._lock:
            extra = (
                max(0.0, time.monotonic() - self._pause_started_at)
                if self._pause_started_at is not None
                else 0.0
            )
            return self._total_paused_seconds + extra

    def wait_if_paused_sync(self, poll_interval: float = 0.2) -> None:
        """Block a synchronous worker thread while paused; raise on cancel."""
        while not self._run_event.is_set():
            if self._cancel_event.is_set():
                raise EngineCancelledError(tr("core.cancelled_by_user"))
            self._run_event.wait(timeout=poll_interval)
        if self._cancel_event.is_set():
            raise EngineCancelledError(tr("core.cancelled_by_user"))

    async def wait_if_paused_async(self, poll_interval: float = 0.2) -> None:
        """Suspend an async coroutine while paused; raise on cancel."""
        while not self._run_event.is_set():
            if self._cancel_event.is_set():
                raise EngineCancelledError(tr("core.cancelled_by_user"))
            await asyncio.sleep(poll_interval)
        if self._cancel_event.is_set():
            raise EngineCancelledError(tr("core.cancelled_by_user"))


class ProgressThrottler:
    """Rate-limits progress callbacks and computes accurate pause-adjusted speed/ETA."""

    def __init__(
        self,
        callback: ProgressCallback | None,
        controller: DownloadController,
        *,
        min_interval_sec: float = PROGRESS_THROTTLE_SEC,
    ) -> None:
        self._callback = callback
        self._controller = controller
        self._min_interval_sec = min_interval_sec
        self._started_at = time.monotonic()
        self._paused_baseline = controller.paused_duration_seconds()
        self._last_emit_at = 0.0
        self._resumed_from = 0

    def reset_clock(self) -> None:
        """Reset speed/ETA timers when starting a new file."""
        self._started_at = time.monotonic()
        self._paused_baseline = self._controller.paused_duration_seconds()
        self._last_emit_at = 0.0
        self._resumed_from = 0

    def start_from(self, bytes_on_disk: int) -> None:
        """Measure speed from here: bytes of an earlier run did not arrive just now."""
        self._started_at = time.monotonic()
        self._paused_baseline = self._controller.paused_duration_seconds()
        self._resumed_from = bytes_on_disk

    def compute_metrics(
        self,
        downloaded_bytes: int,
        total_bytes: int | None,
    ) -> tuple[int, float, int | None]:
        """Compute (percent, speed_bps, eta_seconds) excluding paused time."""
        if downloaded_bytes < self._resumed_from:
            self.start_from(0)  # The server made the file start over
        wall_elapsed = max(0.0, time.monotonic() - self._started_at)
        paused_since_start = max(
            0.0,
            self._controller.paused_duration_seconds() - self._paused_baseline,
        )
        active_elapsed = max(0.001, wall_elapsed - paused_since_start)
        speed_bps = (downloaded_bytes - self._resumed_from) / active_elapsed

        if total_bytes and total_bytes > 0:
            percent = max(0, min(100, int((downloaded_bytes * 100) / total_bytes)))
            remaining = max(0, total_bytes - downloaded_bytes)
            eta_seconds = int(remaining / speed_bps) if speed_bps > 1.0 else None
        else:
            percent = 0
            eta_seconds = None

        return percent, speed_bps, eta_seconds

    def emit(self, snapshot: ProgressSnapshot, *, force: bool = False) -> None:
        """Emit snapshot immediately if forced or if throttle interval elapsed.

        A new percentage is no reason to hurry: a small file has a hundred of them in an
        instant, and the window would do nothing but show them.
        """
        if self._callback is None:
            return
        now = time.monotonic()
        if not force and now - self._last_emit_at < self._min_interval_sec:
            return
        self._last_emit_at = now
        self._callback(snapshot)


def format_speed(speed_bps: float | None) -> str:
    """Format byte-per-second throughput in human-readable units."""
    if speed_bps is None or speed_bps <= 0:
        return "---"
    if speed_bps >= 1024 * 1024:
        return tr("unit.speed.mb", value=f"{speed_bps / (1024 * 1024):.2f}")
    if speed_bps >= 1024:
        return tr("unit.speed.kb", value=f"{speed_bps / 1024:.1f}")
    return tr("unit.speed.b", value=int(speed_bps))


def format_eta(eta_seconds: int | None) -> str:
    """Format remaining seconds into a compact duration in the interface language."""
    if eta_seconds is None or eta_seconds < 0:
        return "---"
    hours, rem = divmod(int(eta_seconds), 3600)
    minutes, seconds = divmod(rem, 60)
    if hours > 0:
        return tr("core.eta.hours", hours=hours, minutes=minutes)
    if minutes > 0:
        return tr("core.eta.minutes", minutes=minutes, seconds=seconds)
    return tr("core.eta.seconds", seconds=seconds)

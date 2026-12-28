"""Progress and cancellation for one component or program update download.

The UI thread creates a TransferMonitor and calls cancel(); the worker thread reports bytes
and stops at the next check. Nothing here depends on the interface.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Final

PercentCallback = Callable[[int], None]
# Signatures and manifests are tiny: a bar jumping 0-100 for each of them only distracts
_MIN_REPORTED_BYTES: Final[int] = 1024 * 1024
_CANCEL_POLL_SEC: Final[float] = 0.1


class TransferCancelledError(Exception):
    """The user cancelled the download; nothing has been installed."""


class TransferMonitor:
    """Shared by the UI thread (cancel) and the worker thread (report, finalize)."""

    def __init__(
        self,
        *,
        on_percent: PercentCallback | None = None,
        on_finalize: Callable[[], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
        is_paused: Callable[[], bool] | None = None,
        wait_for_internet: Callable[[BaseException], bool] | None = None,
    ) -> None:
        self._should_cancel = should_cancel
        self._is_paused = is_paused
        self._wait_for_internet = wait_for_internet
        self._on_percent = on_percent
        self._on_finalize = on_finalize
        self._lock = threading.Lock()
        self._cancelled = False
        self._finalizing = False
        self._last_percent: int | None = None

    def cancel(self) -> bool:
        """Ask the worker to stop. False if files are already being put in place."""
        with self._lock:
            if self._finalizing:
                return False
            self._cancelled = True
            return True

    @property
    def is_cancelled(self) -> bool:
        """True once cancelling was asked for, here or by the download that needs the file."""
        return self._cancelled or (self._should_cancel is not None and self._should_cancel())

    def check(self) -> None:
        """Raise TransferCancelledError if the user has cancelled."""
        if self.is_cancelled:
            raise TransferCancelledError

    def report(self, done: int, total: int | None) -> None:
        """Report downloaded bytes; the callback runs only when the whole percent changes."""
        self.check()
        if self._on_percent is None or total is None or total < _MIN_REPORTED_BYTES:
            return
        percent = max(0, min(100, done * 100 // total))
        if percent != self._last_percent:
            self._last_percent = percent
            self._on_percent(percent)

    @property
    def is_paused(self) -> bool:
        """Tell if the user has paused the download this transfer belongs to."""
        return self._is_paused is not None and self._is_paused()

    def wait_while_paused(self) -> None:
        """Return when the user goes on; raise TransferCancelledError on Cancel."""
        while self.is_paused:
            self.check()
            time.sleep(_CANCEL_POLL_SEC)
        self.check()

    def pause_after(self, exc: BaseException, seconds: float) -> bool:
        """Wait after a break; True if the internet was missing and the break does not count."""
        if self._wait_for_internet is not None and self._wait_for_internet(exc):
            return True
        deadline = time.monotonic() + seconds
        while (left := deadline - time.monotonic()) > 0:
            self.check()
            time.sleep(min(left, _CANCEL_POLL_SEC))
        return False

    def finalize(self) -> None:
        """Last chance to cancel; from here on files are replaced and must not be cut off."""
        with self._lock:
            if self.is_cancelled:
                raise TransferCancelledError
            self._finalizing = True
        if self._on_finalize is not None:
            self._on_finalize()

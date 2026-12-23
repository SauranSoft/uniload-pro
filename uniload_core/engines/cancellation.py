"""Prompt cancellation: Cancel must not wait until a silent server answers or times out.

Engines check for cancellation between data chunks. A stalled connection delivers no chunks,
so the check never ran and Cancel took as long as the network timeout.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import threading
from collections.abc import Callable, Coroutine
from typing import Any, Final

from uniload_core.engines.base import DownloadController, EngineCancelledError
from uniload_core.i18n import tr

_POLL_SEC: Final[float] = 0.1
# Time a cancelled operation gets to stop by itself and close its files
CANCEL_GRACE_SEC: Final[float] = 1.5


async def run_detached[T](func: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """Like asyncio.to_thread, but in a daemon thread that nobody has to wait for.

    asyncio.run() joins the threads of to_thread before it returns, which would bring the
    delay back for a call that is stuck in the network.
    """
    future: concurrent.futures.Future[T] = concurrent.futures.Future()
    future.set_running_or_notify_cancel()

    def _target() -> None:
        try:
            future.set_result(func(*args, **kwargs))
        except BaseException as exc:  # Handed over to the awaiting coroutine
            future.set_exception(exc)

    threading.Thread(target=_target, name="uniload-blocking", daemon=True).start()
    return await asyncio.wrap_future(future)


async def until_cancelled[T](
    work: Coroutine[Any, Any, T],
    controller: DownloadController,
    *,
    grace_sec: float = 0.0,
) -> T:
    """Await work, but raise EngineCancelledError soon after the user presses Cancel.

    grace_sec lets blocking work that checks the controller itself finish on its own first.
    """
    job = asyncio.ensure_future(work)
    try:
        while not controller.is_cancelled:
            done, _ = await asyncio.wait({job}, timeout=_POLL_SEC)
            if done:
                return job.result()
        if grace_sec > 0:
            await asyncio.wait({job}, timeout=grace_sec)
        if job.done():
            return job.result()
    finally:
        if not job.done():
            job.cancel()
            await asyncio.wait({job}, timeout=CANCEL_GRACE_SEC)
            if job.done() and not job.cancelled():
                job.exception()  # Mark as retrieved: cancellation is what gets reported
    raise EngineCancelledError(tr("core.cancelled_by_user"))

"""Tells a computer without internet from a site that does not work, and waits for the internet.

A site that is down is an ordinary failure, and a list goes on with its next link. Without
internet every link would fail the same way, so the download waits instead, however long.
"""

from __future__ import annotations

import errno
import logging
import threading
import time
from collections.abc import Callable
from typing import Any, Final

import curl_cffi
from curl_cffi.curl import CurlError
from yt_dlp.networking.exceptions import CertificateVerifyError, TransportError

from uniload_core.config import CoreConfig
from uniload_core.engines.base import (
    ConnectionLostError,
    DownloadController,
    EngineCancelledError,
)
from uniload_core.engines.cancellation import run_detached
from uniload_core.error_text import error_chain
from uniload_core.file_marks import parse_http_date
from uniload_core.i18n import tr
from uniload_core.security import HostNotFoundError
from uniload_core.system_proxy import as_curl_proxies, system_proxy
from uniload_core.ytdlp_guard import SSRFConnectionBlocked

logger = logging.getLogger(__name__)

# The page with which Windows itself finds out whether it is online. Networks with a login page
# answer something else, so its text counts too.
_WINDOWS_PAGE: Final[str] = "http://www.msftconnecttest.com/connecttest.txt"
_WINDOWS_TEXT: Final[bytes] = b"Microsoft Connect Test"
# If that page is blocked: a site with a certificate that no login page can show
_OTHER_SITE: Final[str] = "https://github.com/"
_CHECK_TIMEOUT_SEC: Final[float] = 6.0
# Connections of one download break together and share one answer
_ANSWER_IS_FRESH_SEC: Final[float] = 2.0
_FIRST_PAUSE_SEC: Final[float] = 3.0
_MAX_PAUSE_SEC: Final[float] = 10.0
# A network may block both pages above: the site itself is asked again after this time
_TRY_ANYWAY_SEC: Final[float] = 120.0

# Name not found, no connection, timeouts, broken transfers, an unreachable proxy
_CURL_CODES: Final[frozenset[int]] = frozenset({5, 6, 7, 16, 18, 28, 35, 52, 55, 56, 92, 97})
_SLOW_CURL_CODES: Final[frozenset[int]] = frozenset({6, 28})
_UNREACHABLE: Final[frozenset[int]] = frozenset({errno.ENETUNREACH, errno.EHOSTUNREACH})
_BUSY_STATUSES: Final[frozenset[int]] = frozenset({408, 425, 429, 500, 502, 503, 504})
_MAX_CHECKS: Final[int] = 4
# A name that does not exist and a silent server rarely get better, and the user is waiting
_MAX_SLOW_CHECKS: Final[int] = 2


class _LastAnswer:
    """What the last check of the internet has found out."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.checked_at = float("-inf")
        self.is_online = True


_last: Final = _LastAnswer()


def _answers(url: str, expected: bytes | None) -> bool:
    try:
        reply = curl_cffi.get(
            url,
            timeout=_CHECK_TIMEOUT_SEC,
            allow_redirects=False,
            proxies=as_curl_proxies(system_proxy(url)),
        )
    except (CurlError, OSError) as exc:
        logger.info("No answer from %s: %s", url, exc)
        return False
    return expected is None or expected in reply.content


def is_online() -> bool:
    """Tell whether this computer has internet at all."""
    with _last.lock:
        if time.monotonic() - _last.checked_at > _ANSWER_IS_FRESH_SEC:
            _last.is_online = _answers(_WINDOWS_PAGE, _WINDOWS_TEXT) or _answers(_OTHER_SITE, None)
            _last.checked_at = time.monotonic()
        return _last.is_online


def is_network_error(exc: BaseException) -> bool:
    """Tell whether an error can come from a missing connection."""
    found = False
    for cause in error_chain(exc):
        if isinstance(cause, SSRFConnectionBlocked | CertificateVerifyError):
            return False
        if isinstance(cause, CurlError):
            found = found or cause.code in _CURL_CODES
        elif isinstance(
            cause,
            ConnectionLostError | HostNotFoundError | TransportError | ConnectionError
            | TimeoutError,
        ) or (isinstance(cause, OSError) and cause.errno in _UNREACHABLE):
            found = True
    return found


def wait_for_internet(
    exc: BaseException | None, controller: DownloadController, tell: Callable[[], None]
) -> bool:
    """After a network error, wait as long as this computer has no internet.

    Returns True if it had to wait: then the attempt that failed does not count. `tell` is
    called once, before the waiting. Raises EngineCancelledError.
    """
    if exc is not None and not is_network_error(exc):
        return False
    if controller.is_cancelled or is_online():
        return False
    logger.warning("No internet; waiting for it.")
    tell()
    pause, deadline = _FIRST_PAUSE_SEC, time.monotonic() + _TRY_ANYWAY_SEC
    while True:
        if controller.wait_for_cancel(pause):
            raise EngineCancelledError(tr("core.cancelled_by_user"))
        if is_online() or time.monotonic() > deadline:
            logger.info("The internet is back, or it is time to try anyway.")
            return True
        pause = min(pause + 2.0, _MAX_PAUSE_SEC)


async def wait_for_internet_async(
    exc: BaseException, controller: DownloadController, tell: Callable[[], None]
) -> bool:
    """The same without blocking the event loop."""
    if not is_network_error(exc):
        return False
    return await run_detached(wait_for_internet, exc, controller, tell)


def parse_retry_after(raw_value: str | None, default_delay: float, max_delay: float) -> float:
    """Parse Retry-After (delta-seconds or HTTP-date, RFC 9110) within bounded limits."""
    if not raw_value:
        return min(default_delay, max_delay)
    try:
        parsed = float(raw_value.strip())
    except ValueError:
        when = parse_http_date(raw_value)
        if when is None:
            return min(default_delay, max_delay)
        parsed = when - time.time()
    return max(1.0, min(parsed, max_delay))


def pause_before_next_check(
    exc: BaseException, failures: int, config: CoreConfig
) -> float | None:
    """Return the pause before a link is checked again, or None if that is of no use.

    `failures` is how many checks in a row have failed, this one included.
    """
    limit, wanted = 0, None
    if is_network_error(exc):
        limit = _MAX_SLOW_CHECKS if _is_slow(exc) else _MAX_CHECKS
    for cause in error_chain(exc):
        if getattr(cause, "status", None) in _BUSY_STATUSES:
            limit, wanted = _MAX_CHECKS, _retry_after_of(cause)
            break
    if failures >= limit:
        return None
    delay = config.base_retry_delay_sec * 2 ** (failures - 1)
    return parse_retry_after(wanted, delay, config.max_retry_delay_sec)


def _is_slow(exc: BaseException) -> bool:
    return any(
        isinstance(cause, HostNotFoundError | TimeoutError)
        or (isinstance(cause, CurlError) and cause.code in _SLOW_CURL_CODES)
        or (isinstance(cause, TransportError) and "timed out" in str(cause))
        for cause in error_chain(exc)
    )


def _retry_after_of(exc: BaseException) -> str | None:
    """Read Retry-After from an error of the inspector or from one of yt-dlp."""
    own: Any = getattr(exc, "retry_after", None)
    headers: Any = getattr(getattr(exc, "response", None), "headers", None)
    value = own or (headers.get("Retry-After") if headers is not None else None)
    return str(value) if value else None

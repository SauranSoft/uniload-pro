"""Turns English error texts of curl, yt-dlp and SQLite into messages in the interface language.

The original text always goes to the log; a text nobody foresaw is shown as it is, because
an untranslated reason is still better than a wrong one.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator
from typing import Final

from curl_cffi.curl import CurlError

from uniload_core.i18n import tr
from uniload_core.security import sanitize_log_text
from uniload_core.storage import is_disk_full

_PROXY_RE: Final = re.compile(r"CONNECT tunnel|proxy CONNECT|from proxy", re.IGNORECASE)
_CURL_CODES: Final[dict[int, str]] = {
    5: "net.proxy",
    97: "net.proxy",
    6: "net.dns",
    7: "net.connect",
    8: "net.bad_reply",
    28: "net.timeout",
    35: "net.tls",
    51: "net.tls",
    58: "net.tls",
    60: "net.tls",
    77: "net.tls",
    83: "net.tls",
    91: "net.tls",
    16: "net.dropped",
    18: "net.dropped",
    52: "net.dropped",
    55: "net.dropped",
    56: "net.dropped",
    92: "net.dropped",
}

# The first match wins: "Video unavailable. This video has been removed" is about removal
_MEDIA_PATTERNS: Final[tuple[tuple[re.Pattern[str], str], ...]] = tuple(
    (re.compile(pattern, re.IGNORECASE), key)
    for pattern, key in (
        (r"\bprivate video|video is private", "media.error.private"),
        (r"members[- ]only|join this channel|available to this channel's members",
         "media.error.members"),
        (r"not a bot", "media.error.bot"),
        (r"confirm your age|age[- ]restricted|inappropriate for some users",
         "media.error.age"),
        (r"in your (country|location|region)|geo[- ]?restrict", "media.error.geo"),
        (r"has been removed|been terminated|no longer available|been deleted",
         "media.error.removed"),
        (r"premieres in|live event will begin", "media.error.not_started"),
        (r"\bDRM\b", "media.error.drm"),
        (r"\blogin required|\blog in\b|\blogged[- ]in\b|\bsign in\b|--cookies",
         "media.error.login"),
        (r"unsupported url|no connection adapters", "media.error.unsupported"),
        (r"requested format is not available|no video formats found", "media.error.no_format"),
        (r"video (is )?(unavailable|not available)|video is unavailable",
         "media.error.unavailable"),
        (r"getaddrinfo failed|service not known|(failed to|not) resolve|name resolution",
         "net.dns"),
        (r"certificate|\bSSL:|\bTLS", "net.tls"),
        (r"timed out|timeout", "net.timeout"),
        (r"connection refused|WinError 10061", "net.connect"),
        (r"connection (was )?(reset|aborted|broken)|remote end closed|WinError 1005[34]",
         "net.dropped"),
    )
)
_HTTP_STATUS_RE: Final = re.compile(r"HTTP Error (\d{3})", re.IGNORECASE)
_ANSI_RE: Final = re.compile(r"\x1b\[[0-9;]*m")
_YTDLP_PREFIX_RE: Final = re.compile(r"^(?:ERROR:\s*)?(?:\[[^\]\s]+\]\s*(?:[\w-]+:\s+)?)?")


def error_chain(exc: BaseException) -> Iterator[BaseException]:
    """Yield an error and everything that led to it, including what yt-dlp keeps aside."""
    queue: list[object] = [exc]
    seen: set[int] = set()
    while queue:
        item = queue.pop(0)
        if not isinstance(item, BaseException) or id(item) in seen:
            continue
        seen.add(id(item))
        yield item
        exc_info = getattr(item, "exc_info", None)
        if isinstance(exc_info, tuple) and len(exc_info) > 1:
            queue.append(exc_info[1])
        queue += [getattr(item, "cause", None), item.__cause__, item.__context__]


def describe_error(exc: BaseException) -> str:
    """Return the message of an exception; frequent technical ones are translated."""
    if isinstance(exc, sqlite3.Error):
        return _describe_history_error(exc)
    if is_disk_full(exc):
        return tr("core.disk.full")
    if not isinstance(exc, CurlError):
        return str(exc)
    text = str(exc)
    code = int(exc.code or 0)
    if not code:  # Raised by our own guard with a translated text
        return text
    if _PROXY_RE.search(text):
        return tr("net.proxy")
    key = _CURL_CODES.get(code)
    return tr(key) if key else tr("net.other", code=code)


def _describe_history_error(exc: sqlite3.Error) -> str:
    """Return the reason why the file with the history and settings cannot be used."""
    code = getattr(exc, "sqlite_errorcode", 0)
    # The journal of a file on a full disk cannot be created, which SQLite calls an I/O error
    if code & 0xFF == sqlite3.SQLITE_FULL or code == sqlite3.SQLITE_IOERR_SHMSIZE:
        return tr("core.db.disk_full")
    if code & 0xFF in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
        return tr("core.db.locked")
    return tr("core.db.unavailable", reason=exc)


def describe_media_error(raw_text: str) -> str:
    """Return a yt-dlp error message in the interface language."""
    text = _ANSI_RE.sub("", raw_text).strip()
    status = _HTTP_STATUS_RE.search(text)
    for pattern, key in _MEDIA_PATTERNS:
        if pattern.search(text):
            return tr(key)
    if status:
        return tr("core.turbo.http_error", status=status.group(1))
    return sanitize_log_text(_YTDLP_PREFIX_RE.sub("", text, count=1)) or tr("main.unknown")

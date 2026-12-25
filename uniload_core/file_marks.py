"""What a server says about a file, and whether two of its replies are about the same file.

A download is made of many replies. The file can be replaced on the server in the middle of
it, and the login page of a network can come instead of a part. Neither may get into the
result, so every reply is compared with the first one.
"""

from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from enum import Enum, auto
from typing import Any, Final, NamedTuple

from uniload_core.security import is_content_encoded

# No file is this large; a wrong header must not break the arithmetic or the history
MAX_FILE_BYTES: Final[int] = 2**53
_CONTENT_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^bytes\s+(?:(\d{1,19})-(\d{1,19})|\*)/(\d{1,30}|\*)$",
    re.IGNORECASE,
)
_REPR_DIGEST_RE: Final[re.Pattern[str]] = re.compile(
    r"(sha-?256|sha-?512|md5)\s*=\s*:([A-Za-z0-9+/=]+):",
    re.IGNORECASE,
)
_LEGACY_DIGEST_RE: Final[re.Pattern[str]] = re.compile(
    r"(sha-?256|sha-?512|md5)\s*=\s*([A-Za-z0-9+/=]+)",
    re.IGNORECASE,
)
_HEX_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-fA-F]+$")
_HTML_TYPES: Final[frozenset[str]] = frozenset({"text/html", "application/xhtml+xml"})
_TEXT_TYPES: Final[frozenset[str]] = frozenset(
    {"text/plain", "text/xml", "application/json", "application/xml"}
)
# A date this close to the time of the reply was made up for the reply (RFC 7232, 2.2.2)
_FRESH_DATE_SEC: Final[float] = 60.0


class ContentRange(NamedTuple):
    """Parsed Content-Range; first is None for "bytes */total", sent with status 416."""

    first: int | None
    total: int | None


class Likeness(Enum):
    """What a later reply is, compared with the first one."""

    SAME = auto()
    CHANGED = auto()  # Another version of the file
    PAGE = auto()  # A page or a message shown instead of the file


def parse_positive_int(raw_value: str | None) -> int | None:
    """Parse a size from a header; None if it is missing, wrong or beyond any real file."""
    if not raw_value:
        return None
    try:
        parsed = int(raw_value.strip())
    except ValueError:
        return None
    return parsed if 0 < parsed <= MAX_FILE_BYTES else None


def parse_content_range(raw_value: str | None) -> ContentRange | None:
    """Parse a Content-Range header; None if it is missing or malformed."""
    match = _CONTENT_RANGE_RE.match((raw_value or "").strip())
    if match is None:
        return None
    first = int(match[1]) if match[1] is not None else None
    return ContentRange(first, parse_positive_int(match[3]))


def parse_http_date(raw_value: str | None) -> float | None:
    """Parse an HTTP-date header such as Last-Modified into a POSIX timestamp."""
    if not raw_value:
        return None
    try:
        when = parsedate_to_datetime(raw_value.strip())
        return (when if when.tzinfo else when.replace(tzinfo=UTC)).timestamp()
    except (TypeError, ValueError, IndexError, OverflowError, OSError):
        return None


def mime_type(content_type: str | None) -> str | None:
    """Return the bare type of a Content-Type header, without the charset."""
    return (content_type or "").split(";", 1)[0].strip().lower() or None


def is_html(content_type: str | None) -> bool:
    """True if a reply is a web page."""
    return mime_type(content_type) in _HTML_TYPES


def file_date(headers: Mapping[str, Any]) -> str | None:
    """Return Last-Modified, unless the server puts the current time there."""
    modified = headers.get("last-modified")
    changed_at = parse_http_date(modified)
    replied_at = parse_http_date(headers.get("date")) or datetime.now(UTC).timestamp()
    if changed_at is None or replied_at - changed_at < _FRESH_DATE_SEC:
        return None
    return modified


@dataclass(frozen=True, slots=True)
class FileMarks:
    """Everything in the headers that tells one file, or one version of it, from another."""

    size: int | None = None
    etag: str | None = None
    modified: str | None = None
    mime: str | None = None

    @classmethod
    def of_reply(cls, status: int, headers: Mapping[str, Any]) -> FileMarks:
        """Read the marks of a reply. Header names must be lower-case or case-insensitive."""
        content_range = parse_content_range(headers.get("content-range"))
        size: int | None = None
        if is_content_encoded(headers.get("content-encoding")):
            pass  # Compressed on the way: the size is not that of the file
        elif content_range is not None:
            size = content_range.total
        elif status == 200:
            size = parse_positive_int(headers.get("content-length"))
        return cls(
            size=size,
            etag=headers.get("etag") or None,
            modified=file_date(headers),
            # Status 416 comes with an error page, which says nothing about the file
            mime=mime_type(headers.get("content-type")) if status != 416 else None,
        )

    def compare(self, seen: FileMarks) -> Likeness:
        """Tell what a later reply with the marks `seen` is."""
        same_size = self.size is not None and self.size == seen.size
        if not same_size and self._is_page_instead(seen):
            return Likeness.PAGE
        if self.size and seen.size and not same_size:
            return Likeness.CHANGED

        same_date = self.modified is not None and _is_same_date(self.modified, seen.modified)
        if self.etag and seen.etag:
            if _bare_tag(self.etag) == _bare_tag(seen.etag):
                return Likeness.SAME
            # Several servers behind one address often give one file different ETags
            return Likeness.SAME if same_date else Likeness.CHANGED
        if self.modified and seen.modified and not same_date:
            return Likeness.CHANGED
        return Likeness.SAME

    def _is_page_instead(self, seen: FileMarks) -> bool:
        if seen.mime in _HTML_TYPES:
            return self.mime not in _HTML_TYPES
        return seen.mime in _TEXT_TYPES and self.mime not in _HTML_TYPES | _TEXT_TYPES


def _bare_tag(etag: str) -> str:
    """Strip the weakness mark, which proxies add to the tag of an unchanged file."""
    return etag.strip().removeprefix("W/").strip('"')


def _is_same_date(first: str, second: str | None) -> bool:
    if second is None:
        return False
    moment = parse_http_date(first)
    return first == second or (moment is not None and moment == parse_http_date(second))


def _decode_digest_to_hex(raw_value: str, expected_hex_len: int) -> str | None:
    """Convert either raw hex or base64 digest into normalized lowercase hex."""
    cleaned = raw_value.strip().strip('"').strip(":")
    if not cleaned:
        return None
    if len(cleaned) == expected_hex_len and _HEX_RE.match(cleaned):
        return cleaned.lower()
    try:
        decoded = base64.b64decode(cleaned, validate=True)
    except (binascii.Error, ValueError):
        return None
    hex_val = decoded.hex().lower()
    return hex_val if len(hex_val) == expected_hex_len else None


def parse_server_checksum(headers: Mapping[str, str]) -> tuple[str | None, str | None]:
    """Extract integrity checksum (algorithm, lowercase_hex) from standard HTTP headers."""
    lowered = {k.lower(): v for k, v in headers.items()}
    if is_content_encoded(lowered.get("content-encoding")):
        return None, None  # The checksum of the compressed bytes says nothing about the file

    # 1. RFC 9530 Repr-Digest (e.g. sha-256=:base64:)
    repr_digest = lowered.get("repr-digest")
    if repr_digest:
        for algo_raw, b64_val in _REPR_DIGEST_RE.findall(repr_digest):
            algo = algo_raw.lower().replace("-", "")
            exp_len = {"sha256": 64, "sha512": 128, "md5": 32}.get(algo, 0)
            hex_val = _decode_digest_to_hex(b64_val, exp_len)
            if hex_val:
                return algo, hex_val

    # 2. Cloud storage explicit SHA-256 headers
    for header_name in ("x-amz-checksum-sha256", "x-checksum-sha256"):
        val = lowered.get(header_name)
        if val:
            hex_val = _decode_digest_to_hex(val, 64)
            if hex_val:
                return "sha256", hex_val

    # 3. Legacy RFC 3230 Digest header
    legacy_digest = lowered.get("digest")
    if legacy_digest:
        for algo_raw, b64_val in _LEGACY_DIGEST_RE.findall(legacy_digest):
            algo = algo_raw.lower().replace("-", "")
            exp_len = {"sha256": 64, "sha512": 128, "md5": 32}.get(algo, 0)
            hex_val = _decode_digest_to_hex(b64_val, exp_len)
            if hex_val:
                return algo, hex_val

    # 4. Legacy RFC 1864 Content-MD5 (non-security transport check). In a partial reply it is
    # the checksum of that part alone.
    content_md5 = lowered.get("content-md5")
    if content_md5 and "content-range" not in lowered:
        hex_val = _decode_digest_to_hex(content_md5, 32)
        if hex_val:
            return "md5", hex_val

    return None, None

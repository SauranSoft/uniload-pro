"""Security primitives: SSRF defense, path sanitization, MotW, log redaction, hashing."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import os
import re
import socket
import sys
import unicodedata
import urllib.parse
from collections.abc import Iterator, Mapping
from email.errors import HeaderParseError
from email.header import decode_header, make_header
from pathlib import Path
from typing import Final

from uniload_core.config import MAX_FILENAME_LENGTH, MAX_URL_LENGTH
from uniload_core.i18n import tr

logger = logging.getLogger(__name__)

_ALLOWED_SCHEMES: Final[frozenset[str]] = frozenset({"http", "https"})

_BLOCKED_HOSTNAMES: Final[frozenset[str]] = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
    }
)

_BLOCKED_HOST_SUFFIXES: Final[tuple[str, ...]] = (
    ".localhost",
    ".local",
    ".internal",
    ".home.arpa",
)

_WINDOWS_RESERVED_NAMES: Final[frozenset[str]] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        "CONIN$",
        "CONOUT$",
        *(f"COM{i}" for i in range(10)),
        *(f"LPT{i}" for i in range(10)),
        # Windows also reserves superscript digit variants (COM¹..COM³, LPT¹..LPT³)
        *(f"COM{d}" for d in "\u00b9\u00b2\u00b3"),
        *(f"LPT{d}" for d in "\u00b9\u00b2\u00b3"),
    }
)

# Halves of surrogate pairs cannot be sent or stored any more than control characters
_CONTROL_CHARS_RE: Final[re.Pattern[str]] = re.compile(r"[\x00-\x1f\x7f\ud800-\udfff]")
# Unicode categories that are invisible or reorder text (RTLO "exe.jpg" spoofing, ZWSP),
# and halves of surrogate pairs, which no file name can have
_INVISIBLE_UNICODE_CATEGORIES: Final[frozenset[str]] = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})
_JWT_SEGMENT_RE: Final[re.Pattern[str]] = re.compile(
    r"^[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}$"
)
# Headers that carry credentials and must never follow a redirect to another origin
_CREDENTIAL_HEADERS: Final[frozenset[str]] = frozenset(
    {"authorization", "proxy-authorization", "cookie"}
)
_WINDOWS_FORBIDDEN_CHARS_RE: Final[re.Pattern[str]] = re.compile(r'[<>:"/\\|?*]')
_MULTI_SPACE_RE: Final[re.Pattern[str]] = re.compile(r"\s+")
# filename*=UTF-8''name (RFC 8187), filename="name", and filename=a name without quotes
_NAME_EXTENDED_RE: Final[re.Pattern[str]] = re.compile(
    r"""(?:^|[;\s])filename\*\s*=\s*"?([\w.:+-]*)'[^']*'([^;"\s]*)""", re.IGNORECASE
)
_NAME_QUOTED_RE: Final[re.Pattern[str]] = re.compile(
    r'(?:^|[;\s])filename\s*=\s*"((?:[^"\\]|\\.)*)"', re.IGNORECASE
)
_NAME_BARE_RE: Final[re.Pattern[str]] = re.compile(
    r'(?:^|[;\s])filename\s*=\s*([^";][^;]*)', re.IGNORECASE
)
# Letters of Windows-1251 read as Latin-1: real Latin words never consist of accents only
_CYRILLIC_AS_LATIN_RE: Final[re.Pattern[str]] = re.compile("[\u00a8\u00b8\u00c0-\u00ff]{3}")
# An address typed or copied without https://
_BARE_ADDRESS_RE: Final[re.Pattern[str]] = re.compile(
    r"[^\s/\\:@?#.][^\s/\\:@?#]*\.[^\s/\\:@?#]*[^\s/\\:@?#.](?::\d{1,5})?(?:[/?#].*)?"
)
_INLINE_URL_RE: Final[re.Pattern[str]] = re.compile(r"https?://[^\s'\"<>]+", re.IGNORECASE)
_TOKEN_SEGMENT_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9_\-=~%+.]+$")
_MEDIA_INFO_URL_KEYS: Final[tuple[str, ...]] = (
    "url",
    "webpage_url",
    "manifest_url",
    "fragment_base_url",
)
_MEDIA_INFO_NESTED_KEYS: Final[tuple[str, ...]] = (
    "formats",
    "requested_formats",
    "requested_downloads",
    "entries",
)

_HASH_CHUNK_BYTES: Final[int] = 1024 * 1024
_MAX_SHOWN_HOST: Final[int] = 100


class SecurityError(ValueError):
    """Base exception for security validation failures."""


class InvalidURLError(SecurityError):
    """Raised when a URL is malformed, uses a forbidden scheme, or cannot be resolved."""


class HostNotFoundError(InvalidURLError):
    """Raised when nobody knows the address of a site, which also happens without a network."""


class SSRFBlockedError(SecurityError):
    """Raised when a URL resolves to a local, private, or non-global network address."""


class PathSecurityError(SecurityError):
    """Raised when a filesystem path escapes its permitted boundary directory."""


def _is_forbidden_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True if an IP address is non-global, private, loopback, or link-local."""
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.ipv4_mapped is not None:
            ip_obj = ip_obj.ipv4_mapped
        elif ip_obj.is_site_local:  # deprecated fec0::/10, still routed by some LANs
            return True

    return (
        not ip_obj.is_global
        or ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def is_forbidden_ip_text(raw_ip: str) -> bool:
    """Return True if a textual IP (zone index allowed) is a non-global destination."""
    try:
        return _is_forbidden_ip(ipaddress.ip_address(raw_ip.split("%", 1)[0]))
    except ValueError:
        return True


def _bad_host_error(hostname: str) -> InvalidURLError:
    """Describe a wrong site address; characters that nobody can see are spelled out."""
    shown = "".join(c if c.isprintable() else f"\\u{ord(c):04x}" for c in hostname)
    if len(shown) > _MAX_SHOWN_HOST:
        shown = f"{shown[:_MAX_SHOWN_HOST]}…"
    return InvalidURLError(tr("security.url.bad_host", host=shown))


def _hostname_to_ascii(hostname: str) -> str:
    """Convert an international name as browsers do: straße.de is not strasse.de."""
    # Most links do not need its tables, which take a while to load
    import idna  # noqa: PLC0415

    try:
        return idna.encode(hostname, uts46=True).decode("ascii")
    except idna.IDNAError:
        # The standard forbids emoji and "_" in such names, but browsers open them
        mapped = idna.uts46_remap(hostname, std3_rules=False)
        if "\u200c" in mapped or "\u200d" in mapped:
            raise  # Invisible, and a name that has them is another name
        return ".".join(
            label if label.isascii() else f"xn--{label.encode('punycode').decode('ascii')}"
            for label in mapped.split(".")
        )


def _normalize_ascii_hostname(hostname: str) -> str:
    """Return a hostname in ASCII, in small letters; reject empty and invalid ones."""
    cleaned = hostname.strip()
    try:
        ascii_host = cleaned if cleaned.isascii() else _hostname_to_ascii(cleaned)
        ascii_host = ascii_host.rstrip(".").lower()
        if not ascii_host:
            raise InvalidURLError(tr("security.url.no_host"))
        return ascii_host.encode("idna").decode("ascii")  # Checks the length of the parts
    except UnicodeError as exc:
        raise _bad_host_error(hostname) from exc


def _typed_hostname(parsed: urllib.parse.SplitResult) -> str | None:
    """Return the host as it was typed: urllib makes another letter of a final capital sigma."""
    host = parsed.netloc.rpartition("@")[2]
    return parsed.hostname if host.startswith("[") else host.partition(":")[0]


def _split_url(url: str) -> urllib.parse.SplitResult:
    """Split a link; urllib refuses addresses like [abc] and letters that hide a slash."""
    try:
        return urllib.parse.urlsplit(url)
    except ValueError as exc:
        address = re.split(r"[/?#]", url.partition("//")[2], maxsplit=1)[0]
        raise _bad_host_error(address.rpartition("@")[2]) from exc


def check_ssrf_host(
    hostname: str, port: int, *, allow_private_ips: bool = False, via_proxy: bool = False
) -> str:
    """Verify that a hostname and all its resolved IPs are safe global destinations.

    Returns the normalized ASCII hostname when validation succeeds. A proxy resolves names
    itself, so a name that is unknown here may still be good.
    """
    ascii_host = _normalize_ascii_hostname(hostname)

    if allow_private_ips:
        return ascii_host

    if ascii_host in _BLOCKED_HOSTNAMES or ascii_host.endswith(_BLOCKED_HOST_SUFFIXES):
        raise SSRFBlockedError(tr("security.internal_address", host=ascii_host))

    try:
        literal_ip = ipaddress.ip_address(ascii_host)
    except ValueError:
        literal_ip = None

    if literal_ip is not None:
        if _is_forbidden_ip(literal_ip):
            raise SSRFBlockedError(tr("security.internal_address", host=literal_ip))
        return ascii_host

    try:
        _resolve_checked_ips(ascii_host, port)
    except HostNotFoundError:
        if not via_proxy:
            raise
    return ascii_host


def _resolve_checked_ips(ascii_host: str, port: int) -> list[str]:
    """Resolve a hostname and return its addresses, failing if any address is non-global."""
    try:
        addr_infos = socket.getaddrinfo(ascii_host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise HostNotFoundError(tr("security.dns_failed", host=ascii_host)) from exc
    except OSError as exc:
        raise HostNotFoundError(tr("security.dns_failed", host=ascii_host)) from exc

    if not addr_infos:
        raise HostNotFoundError(tr("security.dns_failed", host=ascii_host))

    safe_ips: list[str] = []
    for _, _, _, _, sockaddr in addr_infos:
        raw_ip = str(sockaddr[0]).split("%", 1)[0]
        try:
            resolved_ip = ipaddress.ip_address(raw_ip)
        except ValueError as exc:
            raise SSRFBlockedError(tr("security.internal_address", host=raw_ip)) from exc
        if _is_forbidden_ip(resolved_ip):
            raise SSRFBlockedError(
                tr("security.internal_resolved", host=ascii_host, ip=resolved_ip)
            )
        ip_text = str(resolved_ip)
        if ip_text not in safe_ips:
            safe_ips.append(ip_text)
    return safe_ips


def build_resolve_pins(url: str, *, allow_private_ips: bool = False) -> list[str]:
    """Resolve and verify a URL host, returning libcurl CURLOPT_RESOLVE pin entries.

    Pinning the exact addresses that passed the SSRF check closes the DNS-rebinding
    window between validation and the actual connection made by libcurl.
    Returns an empty list when pinning is unnecessary (IP literal or private IPs allowed).
    """
    if allow_private_ips:
        return []
    parsed = urllib.parse.urlsplit(url)
    if not parsed.hostname:
        raise InvalidURLError(tr("security.url.no_host"))
    try:
        port = parsed.port
    except ValueError as exc:
        raise InvalidURLError(tr("security.url.bad_port")) from exc
    effective_port = port if port is not None else (
        443 if parsed.scheme.lower() == "https" else 80
    )

    ascii_host = _normalize_ascii_hostname(parsed.hostname)
    if ascii_host in _BLOCKED_HOSTNAMES or ascii_host.endswith(_BLOCKED_HOST_SUFFIXES):
        raise SSRFBlockedError(tr("security.internal_address", host=ascii_host))
    try:
        literal_ip = ipaddress.ip_address(ascii_host)
    except ValueError:
        literal_ip = None
    if literal_ip is not None:
        if _is_forbidden_ip(literal_ip):
            raise SSRFBlockedError(tr("security.internal_address", host=literal_ip))
        return []

    ips = _resolve_checked_ips(ascii_host, effective_port)
    joined = ",".join(f"[{ip}]" if ":" in ip else ip for ip in ips)
    return [f"{ascii_host}:{effective_port}:{joined}"]


def prepare_request_target(
    url: str,
    *,
    allow_private_ips: bool = False,
    via_proxy: bool = False,
) -> tuple[str, list[str]]:
    """Validate a URL and return (normalized_url, CURLOPT_RESOLVE pins) for one request.

    Blocking (does DNS); call it from a worker thread in async code. Through a proxy the
    proxy resolves names itself, so the URL is checked but not pinned.
    """
    if via_proxy or allow_private_ips:
        validated = validate_url(
            url, allow_private_ips=allow_private_ips, resolve_dns=True, via_proxy=via_proxy
        )
        return validated, []
    validated = validate_url(url, allow_private_ips=False, resolve_dns=False)
    return validated, build_resolve_pins(validated, allow_private_ips=False)


def validate_media_info_urls(
    info: Mapping[str, object],
    *,
    allow_private_ips: bool = False,
) -> None:
    """Reject yt-dlp info dicts whose page/format/manifest URLs point at non-global hosts.

    yt-dlp performs its own HTTP requests, so its extracted URLs (for example from the
    generic extractor scraping an arbitrary page) must be checked before downloading.
    Unresolvable hosts are ignored here; only confirmed private destinations are blocked.
    """
    if allow_private_ips:
        return

    urls: set[str] = set()

    def _collect(node: object, depth: int) -> None:
        if depth > 4 or not isinstance(node, Mapping):
            return
        for key in _MEDIA_INFO_URL_KEYS:
            value = node.get(key)
            # Any network scheme counts: rtmp/rtsp/mms formats are fetched by FFmpeg
            if isinstance(value, str) and "://" in value[:16]:
                urls.add(value)
        for key in _MEDIA_INFO_NESTED_KEYS:
            nested = node.get(key)
            if isinstance(nested, list):
                for item in nested:
                    _collect(item, depth + 1)

    _collect(info, 0)

    checked: set[tuple[str, int]] = set()
    for url in urls:
        try:
            parsed = urllib.parse.urlsplit(url)
            port = parsed.port
        except ValueError:
            continue
        if not parsed.hostname:
            continue
        effective_port = port if port is not None else (
            443 if parsed.scheme.lower() in {"https", "rtmps"} else 80
        )
        key = (parsed.hostname.lower(), effective_port)
        if key in checked:
            continue
        checked.add(key)
        try:
            check_ssrf_host(parsed.hostname, effective_port, allow_private_ips=False)
        except InvalidURLError:
            continue


def which_without_cwd(executable: str) -> Path | None:
    """Locate an executable on absolute PATH entries only (never the current directory).

    shutil.which on Windows may consult the current working directory first, which
    allows binary planting next to a downloaded file or a shortcut's start folder.
    """
    exe_suffixes = (".exe", ".com") if sys.platform == "win32" else ("",)
    names = (
        [executable]
        if Path(executable).suffix
        else [f"{executable}{suffix}" for suffix in exe_suffixes]
    )
    for raw_dir in os.environ.get("PATH", "").split(os.pathsep):
        entry = raw_dir.strip().strip('"')
        if not entry:
            continue
        folder = Path(entry)
        if not folder.is_absolute():
            continue
        for name in names:
            candidate = folder / name
            try:
                if candidate.is_file() and (
                    sys.platform == "win32" or os.access(candidate, os.X_OK)
                ):
                    return candidate
            except OSError:
                continue
    return None


def validate_url(
    raw_url: str,
    *,
    allow_private_ips: bool = False,
    resolve_dns: bool = True,
    via_proxy: bool = False,
) -> str:
    """Validate and normalize an HTTP/HTTPS URL with SSRF protection.

    Strips leading/trailing whitespace, UTF-8 BOM, and URL fragments while preserving
    case-sensitive paths and query strings.
    """
    if not isinstance(raw_url, str):
        raise InvalidURLError(tr("security.url.empty"))

    cleaned = raw_url.lstrip("\ufeff").strip()
    if not cleaned:
        raise InvalidURLError(tr("security.url.empty"))
    if len(cleaned) > MAX_URL_LENGTH:
        raise InvalidURLError(tr("security.url.too_long", limit=MAX_URL_LENGTH))
    if _CONTROL_CHARS_RE.search(cleaned):
        raise InvalidURLError(tr("security.url.control_chars"))

    parsed = _split_url(cleaned)
    scheme = parsed.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise InvalidURLError(tr("security.url.bad_scheme"))

    hostname = _typed_hostname(parsed)
    if not hostname:
        raise InvalidURLError(tr("security.url.no_host"))

    try:
        port = parsed.port
    except ValueError as exc:
        raise InvalidURLError(tr("security.url.bad_port")) from exc

    effective_port = port if port is not None else (443 if scheme == "https" else 80)
    if effective_port < 1 or effective_port > 65535:
        raise InvalidURLError(tr("security.url.bad_port"))

    if resolve_dns:
        ascii_host = check_ssrf_host(
            hostname,
            effective_port,
            allow_private_ips=allow_private_ips,
            via_proxy=via_proxy,
        )
    else:
        ascii_host = _normalize_ascii_hostname(hostname)

    host_part = f"[{ascii_host}]" if ":" in ascii_host else ascii_host
    port_part = f":{port}" if port is not None else ""
    if parsed.username is not None:
        userinfo = parsed.username
        if parsed.password is not None:
            userinfo = f"{userinfo}:{parsed.password}"
        netloc = f"{userinfo}@{host_part}{port_part}"
    else:
        netloc = f"{host_part}{port_part}"

    return urllib.parse.urlunsplit((scheme, netloc, parsed.path, parsed.query, ""))


def validate_redirect(
    previous_url: str,
    next_url: str,
    *,
    allow_private_ips: bool = False,
    via_proxy: bool = False,
) -> str:
    """Validate a redirect target against SSRF and HTTPS-to-HTTP downgrade."""
    prev_scheme = urllib.parse.urlsplit(previous_url).scheme.lower()
    _split_url(next_url)  # urljoin would fail without an explanation
    resolved_target = urllib.parse.urljoin(previous_url, next_url)
    validated_next = validate_url(
        resolved_target,
        allow_private_ips=allow_private_ips,
        resolve_dns=True,
        via_proxy=via_proxy,
    )
    next_scheme = urllib.parse.urlsplit(validated_next).scheme.lower()
    if prev_scheme == "https" and next_scheme == "http":
        raise SecurityError(tr("security.downgrade"))
    return validated_next


def _origin_of(url: str) -> tuple[str, str, int | None]:
    """Return (scheme, host, effective_port) of a URL for same-origin comparison."""
    parsed = urllib.parse.urlsplit(url)
    scheme = parsed.scheme.lower()
    try:
        port = parsed.port
    except ValueError:
        port = None
    if port is None:
        port = 443 if scheme == "https" else 80 if scheme == "http" else None
    return scheme, (parsed.hostname or "").lower(), port


def is_content_encoded(header_value: str | None) -> bool:
    """True if a Content-Encoding header says the body is compressed."""
    return (header_value or "").strip().lower() not in {"", "identity"}


def strip_credentials_on_redirect(
    headers: Mapping[str, str],
    previous_url: str,
    next_url: str,
) -> dict[str, str]:
    """Return headers for a redirect hop, dropping credentials when the origin changes.

    Mirrors browser/curl behaviour: Authorization, Proxy-Authorization and Cookie set by
    the caller (e.g. the future built-in browser) must not leak to a different host.
    """
    result = dict(headers)
    if _origin_of(previous_url) != _origin_of(next_url):
        for key in list(result):
            if key.lower() in _CREDENTIAL_HEADERS:
                del result[key]
    return result


def cookie_domain_for_url(url: str) -> tuple[str, bool]:
    """Return (cookie_domain, secure_only) that scopes caller cookies to the URL's site.

    Hostnames get a leading dot (site and its subdomains, without "www."); IP literals and
    single-label hosts are bound exactly. Cookies for an https URL are marked Secure.
    """
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or "").lower()
    secure = parsed.scheme.lower() == "https"
    if not host:
        return "", secure
    try:
        ipaddress.ip_address(host)
        return host, secure
    except ValueError:
        pass
    if "." not in host:
        return host, secure
    domain = host[4:] if host.startswith("www.") else host
    return f".{domain}", secure


def host_matches_domain(hostname: str | None, domain: str) -> bool:
    """Return True if hostname equals domain or is a direct/nested subdomain of it."""
    if not hostname:
        return False
    norm_host = hostname.strip().rstrip(".").lower()
    norm_domain = domain.strip().rstrip(".").lower()
    return norm_host == norm_domain or norm_host.endswith(f".{norm_domain}")


def host_matches_any(hostname: str | None, domains: frozenset[str] | tuple[str, ...]) -> bool:
    """Return True if hostname matches any domain in the collection."""
    return any(host_matches_domain(hostname, domain) for domain in domains)


def sanitize_filename(
    raw_name: str,
    *,
    fallback: str = "downloaded_file.bin",
    max_length: int = MAX_FILENAME_LENGTH,
) -> str:
    """Sanitize an untrusted filename for safe creation on Windows NTFS/exFAT."""
    decoded = urllib.parse.unquote(raw_name or "")
    normalized = unicodedata.normalize("NFC", decoded)

    normalized = normalized.replace("\\", "/").rsplit("/", 1)[-1]
    normalized = _strip_invisible_unicode(normalized)
    normalized = _WINDOWS_FORBIDDEN_CHARS_RE.sub("_", normalized)
    normalized = _MULTI_SPACE_RE.sub(" ", normalized).strip(" .")

    if not normalized or normalized in {".", ".."}:
        return fallback

    path_obj = Path(normalized)
    stem = path_obj.stem.strip(" .")
    suffix = path_obj.suffix.strip()

    if not stem:
        return fallback

    # NTFS limits a name to 255 UTF-16 code units, so measure in UTF-16, not characters
    if _utf16_units(suffix) >= max_length:
        suffix = ""
    allowed_stem_units = max(1, max_length - _utf16_units(suffix))
    if _utf16_units(stem) > allowed_stem_units:
        stem = _truncate_utf16(stem, allowed_stem_units).rstrip(" .") or "file"

    # Windows treats the part before the FIRST dot as the device name ("CON.tar.gz")
    if _is_reserved_device_name(stem):
        stem = f"_{stem}"

    result = f"{stem}{suffix}".strip(" .")
    return result if result and result not in {".", ".."} else fallback


def _strip_invisible_unicode(text: str) -> str:
    """Remove control, format (bidi overrides, zero-width) and line/paragraph separators."""
    return "".join(
        ch for ch in text if unicodedata.category(ch) not in _INVISIBLE_UNICODE_CATEGORIES
    )


def _utf16_units(text: str) -> int:
    """Return the length of text in UTF-16 code units (the unit NTFS limits use)."""
    return len(text.encode("utf-16-le")) // 2


def _truncate_utf16(text: str, max_units: int) -> str:
    """Trim text from the end until it fits into max_units UTF-16 code units."""
    trimmed = text[:max_units]
    while trimmed and _utf16_units(trimmed) > max_units:
        trimmed = trimmed[:-1]
    return trimmed


def _is_reserved_device_name(name: str) -> bool:
    """Return True if Windows would map the name (up to the first dot) to a device."""
    base = name.split(".", 1)[0].rstrip(" ").upper()
    return base in _WINDOWS_RESERVED_NAMES


def sanitize_folder_name(raw_name: str, *, fallback: str = "unknown_source") -> str:
    """Sanitize a folder segment such as a hostname or extractor name for Windows."""
    cleaned = sanitize_filename(raw_name, fallback=fallback, max_length=64)
    cleaned = cleaned.strip(" .")
    if not cleaned or cleaned in {".", ".."}:
        return fallback
    if _is_reserved_device_name(cleaned) and not cleaned.startswith("_"):
        return f"_{cleaned}"
    return cleaned


def is_attachment(header_value: str | None) -> bool:
    """True if a Content-Disposition header asks browsers to save the reply as a file."""
    return (header_value or "").split(";", 1)[0].strip().lower() == "attachment"


def _repair_header_text(text: str) -> str:
    """Undo the reading of a header as Latin-1 if a server has sent UTF-8 or Windows-1251."""
    try:
        raw = text.encode("latin-1")
    except UnicodeEncodeError:
        return text
    if raw.isascii():
        return text
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    return raw.decode("cp1251", "replace") if _CYRILLIC_AS_LATIN_RE.search(text) else text


def _decode_extended_name(charset: str, encoded: str) -> str:
    raw = urllib.parse.unquote_to_bytes(encoded)
    try:
        return raw.decode(charset or "utf-8")
    except (LookupError, UnicodeDecodeError):
        return raw.decode("utf-8", "replace")


def _disposition_names(header: str) -> Iterator[str]:
    """Yield the names in a Content-Disposition header, the best one first."""
    if extended := _NAME_EXTENDED_RE.search(header):
        yield _decode_extended_name(extended[1], extended[2])
    if quoted := _NAME_QUOTED_RE.search(header):
        name = re.sub(r"\\(.)", r"\1", quoted[1])
    elif bare := _NAME_BARE_RE.search(header):
        name = bare[1]
    else:
        return
    if "=?" in name:
        try:
            name = str(make_header(decode_header(name)))
        except (HeaderParseError, LookupError, UnicodeDecodeError):
            return
    yield name


def extract_filename_from_disposition(header_value: str | None) -> str | None:
    """Safely extract and sanitize a filename from an HTTP Content-Disposition header."""
    if not header_value:
        return None
    header = _CONTROL_CHARS_RE.sub("", _repair_header_text(header_value))
    for name in _disposition_names(header):
        if cleaned := sanitize_filename(name, fallback=""):
            return cleaned
    return None


def complete_url(raw_url: str) -> str:
    """Add https:// to an address like example.com/file.zip; anything else stays as it is."""
    cleaned = raw_url.lstrip("\ufeff").strip()
    return f"https://{cleaned}" if _BARE_ADDRESS_RE.fullmatch(cleaned) else raw_url


def ensure_path_within_base(
    base_dir: Path,
    candidate_path: Path,
    *,
    allow_equal: bool = False,
) -> Path:
    """Verify via canonical resolution that candidate_path stays inside base_dir."""
    resolved_base = base_dir.resolve()
    resolved_candidate = candidate_path.resolve()

    if not resolved_candidate.is_relative_to(resolved_base):
        raise PathSecurityError(tr("security.path_outside", path=resolved_candidate))
    if not allow_equal and resolved_candidate == resolved_base:
        raise PathSecurityError(tr("security.path_outside", path=resolved_candidate))

    return resolved_candidate


def sanitize_url_for_log(url: str) -> str:
    """Redact credentials, query parameter values, and fragments from a URL."""
    if not url:
        return ""
    stripped = _CONTROL_CHARS_RE.sub("", url).strip()
    try:
        parsed = urllib.parse.urlsplit(stripped)
    except ValueError:
        return "<invalid-url>"

    if not parsed.scheme or not parsed.hostname:
        return "<redacted-url>"

    host = parsed.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    try:
        port = parsed.port
    except ValueError:
        port = None
    netloc = f"{host}:{port}" if port is not None else host
    query = "<redacted>" if parsed.query else ""
    path = "/".join(_redact_path_segment(seg) for seg in parsed.path.split("/"))
    return urllib.parse.urlunsplit((parsed.scheme.lower(), netloc, path, query, ""))


def _redact_path_segment(segment: str) -> str:
    """Redact path segments that look like signed tokens (long, opaque, no extension)."""
    if not segment or not _TOKEN_SEGMENT_RE.match(segment):
        return segment
    if _JWT_SEGMENT_RE.match(segment):
        return "<redacted>"
    if len(segment) >= 64 or (len(segment) >= 32 and "." not in segment):
        return "<redacted>"
    return segment


def sanitize_log_text(text: str) -> str:
    """Neutralize log injection characters and redact embedded URLs."""
    redacted = _INLINE_URL_RE.sub(lambda m: sanitize_url_for_log(m.group(0)), text)
    return redacted.replace("\r", " ").replace("\n", " ")


def redact_urls_multiline(text: str) -> str:
    """Redact embedded URLs but keep line structure (for tracebacks in log files)."""
    redacted = _INLINE_URL_RE.sub(lambda m: sanitize_url_for_log(m.group(0)), text)
    return redacted.replace("\r", " ")


def write_zone_identifier(
    file_path: Path,
    source_url: str,
    *,
    referrer_url: str | None = None,
) -> bool:
    """Write Windows NTFS Mark-of-the-Web (ZoneId=3) ADS for SmartScreen protection.

    Returns True when the stream was written, or False on non-Windows / non-NTFS volumes.
    """
    if sys.platform != "win32":
        return False

    resolved = file_path.resolve()
    if not resolved.is_file():
        return False

    safe_host_url = sanitize_url_for_log(source_url)
    lines = ["[ZoneTransfer]", "ZoneId=3"]
    if safe_host_url and not safe_host_url.startswith("<"):
        lines.append(f"HostUrl={safe_host_url}")
    if referrer_url:
        safe_ref = sanitize_url_for_log(referrer_url)
        if safe_ref and not safe_ref.startswith("<"):
            lines.append(f"ReferrerUrl={safe_ref}")

    payload = "\r\n".join(lines) + "\r\n"
    ads_path = f"{resolved}:Zone.Identifier"
    try:
        with open(ads_path, "w", encoding="utf-8", newline="") as ads_file:
            ads_file.write(payload)
        return True
    except OSError as exc:
        logger.warning(
            "Unable to write Zone.Identifier ADS for %s (likely non-NTFS volume): %s",
            resolved.name,
            exc,
        )
        return False


def compute_file_sha256(file_path: Path) -> str:
    """Compute lowercase hexadecimal SHA-256 digest of a file using streaming I/O."""
    with file_path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def verify_file_checksum(file_path: Path, expected_hex: str, algorithm: str = "sha256") -> bool:
    """Verify a file digest against an expected hex string in constant time.

    Supports sha256, sha384, sha512 for security verification and md5 strictly for
    non-security legacy HTTP Content-MD5 transport checks.
    """
    algo = algorithm.strip().lower().replace("-", "")
    normalized_expected = expected_hex.strip().lower()
    if not normalized_expected:
        return False

    if algo in {"sha256", "sha384", "sha512"}:
        with file_path.open("rb") as fh:
            actual_hex = hashlib.file_digest(fh, algo).hexdigest()
        return hmac.compare_digest(actual_hex.lower(), normalized_expected)

    if algo == "md5":
        # Non-security legacy transport checksum (RFC 1864 / Content-MD5)
        hasher = hashlib.md5(usedforsecurity=False)
        with file_path.open("rb") as fh:
            while chunk := fh.read(_HASH_CHUNK_BYTES):
                hasher.update(chunk)
        return hmac.compare_digest(hasher.hexdigest().lower(), normalized_expected)

    raise SecurityError(f"Unsupported checksum algorithm: {algorithm}")

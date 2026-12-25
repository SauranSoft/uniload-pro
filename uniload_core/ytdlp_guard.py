"""SSRF enforcement for every network connection yt-dlp makes.

yt-dlp performs its own HTTP requests (pages, redirects, manifests, fragments, websockets),
so checking only the URL handed to it is not enough. This module enforces the policy at
the point of connection:

* Python-socket handlers (urllib, requests/urllib3, websockets): the host is resolved once,
  every resolved address is checked, and the socket is opened to the checked IP literal.
  This covers every redirect hop and closes the DNS-rebinding window. TLS still verifies
  the original hostname, because the HTTP clients pass it separately as SNI.
* curl_cffi handler (browser impersonation): redirects are followed manually, each hop is
  validated and its DNS pinned via CURLOPT_RESOLVE, credentials are dropped on origin change.
* The proxy of Windows, usually a VPN program on this computer: connections to it are allowed,
  but it would also open addresses of the home network, so then the address of every request
  is checked as well.

Enforcement is active only while a guarded YoutubeDL is open with protection enabled, so the
rest of the process (and LAN mode) is unaffected. If yt-dlp internals change so the guard
cannot be installed, guarded sessions refuse to start (fail closed).
"""

from __future__ import annotations

import functools
import logging
import re
import socket
import threading
import urllib.error
import urllib.parse
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Final

import curl_cffi.requests
import requests
import yt_dlp
from curl_cffi.requests.errors import RequestsError
from yt_dlp.networking.exceptions import TransportError
from yt_dlp.postprocessor.movefilesafterdownload import MoveFilesAfterDownloadPP

from uniload_core.i18n import tr
from uniload_core.netpin import apply_resolve_pins
from uniload_core.security import (
    SecurityError,
    check_ssrf_host,
    is_forbidden_ip_text,
    prepare_request_target,
    strip_credentials_on_redirect,
    validate_redirect,
)
from uniload_core.system_proxy import (
    as_curl_proxies,
    direct_hosts,
    system_proxies,
    system_proxy,
)

logger = logging.getLogger(__name__)

_REDIRECT_STATUSES: Final[frozenset[int]] = frozenset({301, 302, 303, 307, 308})
_DEFAULT_CURL_MAX_REDIRECTS: Final[int] = 5
_HALF_CHARACTER_RE: Final[re.Pattern[str]] = re.compile(r"[\ud800-\udfff]")

_state_lock = threading.Lock()
_enforcing_sessions = 0
_allowed_endpoints: Counter[tuple[str, int]] = Counter()
_install_lock = threading.Lock()
_installed = False
_install_error: str | None = None
# Deno chosen by the component manager (the program's own copy wins over others)
_deno_path: str | None = None


def configure_js_runtime(deno_path: Path | None) -> None:
    """Tell every yt-dlp session opened from now on which Deno executable to use."""
    global _deno_path
    _deno_path = str(deno_path) if deno_path is not None else None


class SSRFConnectionBlocked(ConnectionRefusedError):
    """Raised instead of connecting yt-dlp to a local, private or reserved address."""


class GuardUnavailableError(SecurityError):
    """Raised when protection is required but yt-dlp internals could not be hooked."""


def _is_enforcing() -> bool:
    with _state_lock:
        return _enforcing_sessions > 0


def _is_allowed_endpoint(host: str, port: int) -> bool:
    with _state_lock:
        return _allowed_endpoints[(host.strip("[]").lower(), int(port))] > 0


def _proxy_endpoint(proxy: str) -> tuple[str, int] | None:
    """Return (host, port) of a proxy URL so connections to it are never blocked."""
    parsed = urllib.parse.urlsplit(proxy if "://" in proxy else f"http://{proxy}")
    if not parsed.hostname:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    default_port = 443 if parsed.scheme.lower() == "https" else 1080 if "socks" in (
        parsed.scheme.lower()
    ) else 80
    return parsed.hostname.lower(), port or default_port


def resolve_checked_addresses(host: str, port: int) -> list[str]:
    """Resolve host and return its addresses; raise if any of them is non-global."""
    clean_host = host.strip("[]")
    infos = socket.getaddrinfo(clean_host, port, 0, socket.SOCK_STREAM)
    addresses: list[str] = []
    for _family, _type, _proto, _canon, sockaddr in infos:
        ip_text = str(sockaddr[0]).split("%", 1)[0]
        if is_forbidden_ip_text(ip_text):
            raise SSRFConnectionBlocked(
                tr("core.guard.internal_blocked", ip=ip_text, host=clean_host)
            )
        if ip_text not in addresses:
            addresses.append(ip_text)
    if not addresses:
        raise OSError(tr("core.guard.resolve_failed", host=clean_host))
    return addresses


def _wrap_connect(original: Callable[..., socket.socket]) -> Callable[..., socket.socket]:
    """Wrap a create_connection(address, ...) function with the SSRF policy."""

    def guarded(address: tuple[str, int], *args: Any, **kwargs: Any) -> socket.socket:
        host, port = address
        if not _is_enforcing() or _is_allowed_endpoint(host, port):
            return original(address, *args, **kwargs)
        last_error: OSError | None = None
        for ip_text in resolve_checked_addresses(host, port):
            try:
                return original((ip_text, port), *args, **kwargs)
            except OSError as exc:
                last_error = exc
        raise last_error or OSError(tr("core.guard.connect_failed", host=host, port=port))

    guarded.__uniload_guard__ = True  # type: ignore[attr-defined]
    return guarded


def _patch_attr(module: Any, attr: str) -> None:
    current = getattr(module, attr)
    if getattr(current, "__uniload_guard__", False):
        return
    setattr(module, attr, _wrap_connect(current))


def _check_target(url: str) -> None:
    """Refuse an address of the internal network that the proxy would open for a site."""
    with _state_lock:
        if not _enforcing_sessions or not _allowed_endpoints:
            return
    parts = urllib.parse.urlsplit(url)
    default_port = 443 if parts.scheme.lower() in {"https", "wss"} else 80
    try:
        check_ssrf_host(parts.hostname or "", parts.port or default_port, via_proxy=True)
    except ValueError as exc:
        raise SSRFConnectionBlocked(tr("core.guard.request_blocked", error=exc)) from exc


def _check_before(
    owner: Any, name: str, url_of: Callable[[Any], str], error: Callable[[OSError], Exception]
) -> None:
    """Make a method that sends one request check its address first."""
    original = getattr(owner, name)
    if getattr(original, "__uniload_guard__", False):
        return

    @functools.wraps(original)
    def guarded(self: Any, request: Any, *args: Any, **kwargs: Any) -> Any:
        try:
            _check_target(url_of(request))
        except SSRFConnectionBlocked as exc:
            raise error(exc) from exc
        return original(self, request, *args, **kwargs)

    guarded.__uniload_guard__ = True  # type: ignore[attr-defined]
    setattr(owner, name, guarded)


def install_guard() -> None:
    """Hook yt-dlp's connection functions once per process (idempotent)."""
    global _installed, _install_error
    with _install_lock:
        if _installed or _install_error is not None:
            return
        try:
            import urllib3.util.connection as urllib3_connection
            from yt_dlp.networking import _helper, _requests, _urllib, _websockets

            _patch_attr(urllib3_connection, "create_connection")
            _patch_attr(_urllib, "create_connection")
            for optional in ("_requests", "_websockets"):
                try:
                    module = __import__(f"yt_dlp.networking.{optional}", fromlist=["x"])
                except ImportError:
                    continue
                if hasattr(module, "create_connection"):
                    _patch_attr(module, "create_connection")
            if not hasattr(_helper, "create_connection"):
                raise AttributeError("yt_dlp.networking._helper.create_connection missing")
            _check_before(
                _requests.RequestsHTTPAdapter,
                "send",
                lambda request: str(request.url),
                requests.exceptions.ConnectionError,
            )
            for method in ("http_open", "https_open"):
                _check_before(
                    _urllib.HTTPHandler,
                    method,
                    lambda request: str(request.get_full_url()),
                    urllib.error.URLError,
                )
            _check_before(
                _websockets.WebsocketsRH,
                "_send",
                lambda request: str(request.url),
                lambda exc: TransportError(cause=exc),
            )
            _installed = True
        except (ImportError, AttributeError) as exc:
            _install_error = str(exc)
            logger.error("yt-dlp network guard could not be installed: %s", exc)


def guard_is_available() -> bool:
    """Return True when connection-level SSRF enforcement is active for yt-dlp."""
    install_guard()
    return _installed


@contextmanager
def _enforcement(enabled: bool, proxy: str | None) -> Iterator[None]:
    global _enforcing_sessions
    proxies = {proxy} if proxy else set(system_proxies().values())
    endpoints = set(filter(None, map(_proxy_endpoint, proxies)))
    with _state_lock:
        for endpoint in endpoints:
            _allowed_endpoints[endpoint] += 1
        if enabled:
            _enforcing_sessions += 1
    try:
        yield
    finally:
        with _state_lock:
            if enabled:
                _enforcing_sessions -= 1
            for endpoint in endpoints:
                _allowed_endpoints[endpoint] -= 1
                if _allowed_endpoints[endpoint] <= 0:
                    del _allowed_endpoints[endpoint]


class _GuardedCurlSession(curl_cffi.requests.Session):
    """curl_cffi Session that validates and pins every redirect hop itself."""

    def __init__(self, *args: Any, uniload_enforce: bool = True, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._uniload_enforce = uniload_enforce

    def request(self, method: Any, url: str, *args: Any, **kwargs: Any) -> Any:
        if not self._uniload_enforce:
            return super().request(method, url, *args, **kwargs)

        max_redirects = kwargs.pop("max_redirects", None) or _DEFAULT_CURL_MAX_REDIRECTS
        kwargs["allow_redirects"] = False
        current_url = url
        response: Any = None
        for _ in range(max_redirects + 1):
            try:
                proxy = system_proxy(current_url)
                validated, pins = prepare_request_target(
                    current_url, allow_private_ips=False, via_proxy=proxy is not None
                )
            except SecurityError as exc:
                raise RequestsError(tr("core.guard.request_blocked", error=exc)) from exc
            apply_resolve_pins(self, pins)
            kwargs["proxies"] = as_curl_proxies(proxy)
            response = super().request(method, validated, *args, **kwargs)
            status = int(response.status_code)
            location = response.headers.get("location")
            if status not in _REDIRECT_STATUSES or not location:
                return response
            try:
                next_url = validate_redirect(
                    validated, location, allow_private_ips=False, via_proxy=proxy is not None
                )
            except SecurityError as exc:
                response.close()
                raise RequestsError(tr("core.guard.redirect_blocked", error=exc)) from exc
            response.close()
            if status == 303 or (status in {301, 302} and str(method).upper() == "POST"):
                method = "GET"
                kwargs["data"] = None
            headers = kwargs.get("headers")
            if headers:
                kwargs["headers"] = strip_credentials_on_redirect(
                    dict(headers), validated, next_url
                )
            current_url = next_url
        return response


def _make_guarded_curl_handler() -> type | None:
    try:
        from yt_dlp.networking._curlcffi import CurlCFFIRH
    except ImportError:
        return None

    class GuardedCurlCFFIRH(CurlCFFIRH):
        """yt-dlp curl_cffi handler whose sessions enforce the SSRF policy per hop."""

        uniload_enforce = True

        def _create_instance(self, cookiejar: Any = None) -> Any:
            return _GuardedCurlSession(cookies=cookiejar, uniload_enforce=self.uniload_enforce)

    # yt-dlp derives RH_KEY from the class name: keep "CurlCFFI" so it replaces the original
    GuardedCurlCFFIRH.__name__ = CurlCFFIRH.__name__
    GuardedCurlCFFIRH.__qualname__ = CurlCFFIRH.__qualname__
    return GuardedCurlCFFIRH


_GUARDED_CURL_HANDLER = _make_guarded_curl_handler()


class PlaylistStoppedError(yt_dlp.utils.DownloadError):
    """Raised by an entry error handler when the rest of the playlist cannot succeed."""


def entry_label(entry: Any) -> str:
    """Name a playlist entry: its title, or a short address that a person can open.

    The address goes without "https://", and only the part of the query that identifies the
    video is kept: "youtube.com/watch?v=<id>". Other parameters may be access tokens.
    """
    title = " ".join(str(entry.get("title") or "").split())
    if title:
        return title
    entry_id = str(entry.get("id") or "")
    try:
        parts = urllib.parse.urlsplit(str(entry.get("url") or entry.get("webpage_url") or ""))
        host = (parts.hostname or "").removeprefix("www.")
    except ValueError:
        host = ""
    if not host:
        return entry_id
    named = [f"{k}={v}" for k, v in urllib.parse.parse_qsl(parts.query) if v == entry_id]
    return "".join(f"{host}{parts.path}{'?' if named else ''}{'&'.join(named)}".split())


# (position in the playlist, title or address, error)
EntryErrorHandler = Callable[[int | None, str, Exception], None]
# (finished file in the temporary folder, wanted place) -> where it is now
FileMover = Callable[[Path, Path], Path]


class GuardedYoutubeDL(yt_dlp.YoutubeDL):
    """YoutubeDL with the policy-enforcing curl_cffi handler and per-entry error handling."""

    def __init__(
        self,
        params: dict[str, Any],
        *,
        enforce_ssrf: bool,
        on_entry_error: EntryErrorHandler | None = None,
        move_file: FileMover | None = None,
    ) -> None:
        self._uniload_enforce = enforce_ssrf
        self._uniload_move_file = move_file
        self._uniload_on_entry_error = on_entry_error
        super().__init__(params)

    @functools.cached_property
    def proxies(self) -> dict[str, str]:
        """Use the proxy of the system in the same form as the other engine."""
        if self.params.get("proxy") is not None:
            return dict(super().proxies)
        found = system_proxies()
        if found:
            # With this key yt-dlp also asks Windows for which sites the proxy is not used
            found["no"] = direct_hosts()
        return found

    def process_ie_result(
        self, ie_result: Any, download: bool = True, extra_info: Any = None
    ) -> Any:
        """Report a failed playlist entry and go on with the next one.

        The yt-dlp option "ignoreerrors" is not used: it would also hide the error of a
        single video and does not tell which entry failed.
        """
        handler = self._uniload_on_entry_error
        if handler is None or not extra_info or "playlist_index" not in extra_info:
            return super().process_ie_result(ie_result, download, extra_info)
        try:
            return super().process_ie_result(ie_result, download, extra_info)
        except PlaylistStoppedError:
            raise
        except (yt_dlp.utils.DownloadError, yt_dlp.utils.UnavailableVideoError) as exc:
            handler(extra_info.get("playlist_index"), entry_label(ie_result), exc)
            return None

    def run_pp(self, pp: Any, infodict: Any) -> Any:
        """Let the program itself move a finished file out of the temporary folder.

        yt-dlp gives up if another program has the file open, and leaves half of a copy behind
        if it is stopped on the way to another disk.
        """
        if self._uniload_move_file is not None and isinstance(pp, MoveFilesAfterDownloadPP):
            source = Path(infodict["filepath"])
            folder = Path(infodict.get("__finaldir") or source.parent)
            if folder != source.parent:
                moved = self._uniload_move_file(source, folder / source.name)
                infodict["filepath"] = str(moved)
                infodict["__finaldir"] = str(moved.parent)
        return super().run_pp(pp, infodict)

    def process_video_result(self, info_dict: Any, download: bool = True) -> Any:
        """Repair a title that the site has cut in the middle of an emoji.

        Half of a character can be neither in the name of a file nor in a command of FFmpeg.
        """
        title = info_dict.get("title")
        if isinstance(title, str) and _HALF_CHARACTER_RE.search(title):
            info_dict["title"] = _HALF_CHARACTER_RE.sub("", title).strip()
        return super().process_video_result(info_dict, download)

    def build_request_director(self, handlers: Any, preferences: Any = None) -> Any:
        guarded = _GUARDED_CURL_HANDLER
        if guarded is not None:
            base = guarded.__mro__[1]
            handlers = [guarded if handler is base else handler for handler in handlers]
        director = super().build_request_director(handlers, preferences)
        if guarded is not None:
            for handler in director.handlers.values():
                if isinstance(handler, guarded):
                    setattr(handler, "uniload_enforce", self._uniload_enforce)  # noqa: B010
        return director


@contextmanager
def open_youtube_dl(
    params: dict[str, Any],
    *,
    enforce_ssrf: bool,
    proxy: str | None = None,
    on_entry_error: EntryErrorHandler | None = None,
    move_file: FileMover | None = None,
) -> Iterator[GuardedYoutubeDL]:
    """Open a YoutubeDL whose every connection obeys the SSRF policy while it is open."""
    if enforce_ssrf and not guard_is_available():
        raise GuardUnavailableError(
            tr("core.guard.unavailable")
        )
    if _deno_path is not None and "js_runtimes" not in params:
        params = {**params, "js_runtimes": {"deno": {"path": _deno_path}}}
    with _enforcement(enforce_ssrf, proxy), GuardedYoutubeDL(
        params, enforce_ssrf=enforce_ssrf, on_entry_error=on_entry_error, move_file=move_file
    ) as ydl:
        yield ydl

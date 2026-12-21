"""curl_cffi session helpers: DNS pinning (anti DNS-rebinding) and site-scoped cookies."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from curl_cffi import CurlOpt

from uniload_core.security import cookie_domain_for_url


def _pin_key(entry: str) -> str:
    """Return the "host:port" part of a CURLOPT_RESOLVE entry ("host:port:addr[,addr]")."""
    host, port, _addrs = entry.split(":", 2)
    return f"{host.lower()}:{port}"


def apply_resolve_pins(session: Any, pins: list[str]) -> None:
    """Merge CURLOPT_RESOLVE pins into a curl_cffi session before its next request.

    curl_cffi applies ``session.curl_options`` to every request, so entries are merged
    per host:port: a fresh check for the same host replaces its previous addresses,
    other hosts' pins (e.g. from earlier redirects) are kept.
    """
    if not pins:
        return
    options: dict[Any, Any] = session.curl_options
    merged: dict[str, str] = {}
    for entry in options.get(CurlOpt.RESOLVE) or []:
        text = entry.decode() if isinstance(entry, bytes) else str(entry)
        merged[_pin_key(text)] = text
    for entry in pins:
        merged[_pin_key(entry)] = entry
    options[CurlOpt.RESOLVE] = list(merged.values())


def apply_scoped_cookies(session: Any, url: str, cookies: Mapping[str, str]) -> int:
    """Install caller cookies into a curl_cffi session, bound to the URL's site only.

    A plain ``Session(cookies=dict)`` stores cookies without a domain, so libcurl sends
    them to every host, including redirect targets on other sites. Here each cookie is
    scoped to the site (and subdomains) and marked Secure for https URLs.
    """
    if not cookies:
        return 0
    domain, secure = cookie_domain_for_url(url)
    if not domain:
        return 0
    installed = 0
    for name, value in cookies.items():
        if not name:
            continue
        session.cookies.set(str(name), str(value), domain=domain, path="/", secure=secure)
        installed += 1
    return installed

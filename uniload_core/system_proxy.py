"""The proxy of Windows, which many VPN programs set to an address like 127.0.0.1:7890.

Python reads it from the environment or, on Windows, from the registry. libcurl knows only the
environment, so every request gets the proxy from here. Automatic configuration (PAC files) is
not supported.
"""

from __future__ import annotations

import urllib.parse
import urllib.request
from typing import Any, Final

# Names are resolved by the proxy: behind a VPN the answers of the local network are often wrong
_SCHEMES: Final[dict[str, str]] = {
    "http": "http",
    "https": "https",
    "socks": "socks4a",
    "socks4": "socks4a",
    "socks4a": "socks4a",
    "socks5": "socks5h",
    "socks5h": "socks5h",
}


def _normalized(address: str) -> str | None:
    """Return the address of a proxy with its scheme, or None if it makes no sense."""
    scheme, separator, rest = address.strip().partition("://")
    if not separator:
        scheme, rest = "http", scheme
    known = _SCHEMES.get(scheme.lower())
    if known is None:
        return None
    result = f"{known}://{rest.rstrip('/')}"
    try:
        parts = urllib.parse.urlsplit(result)
        return result if parts.hostname and parts.port != 0 else None
    except ValueError:
        return None


def system_proxy(url: str) -> str | None:
    """Return the proxy that Windows wants for this address, or None for a direct connection."""
    try:
        parts = urllib.parse.urlsplit(url)
        if not parts.hostname:
            return None
        proxies = urllib.request.getproxies()
        scheme = parts.scheme.lower()
        # If only the proxy for http is set, browsers and yt-dlp use it for https too
        address = proxies.get(scheme) or proxies.get("http") or proxies.get("all")
        if not address or urllib.request.proxy_bypass(parts.hostname):
            return None
    except (OSError, ValueError):
        return None
    return _normalized(address)


def system_proxies() -> dict[str, str]:
    """Return the proxies that the system may want for some site, by scheme."""
    found = {scheme: system_proxy(f"{scheme}://uniload.invalid/") for scheme in ("http", "https")}
    return {scheme: address for scheme, address in found.items() if address}


def direct_hosts() -> str:
    """Return the sites that the environment excludes from the proxy, as NO_PROXY lists them."""
    return urllib.request.getproxies().get("no", "")


def proxy_for(url: str, own: str | None = None) -> str | None:
    """Return the proxy for a request: the one chosen for this download or that of Windows."""
    return own or system_proxy(url)


def as_curl_proxies(proxy: str | None) -> Any:
    """Return a proxy in the form that curl_cffi takes."""
    return {"all": proxy} if proxy else None

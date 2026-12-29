"""What the browser is known by to a site, for the downloads that it hands over."""

from __future__ import annotations

import http.cookiejar
import urllib.parse
from collections.abc import Iterable
from typing import Final

from uniload_core.models import RequestContext, SiteCookie

# The engine imitates another browser than the one that the user has signed in with
_OTHER_BROWSER_HEADERS: Final[tuple[str, ...]] = (
    "sec-ch-ua",
    "sec-ch-ua-mobile",
    "sec-ch-ua-platform",
)


def cookies_for(cookies: Iterable[SiteCookie], *addresses: str | None) -> tuple[SiteCookie, ...]:
    """Choose the cookies of the sites of these addresses: those of the host, of the sites
    above it and of its subdomains.
    """
    hosts = {
        (urllib.parse.urlsplit(address).hostname or "").removeprefix("www.")
        for address in addresses
        if address
    } - {""}

    def is_related(domain: str) -> bool:
        return any(
            domain == host or host.endswith(f".{domain}") or domain.endswith(f".{host}")
            for host in hosts
        )

    return tuple(c for c in cookies if c.name and is_related(c.domain.lstrip(".").lower()))


def fill_cookie_jar(jar: http.cookiejar.CookieJar, cookies: Iterable[SiteCookie]) -> None:
    """Put cookies into a jar, each with its own domain, so that no other site gets it."""
    for cookie in cookies:
        is_for_subdomains = cookie.domain.startswith(".")
        jar.set_cookie(
            http.cookiejar.Cookie(
                version=0,
                name=cookie.name,
                value=cookie.value,
                port=None,
                port_specified=False,
                domain=cookie.domain,
                domain_specified=is_for_subdomains,
                domain_initial_dot=is_for_subdomains,
                path=cookie.path,
                path_specified=True,
                secure=cookie.secure,
                expires=cookie.expires,
                discard=cookie.expires is None,
                comment=None,
                comment_url=None,
                rest={},
            )
        )


def identity_headers(context: RequestContext) -> dict[str, str | None]:
    """Headers that name the browser of the user; None removes one that the engine sends."""
    if not context.user_agent:
        return {}
    return {"User-Agent": context.user_agent, **dict.fromkeys(_OTHER_BROWSER_HEADERS)}

"""Turns what a person types into the address field of the browser into an address."""

from __future__ import annotations

import urllib.parse
from typing import Final

from uniload_core.security import complete_url

# The search page of each engine; the question goes in place of {}
SEARCH_ENGINES: Final[dict[str, str]] = {
    "duckduckgo": "https://duckduckgo.com/?q={}",
    "google": "https://www.google.com/search?q={}",
    "bing": "https://www.bing.com/search?q={}",
    "yandex": "https://yandex.com/search/?text={}",
}
DEFAULT_SEARCH_ENGINE: Final[str] = "duckduckgo"
DEFAULT_HOME_PAGE: Final[str] = "https://duckduckgo.com/"


def normalize_search_engine(name: str | None) -> str:
    """Return a known search engine; anything else means the default one."""
    return name if name in SEARCH_ENGINES else DEFAULT_SEARCH_ENGINE


def normalize_home_page(text: str | None) -> str | None:
    """Return the address of a typed home page, "" for an empty one, None for a wrong one."""
    cleaned = (text or "").strip()
    if not cleaned:
        return ""
    address = cleaned if is_web_address(cleaned) else complete_url(cleaned)
    return address if " " not in address and is_web_address(address) else None


def start_page(engine: str) -> str:
    """Return the first page of a search engine, the home page of who has not chosen one."""
    parsed = urllib.parse.urlsplit(SEARCH_ENGINES[normalize_search_engine(engine)])
    return f"{parsed.scheme}://{parsed.netloc}/"


def is_web_address(text: str) -> bool:
    """Tell if a text is a full http(s) address."""
    try:
        parsed = urllib.parse.urlsplit(text)
        return parsed.scheme.lower() in {"http", "https"} and bool(parsed.hostname)
    except ValueError:
        return False


def is_site_address(address: str) -> bool:
    """Tell if an address names only a site, so that nothing in it can be a file or a video."""
    parsed = urllib.parse.urlsplit(address)
    return parsed.path in {"", "/"} and not parsed.query


def address_to_open(text: str, engine: str = DEFAULT_SEARCH_ENGINE) -> str | None:
    """Return the address for a typed text: its own, or that of a search for it.

    Only http and https are opened: a file:, javascript: or data: address that somebody was
    talked into pasting becomes a harmless search.
    """
    cleaned = text.lstrip("\ufeff").strip()
    if not cleaned:
        return None
    if is_web_address(cleaned):
        return cleaned
    address = complete_url(cleaned)
    if address != cleaned and " " not in cleaned and is_web_address(address):
        return address
    template = SEARCH_ENGINES.get(engine, SEARCH_ENGINES[DEFAULT_SEARCH_ENGINE])
    return template.format(urllib.parse.quote_plus(cleaned))

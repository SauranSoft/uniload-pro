"""curl_cffi session helper: DNS pinning (anti DNS-rebinding)."""

from __future__ import annotations

from typing import Any

from curl_cffi import CurlOpt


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

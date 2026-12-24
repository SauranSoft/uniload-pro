"""Shared test setup: the asyncio loop curl_cffi needs on Windows, and real fonts for Qt."""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Callable
from pathlib import Path

if sys.platform == "win32":
    # Qt's offscreen platform does not look for the Windows fonts. Without them every letter
    # is a square one em wide, so measured widths say nothing about the real windows.
    os.environ.setdefault(
        "QT_QPA_FONTDIR", str(Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "Fonts")
    )


def pytest_asyncio_loop_factories(
    config: object,
    item: object,
) -> dict[str, Callable[[], asyncio.AbstractEventLoop]]:
    """Use SelectorEventLoop on Windows without deprecated event loop policies."""
    del config, item
    if sys.platform == "win32":
        return {"selector": asyncio.SelectorEventLoop}
    return {"default": asyncio.new_event_loop}

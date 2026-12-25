"""Shared test setup: event loop and fonts for Windows, and no files in the user's folders."""

from __future__ import annotations

import asyncio
import os
import sys
import urllib.request
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from uniload_core import storage
from uniload_core.engines import connection
from uniload_core.models import MediaCategory

# The windows of the tests must not flash on the screen, where somebody may be working
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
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


@pytest.fixture(autouse=True)
def no_system_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests must not depend on the proxy of this computer; those that need one set it."""
    for name in list(os.environ):
        if name.lower().endswith("_proxy"):
            monkeypatch.delenv(name)
    monkeypatch.setattr(urllib.request, "getproxies", urllib.request.getproxies_environment)
    monkeypatch.setattr(urllib.request, "proxy_bypass", urllib.request.proxy_bypass_environment)


@pytest.fixture(autouse=True)
def internet(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Tests never look for the real internet; one that needs an outage sets is_online."""
    state = SimpleNamespace(is_online=True)
    monkeypatch.setattr(connection, "is_online", lambda: state.is_online)
    monkeypatch.setattr(connection, "_FIRST_PAUSE_SEC", 0.05)
    return state


@pytest.fixture(autouse=True)
def explorer_folders(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Downloads made by tests must not end up in the real Videos, Music and Downloads."""
    root = tmp_path_factory.mktemp("explorer")

    def folder(category: MediaCategory) -> Path:
        return root / category.value

    monkeypatch.setattr(storage, "get_explorer_folder", folder)
    return root


@pytest.hookimpl(trylast=True)
def pytest_runtest_logfinish() -> None:
    """Delete the windows that a test has left in memory: each makes the next tests slower."""
    widgets = sys.modules.get("PySide6.QtWidgets")
    app = widgets.QApplication.instance() if widgets else None
    if app is None:
        return
    core = sys.modules["PySide6.QtCore"]
    for window in app.topLevelWidgets():
        if window.parent() is None:
            window.deleteLater()
    core.QCoreApplication.sendPostedEvents(None, core.QEvent.Type.DeferredDelete.value)

"""Remembers where a window was when the program ended."""

from __future__ import annotations

import logging
import sqlite3

from PySide6.QtCore import QByteArray
from PySide6.QtWidgets import QWidget

from uniload_core.database import TaskDatabase

logger = logging.getLogger(__name__)


def restore_place(window: QWidget, db: TaskDatabase, key: str) -> None:
    """Put a window where it was when it was closed last."""
    try:
        saved = db.get_setting(key)
    except sqlite3.Error as exc:
        logger.warning("The place of the window is unknown: %s", exc)
        return
    if saved:
        # Qt itself brings back a window whose screen is no longer there
        window.restoreGeometry(QByteArray.fromBase64(saved.encode("ascii", "replace")))


def save_place(window: QWidget, db: TaskDatabase, key: str) -> None:
    place = bytes(window.saveGeometry().toBase64().data()).decode("ascii")
    try:
        db.set_setting(key, place)
    except sqlite3.Error as exc:
        logger.warning("The place of the window was not saved: %s", exc)

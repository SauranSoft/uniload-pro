"""Asks for the free space of a folder without making the window wait for a network disk."""

from __future__ import annotations

import logging
import shutil
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Signal

logger = logging.getLogger(__name__)


class FreeSpace(QObject):
    """One question at a time; a folder that is asked for meanwhile comes next."""

    found = Signal(object)  # Free bytes, or None if nobody knows

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._lock = threading.Lock()
        self._next: tuple[Path, Path] | None = None
        self._is_running = False

    def ask(self, folder: Path, fallback: Path) -> None:
        """Look at the disk of a folder, or of the other one if it does not exist yet."""
        with self._lock:
            self._next = (folder, fallback)
            if self._is_running:
                return
            self._is_running = True
        threading.Thread(target=self._work, name="uniload-free-space", daemon=True).start()

    def _work(self) -> None:
        while True:
            with self._lock:
                question, self._next = self._next, None
                if question is None:
                    self._is_running = False
                    return
            folder, fallback = question
            free: int | None = None
            try:
                free = shutil.disk_usage(folder if folder.exists() else fallback).free
            except OSError as exc:
                logger.info("The free space is unknown: %s", exc)
            try:
                self.found.emit(free)
            except RuntimeError:  # The window was closed meanwhile
                return

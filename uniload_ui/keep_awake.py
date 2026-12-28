"""Keeps Windows from going to sleep while a download is running."""

from __future__ import annotations

import ctypes
import logging
import sys
from typing import Final

logger = logging.getLogger(__name__)

_ES_CONTINUOUS: Final[int] = 0x80000000
_ES_SYSTEM_REQUIRED: Final[int] = 0x00000001


class KeepAwake:
    """The request belongs to the thread that made it, so only the window uses this."""

    def __init__(self) -> None:
        self._is_held = False

    def hold(self, wanted: bool) -> None:
        """Keep the computer awake, or let it sleep again; the display may always go off."""
        if wanted == self._is_held:
            return
        self._is_held = wanted
        _set_execution_state(_ES_CONTINUOUS | (_ES_SYSTEM_REQUIRED if wanted else 0))


def _set_execution_state(flags: int) -> None:
    if sys.platform != "win32":
        return
    if not ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint32(flags)):
        logger.warning("Windows does not accept the request to stay awake.")

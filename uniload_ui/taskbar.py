"""Shows the progress of a download on the taskbar button of the window (Windows only)."""

from __future__ import annotations

import ctypes
import logging
import sys
from enum import IntEnum
from typing import Any, Final

from PySide6.QtWidgets import QApplication, QWidget

logger = logging.getLogger(__name__)

_CLSID_TASKBAR_LIST: Final[str] = "{56FDF344-FD6D-11d0-958A-006097C9A090}"
_IID_TASKBAR_LIST_3: Final[str] = "{EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF}"
_CLSCTX_INPROC_SERVER: Final[int] = 1
# Places of the methods in ITaskbarList3 (shobjidl_core.h), counted from IUnknown
_RELEASE, _HR_INIT, _SET_PROGRESS_VALUE, _SET_PROGRESS_STATE = 2, 3, 9, 10


class BarState(IntEnum):
    """Values of TBPFLAG."""

    NONE = 0
    BUSY = 1  # Something is going on, nobody knows how much is left
    NORMAL = 2
    PAUSED = 8


class TaskbarProgress:
    """The bar on the taskbar button; does nothing where Windows does not offer it."""

    def __init__(self, window: QWidget) -> None:
        self._window = window
        self._shown: tuple[BarState, int] = (BarState.NONE, 0)
        self._list: Any = None

    def show(self, state: BarState, percent: int = 0) -> None:
        """Bring the button in line with the download."""
        wanted = (state, percent)
        if wanted == self._shown:
            return
        self._shown = wanted
        if sys.platform != "win32" or QApplication.platformName() != "windows":
            return
        try:
            if self._list is None:
                self._list = _create_taskbar_list()
            handle = ctypes.c_void_p(int(self._window.winId()))
            _call(self._list, _SET_PROGRESS_STATE, handle, ctypes.c_int(state))
            if state in {BarState.NORMAL, BarState.PAUSED}:
                done, total = ctypes.c_ulonglong(percent), ctypes.c_ulonglong(100)
                _call(self._list, _SET_PROGRESS_VALUE, handle, done, total)
        except OSError as exc:
            logger.warning("The taskbar does not show the progress: %s", exc)

    def finish(self) -> None:
        """Remove the bar; the button flashes if the user is in another program."""
        self.show(BarState.NONE)
        QApplication.alert(self._window)

    def release(self) -> None:
        """Give the object of Windows back."""
        if self._list is not None:
            _method(self._list, _RELEASE, ctypes.c_ulong)(self._list)
            self._list = None


def _create_taskbar_list() -> Any:
    ole32 = ctypes.OleDLL("ole32")
    class_id, interface_id = (ctypes.create_string_buffer(16) for _ in range(2))
    ole32.CLSIDFromString(ctypes.c_wchar_p(_CLSID_TASKBAR_LIST), class_id)
    ole32.CLSIDFromString(ctypes.c_wchar_p(_IID_TASKBAR_LIST_3), interface_id)
    found = ctypes.c_void_p()
    ole32.CoCreateInstance(
        class_id, None, _CLSCTX_INPROC_SERVER, interface_id, ctypes.byref(found)
    )
    _call(found, _HR_INIT)
    return found


def _method(target: Any, place: int, result: Any, *kinds: Any) -> Any:
    table = ctypes.cast(target, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(result, ctypes.c_void_p, *kinds)(table[place])


def _call(target: Any, place: int, *args: Any) -> None:
    """Call a COM method; OSError if it fails."""
    _method(target, place, ctypes.HRESULT, *(type(arg) for arg in args))(target, *args)

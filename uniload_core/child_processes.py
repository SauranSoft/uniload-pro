"""FFmpeg and Deno, which yt-dlp starts, must not outlive the download or the program.

Cancel ends the processes of one download. For everything else, even a crash of the program,
there is a job object of Windows: the system ends all its processes once the program is gone.
"""

from __future__ import annotations

import ctypes
import logging
import subprocess
import sys
import threading
from typing import Any, Final

logger = logging.getLogger(__name__)

_KILL_ON_JOB_CLOSE: Final[int] = 0x2000
_EXTENDED_LIMIT_INFORMATION: Final[int] = 9


class _BasicLimits(ctypes.Structure):
    _fields_ = [  # noqa: RUF012
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", ctypes.c_uint32),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", ctypes.c_uint32),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", ctypes.c_uint32),
        ("SchedulingClass", ctypes.c_uint32),
    ]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [  # noqa: RUF012
        ("BasicLimitInformation", _BasicLimits),
        ("IoInfo", ctypes.c_uint64 * 6),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class _Job:
    """The job object; it is made for the first process and never closed by the program."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._handle: int | None = None

    def add(self, process: subprocess.Popen[Any]) -> None:
        """Tie a process to the life of the program."""
        if sys.platform != "win32":
            return
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = ctypes.c_void_p
        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
        kernel32.SetInformationJobObject.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_uint32,
        ]
        kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        with self._lock:
            if self._handle is None:
                handle = kernel32.CreateJobObjectW(None, None)
                limits = _ExtendedLimits()
                limits.BasicLimitInformation.LimitFlags = _KILL_ON_JOB_CLOSE
                if not handle or not kernel32.SetInformationJobObject(
                    handle, _EXTENDED_LIMIT_INFORMATION, ctypes.byref(limits), ctypes.sizeof(limits)
                ):
                    logger.warning("No job object: error %d", ctypes.get_last_error())
                    return
                self._handle = handle
        # A process that has already ended cannot be added, and does not have to be
        process_handle = int(process._handle)  # type: ignore[attr-defined]
        if not kernel32.AssignProcessToJobObject(self._handle, process_handle):
            logger.info("Process not added to the job: error %d", ctypes.get_last_error())


_JOB: Final = _Job()


class ProcessGroup:
    """The processes that one download has started."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._processes: list[subprocess.Popen[Any]] = []
        self._is_stopped = False

    def add(self, process: subprocess.Popen[Any]) -> None:
        """Remember a new process; after stop() it is ended at once."""
        _JOB.add(process)
        with self._lock:
            self._processes = [known for known in self._processes if known.returncode is None]
            self._processes.append(process)
            is_stopped = self._is_stopped
        if is_stopped:
            self.stop()

    def stop(self) -> None:
        """End all processes, now and from now on."""
        with self._lock:
            self._is_stopped = True
            processes, self._processes = self._processes, []
        for process in processes:
            try:
                subprocess.Popen.kill(process)
            except OSError as exc:
                logger.info("Process %d has already ended: %s", process.pid, exc)

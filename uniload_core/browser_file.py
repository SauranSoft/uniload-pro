"""A file that only the browser can get: a link for one use, a sent form, data of a page.

The browser writes it into the temporary folder of a download, and the download takes it from
there. The window's thread tells here how far the browser is; the thread of the download
reads that and says what it wants.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path
from typing import Final, Self

from uniload_core.storage import InsufficientDiskSpaceError, ensure_disk_space, is_disk_full

logger = logging.getLogger(__name__)

_FILE_NAME: Final[str] = "browser.tmp"
_KEPT_NAME: Final[str] = "browser.bin"  # Complete; the program has ended before its turn


class BrowserFileState(Enum):
    RUNS = auto()
    WAITS = auto()  # The connection is lost; the browser tries again
    DONE = auto()
    FAILED = auto()


class Wish(Enum):
    GO_ON = auto()
    PAUSE = auto()
    CANCEL = auto()


def _nothing(*_args: object) -> None:
    pass


@dataclass(slots=True)
class BrowserFile:
    """What the browser and the download know about such a file.

    The functions are those of the browser and belong to the window's thread.
    """

    name: str
    address: str  # Where it comes from, for the site and the mark of Windows
    size: int | None = None
    content_type: str | None = None
    begin: Callable[[Path], None] = _nothing
    refuse: Callable[[], None] = _nothing  # Instead of begin
    stop: Callable[[], None] = _nothing
    # Written by the browser
    path: Path | None = None
    received: int = 0
    state: BrowserFileState = BrowserFileState.RUNS
    is_disk_full: bool = False
    # Written by the download
    wish: Wish = Wish.GO_ON

    @property
    def is_active(self) -> bool:
        """True until the browser has finished or given up."""
        return self.state in {BrowserFileState.RUNS, BrowserFileState.WAITS}

    def start(self, folder: Path) -> None:
        """Let the browser write into this folder; without room there the download fails."""
        try:
            folder.mkdir(parents=True, exist_ok=True)
            ensure_disk_space(folder, self.size)
        except (InsufficientDiskSpaceError, OSError) as exc:
            logger.error("The browser has no place for the file: %s", exc)
            self.is_disk_full = isinstance(exc, InsufficientDiskSpaceError) or is_disk_full(exc)
            self.state = BrowserFileState.FAILED
            self.refuse()
            return
        self.path = folder / _FILE_NAME
        self.begin(self.path)

    def discard(self) -> None:
        """The download is not wanted any more."""
        self.wish = Wish.CANCEL
        self.stop()
        if self.path is not None:
            with suppress(OSError):  # The browser deletes a file that it has not finished
                self.path.unlink(missing_ok=True)

    def keep(self) -> None:
        """Leave a complete file for the next start of the program."""
        if self.state is not BrowserFileState.DONE or self.path is None:
            return
        try:
            with self.path.open("rb+") as handle:
                os.fsync(handle.fileno())
            os.replace(self.path, self.path.with_name(_KEPT_NAME))
        except OSError as exc:
            logger.warning("The file of the browser was not kept: %s", exc)

    @classmethod
    def kept_in(cls, folder: Path, name: str, address: str) -> Self | None:
        """Return the file that keep() has left in the folder of a download."""
        path = folder / _KEPT_NAME
        if not path.is_file():
            return None
        size = path.stat().st_size
        return cls(name, address, size, path=path, received=size, state=BrowserFileState.DONE)

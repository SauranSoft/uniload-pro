"""The temporary folder of one download.

    manifest.json   which file of the server the data belongs to
    layout.json     how many segments the parts were cut into
    part_NN.dat     data of one segment
    payload.bin     the beginning of the file without gaps
    *.len           how much of the part or payload is safely on the disk
    ready.json      the payload is the complete, checked file; it only has to be moved
    copy.json       unfinished copy in a folder on another disk (storage.py)

After a power failure Windows can show the full length of a file whose last blocks were never
written; they read as zeros. So the length of the data is not trusted by itself: from time to
time the data is flushed to the disk and the length reached is recorded beside it.

Every such wait takes a few milliseconds, or tens of them on a hard disk. A list can have
thousands of small files, so they wait only for what keeps wrong data out of them.
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import os
import shutil
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any, Final, Self

import aiofiles

from uniload_core.config import MAX_THREADS
from uniload_core.engines.base import DownloadController
from uniload_core.file_marks import FileMarks, mime_type
from uniload_core.security import ensure_path_within_base
from uniload_core.storage import retry_while_busy, write_atomically

logger = logging.getLogger(__name__)

MANIFEST_NAME: Final[str] = "manifest.json"
_LAYOUT_NAME: Final[str] = "layout.json"
_READY_NAME: Final[str] = "ready.json"
_PART_PATTERN: Final[str] = "part_*.dat"
# How much of each part may have to be downloaded again after a crash, whichever comes first
_CONFIRM_BYTES: Final[int] = 8 * 1024 * 1024
_CONFIRM_SEC: Final[float] = 10.0
_JOIN_BUFFER_BYTES: Final[int] = 1024 * 1024


def _is_worth_waiting(size: int | None) -> bool:
    """False if it is easier to download so much again than to wait for the disk every time."""
    return size is None or size >= _CONFIRM_BYTES


class PartFile:
    """A growing piece of a file and the record of how much of it is safely on the disk."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._record = path.with_suffix(".len")

    @property
    def size(self) -> int:
        """Bytes in the file now; 0 if there is no file."""
        try:
            return self.path.stat().st_size
        except OSError:
            return 0

    @property
    def confirmed_size(self) -> int:
        """Bytes that are safely on the disk."""
        size = self.size
        return min(size, self._confirmed_length(size))

    @property
    def has_record(self) -> bool:
        """False for data left by a version before 15.2.1."""
        return self._record.exists()

    def read(self, first: int, length: int) -> bytes:
        """Return some bytes from the middle of the data."""
        with self.path.open("rb") as handle:
            handle.seek(first)
            return handle.read(length)

    def restore(self, limit: int | None = None) -> int:
        """Cut off everything that was never confirmed and return the length that is left.

        Called once when a download starts or goes on after a restart of the program.
        """
        size, length = self.size, self.confirmed_size
        if limit is not None and length > limit:
            length = 0  # Not a piece of this file
        if length < size:
            logger.info("%s: %d of %d bytes are confirmed.", self.path.name, length, size)
            self.cut(length)
        return length

    def cut(self, length: int) -> None:
        """Shorten the data; the record goes first, so that it never promises too much."""
        if length <= 0:
            self.delete()
            return
        self._write_record(length, wait=True)
        retry_while_busy(lambda: os.truncate(self.path, length))

    def flush(self) -> int:
        """Wait until the data is on the disk and return its length."""
        with retry_while_busy(lambda: self.path.open("rb+")) as handle:
            length = handle.seek(0, os.SEEK_END)
            os.fsync(handle.fileno())
        return length

    def confirm(self, *, wait: bool = True) -> None:
        """Record how much data is safely on the disk.

        Without waiting for the record itself, a power failure can leave the previous one,
        which promises less.
        """
        self._write_record(self.flush(), wait=wait)

    def settle(self) -> None:
        """Make sure that all the data is on the disk; usually that is known already."""
        if not self.has_record or self.confirmed_size < self.size:
            self.confirm()

    def begin(self) -> None:
        """Make sure that a record exists before the first new byte is written."""
        if self.size and not self.has_record:
            self.confirm()
        elif not self.size:
            self._write_record(0, wait=True)

    def delete(self) -> None:
        """Remove the data, then the record: data without a record would be trusted."""
        for path in (self.path, self._record):
            retry_while_busy(functools.partial(path.unlink, missing_ok=True))

    def become(self, other: PartFile) -> None:
        """Turn this finished part into another, not yet existing one."""
        other._write_record(self.flush(), wait=True)
        retry_while_busy(lambda: os.replace(self.path, other.path))
        self._record.unlink(missing_ok=True)

    def _write_record(self, length: int, *, wait: bool) -> None:
        """Overwrite the record in place: 20 bytes reach the disk either whole or not at all."""
        flags = os.O_WRONLY | os.O_CREAT | getattr(os, "O_BINARY", 0)
        descriptor = os.open(self._record, flags, 0o600)
        try:
            os.write(descriptor, f"{length:<20}".encode())
            if wait:
                os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def _confirmed_length(self, size: int) -> int:
        try:
            text = self._record.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            return size
        except (OSError, ValueError):
            return 0
        return int(text) if text.isdecimal() and len(text) < 20 else 0


class PartWriter:
    """Writes the data of one reply to a part and confirms it from time to time."""

    def __init__(self, part: PartFile, controller: DownloadController, *, append: bool) -> None:
        self._part = part
        self._controller = controller
        self._append = append
        self._file: Any = None
        self._confirmed_size = 0
        self._confirm_at = 0.0
        self.size = 0

    async def __aenter__(self) -> Self:
        if not self._append:
            await asyncio.to_thread(self._part.delete)
        await asyncio.to_thread(self._part.begin)
        self._file = await aiofiles.open(self._part.path, "ab")
        self.size = self._confirmed_size = self._part.size
        self._confirm_at = time.monotonic() + _CONFIRM_SEC
        return self

    async def write(self, chunk: bytes) -> None:
        """Append a chunk of data."""
        await self._file.write(chunk)
        self.size += len(chunk)
        is_due = time.monotonic() >= self._confirm_at
        if is_due or self.size - self._confirmed_size >= _CONFIRM_BYTES:
            await self._file.flush()
            await self._confirm()

    async def _confirm(self, *, wait: bool = False) -> None:
        try:
            await asyncio.to_thread(self._part.confirm, wait=wait)
            self._confirmed_size = self.size
        except OSError as exc:
            # The data itself is written; after a crash more of it is downloaded again
            logger.warning("Could not confirm %s: %s", self._part.path.name, exc)
        self._confirm_at = time.monotonic() + _CONFIRM_SEC

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        if exc_type is None:
            await self._file.close()  # An error here means that the data is not complete
        else:
            with suppress(OSError):
                await self._file.close()
        # A chunk that was being written when the task was stopped is in the file, not in size
        size = self._part.size
        if size != self._confirmed_size and not self._controller.wipe_on_cancel:
            await self._confirm(wait=_is_worth_waiting(size))


class StagingFolder:
    """Reads and writes the temporary folder of one download."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.payload = PartFile(path / "payload.bin")

    def part(self, index: int) -> PartFile:
        """Return the part of a segment."""
        return PartFile(self.path / f"part_{index:02d}.dat")

    def saved_bytes(self) -> int:
        """Bytes with which a download can go on, in all parts."""
        parts = [*self.path.glob(_PART_PATTERN), self.payload.path]
        return sum(PartFile(path).confirmed_size for path in parts)

    # --- Which file the data belongs to -------------------------------------------------

    def load_marks(self) -> FileMarks | None:
        """Return the marks of the file whose data is saved; None if nothing is known."""
        path = self.path / MANIFEST_NAME
        if not path.is_file():
            return None
        saved = _read_json(path)
        size = saved.get("total_bytes")
        return FileMarks(
            size=size if isinstance(size, int) else None,
            etag=_text(saved.get("etag")),
            modified=_text(saved.get("last_modified")),
            mime=mime_type(_text(saved.get("content_type"))),
        )

    def could_resume(self) -> bool:
        """True if the server was able to continue this file when it was saved."""
        answer = _read_json(self.path / MANIFEST_NAME).get("can_resume")
        # Versions before 15.2.1 did not note it, but parts are proof enough
        return answer if isinstance(answer, bool) else self._has_parts()

    def save_marks(self, marks: FileMarks, *, can_resume: bool) -> None:
        """Remember whose data is going to be saved."""
        _write_json(
            self.path / MANIFEST_NAME,
            {
                "total_bytes": marks.size,
                "etag": marks.etag,
                "last_modified": marks.modified,
                "content_type": marks.mime,
                "can_resume": can_resume,
            },
            wait=_is_worth_waiting(marks.size),
        )

    def clear(self) -> None:
        """Remove everything but the manifest.

        Raises OSError if something cannot be removed: data of another version that stayed
        behind would get into the file.
        """
        for entry in self.path.iterdir():
            if entry.name == MANIFEST_NAME:
                continue
            verified = ensure_path_within_base(self.path, entry)
            if verified.is_dir():
                shutil.rmtree(verified)
            else:
                retry_while_busy(functools.partial(verified.unlink, missing_ok=True))

    # --- Parts --------------------------------------------------------------------------

    def _has_parts(self) -> bool:
        return any(PartFile(path).size for path in self.path.glob(_PART_PATTERN))

    def saved_layout(self, count_before_14: int) -> int | None:
        """Return how many segments the saved parts were cut into; None if there are none.

        Part N covers a byte range that depends on the segment count, so parts can only be
        used together with it. Versions before 14.0 did not record the count.
        """
        if not self._has_parts():
            return None
        layout_path = self.path / _LAYOUT_NAME
        if not layout_path.is_file():
            return count_before_14
        count = _read_json(layout_path).get("segments")
        return count if isinstance(count, int) and 0 < count <= MAX_THREADS else None

    def use_layout(self, segment_count: int) -> None:
        """Start working with this number of segments; parts of another layout are dropped."""
        if self.saved_layout(segment_count) != segment_count:
            self.drop_parts()
        _write_json(self.path / _LAYOUT_NAME, {"segments": segment_count})

    def drop_parts(self) -> None:
        """Delete all parts; the payload, which has no gaps, stays."""
        for path in self.path.glob(_PART_PATTERN):
            PartFile(path).delete()

    def join(self, parts: Sequence[PartFile], check: Callable[[], None]) -> None:
        """Move finished parts, one after another, to the end of the payload.

        A part is deleted only when its data is safe in the payload. So joining needs free
        space for one part instead of the whole file, and can go on after a crash.
        `check` is called often and stops the work by raising an error.
        """
        for part in parts:
            check()
            if not self.payload.size:
                part.become(self.payload)
                continue
            with part.path.open("rb") as source, self.payload.path.open("ab") as target:
                while chunk := source.read(_JOIN_BUFFER_BYTES):
                    check()
                    target.write(chunk)
            self.payload.confirm()
            part.delete()

    # --- The finished file --------------------------------------------------------------

    def mark_ready(self, sha256: str) -> None:
        """Remember that the payload is complete and checked."""
        size = self.payload.size
        _write_json(
            self.path / _READY_NAME,
            {"size": size, "sha256": sha256},
            wait=_is_worth_waiting(size),
        )

    def ready_digest(self) -> str | None:
        """Return the SHA-256 of the finished file, or None if there is no finished file."""
        ready = _read_json(self.path / _READY_NAME)
        size = self.payload.size
        if not size or ready.get("size") != size:
            return None
        return _text(ready.get("sha256"))


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _read_json(path: Path) -> dict[str, Any]:
    """Read a small service file; a missing or damaged one is the same as an empty one."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_json(path: Path, data: dict[str, Any], *, wait: bool = True) -> None:
    write_atomically(path, json.dumps(data), wait=wait)

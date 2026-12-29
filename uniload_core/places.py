"""Bookmarks and visited pages of the built-in browser, in a small database of their own.

It lies in the folder of the browser, so whoever erases the browser's data erases it too.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

from uniload_core.web_address import is_web_address

logger = logging.getLogger(__name__)

PLACES_NAME: Final[str] = "places.db"
VISITS_KEPT_DAYS: Final[int] = 90
_MAX_TITLE: Final[int] = 300
_MAX_ADDRESS: Final[int] = 4000

_SQL_CREATE: Final[str] = """
CREATE TABLE IF NOT EXISTS bookmarks (
    address TEXT PRIMARY KEY, title TEXT NOT NULL, saved_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS visits (
    address TEXT PRIMARY KEY, title TEXT NOT NULL, saved_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_visits_saved_at ON visits(saved_at DESC);
"""


@dataclass(frozen=True, slots=True)
class Place:
    """A page that the user has saved or visited."""

    address: str
    title: str
    saved_at: datetime

    def matches(self, text: str) -> bool:
        """Tell if every word of a search is in the title or in the address."""
        content = f"{self.title} {self.address}".casefold()
        return all(word in content for word in text.casefold().split())


class Places:
    """Every call opens the file anew: it may be erased at any time.

    A record that cannot be written is only logged. Browsing must not stop because of it.
    """

    def __init__(self, folder: Path) -> None:
        self._path = folder / PLACES_NAME
        self._lock = threading.Lock()

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with (
            self._lock,
            closing(sqlite3.connect(self._path, timeout=1)) as connection,
            connection,
        ):
            connection.executescript(_SQL_CREATE)
            yield connection

    def _change(self, sql: str, *values: tuple[object, ...]) -> bool:
        for is_last_try in (False, True):
            try:
                with self._open() as connection:
                    connection.executemany(sql, values or ((),))
            except sqlite3.OperationalError as exc:  # Locked, read-only, no space
                logger.warning("A page was not written down: %s", exc)
                return False
            except (sqlite3.DatabaseError, OSError) as exc:
                logger.error("The pages of the browser are damaged: %s", exc)
                if is_last_try or not self._set_aside():
                    return False
            else:
                return True
        return False

    def _read(self, sql: str, values: tuple[object, ...] = ()) -> list[Place]:
        if not self._path.is_file():
            return []
        try:
            with self._open() as connection:
                rows = connection.execute(sql, values).fetchall()
            return [Place(row[0], row[1], datetime.fromisoformat(row[2])) for row in rows]
        except (sqlite3.Error, OSError, TypeError, ValueError) as exc:
            logger.error("The pages of the browser cannot be read: %s", exc)
            return []

    def _set_aside(self) -> bool:
        try:
            self._path.replace(self._path.with_suffix(".damaged"))
        except OSError as exc:
            logger.error("The damaged file stays: %s", exc)
            return False
        return True

    # Bookmarks

    def bookmarks(self) -> list[Place]:
        """Return the bookmarks, the newest first."""
        return self._read("SELECT * FROM bookmarks ORDER BY saved_at DESC, rowid DESC")

    def is_bookmark(self, address: str) -> bool:
        return bool(self._read("SELECT * FROM bookmarks WHERE address = ?", (address,)))

    def add_bookmark(self, address: str, title: str) -> bool:
        return self._save("bookmarks", address, title)

    def remove_bookmark(self, address: str) -> bool:
        return self._change("DELETE FROM bookmarks WHERE address = ?", (address,))

    # History

    def visits(self) -> list[Place]:
        """Return the visited pages, the last one first."""
        return self._read("SELECT * FROM visits ORDER BY saved_at DESC, rowid DESC")

    def add_visit(self, address: str, title: str) -> None:
        if self._save("visits", address, title):
            oldest = datetime.now(UTC) - timedelta(days=VISITS_KEPT_DAYS)
            self._change("DELETE FROM visits WHERE saved_at < ?", (oldest.isoformat(),))

    def name_visit(self, address: str, title: str) -> None:
        """Pages often tell their title later than their address."""
        if title:
            self._change(
                "UPDATE visits SET title = ? WHERE address = ?", (title[:_MAX_TITLE], address)
            )

    def remove_visit(self, address: str) -> bool:
        return self._change("DELETE FROM visits WHERE address = ?", (address,))

    def clear_visits(self) -> bool:
        if not self._path.is_file():
            return True
        if not self._change("DELETE FROM visits"):
            return False
        try:
            # Or the addresses could still be read in the free pages of the file
            with self._lock, closing(sqlite3.connect(self._path, timeout=1)) as connection:
                connection.execute("VACUUM")
        except sqlite3.Error as exc:
            logger.warning("The file of the pages was not cleaned: %s", exc)
            return False
        return True

    def _save(self, table: str, address: str, title: str) -> bool:
        if not is_web_address(address) or len(address) > _MAX_ADDRESS:
            return False
        sql = {
            "bookmarks": "INSERT OR REPLACE INTO bookmarks VALUES (?, ?, ?)",
            "visits": "INSERT OR REPLACE INTO visits VALUES (?, ?, ?)",
        }[table]
        return self._change(sql, (address, title[:_MAX_TITLE], datetime.now(UTC).isoformat()))

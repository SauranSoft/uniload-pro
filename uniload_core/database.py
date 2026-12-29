"""Thread-safe SQLite persistence for download tasks, history, and Explorer-tree queries."""

from __future__ import annotations

import logging
import shutil
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import Any, Final, Self

from uniload_core.i18n import tr
from uniload_core.models import (
    DownloadTask,
    EngineKind,
    MediaCategory,
    TaskStatus,
    utc_now_iso,
)
from uniload_core.storage import retry_while_busy

logger = logging.getLogger(__name__)

_SCHEMA_VERSION: Final[int] = 4
# How long a change waits for another program that holds the file. The window waits too, and
# nothing is lost: records that were not written are written later.
_BUSY_TIMEOUT_MS: Final[int] = 1000
_RETRY_SEC: Final[float] = 30.0
_OLDER_BACKUP_AGE_SEC: Final[float] = 24 * 60 * 60
_DAMAGED_COPIES_KEPT: Final[int] = 3
_MAX_SQLITE_INT: Final[int] = 2**63 - 1

# A record as SQLite stores it
type _Row = Mapping[str, Any] | sqlite3.Row

_ACTIVE_STATUSES: Final[tuple[str, ...]] = (
    TaskStatus.PENDING.value,
    TaskStatus.INSPECTING.value,
    TaskStatus.DOWNLOADING.value,
    TaskStatus.PAUSED.value,
    TaskStatus.ASSEMBLING.value,
)

_SQL_CREATE_TASKS: Final[str] = """
CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    final_url TEXT,
    engine TEXT NOT NULL,
    category TEXT NOT NULL,
    status TEXT NOT NULL,
    filename TEXT NOT NULL DEFAULT '',
    site_key TEXT NOT NULL DEFAULT '',
    target_path TEXT,
    staging_dir TEXT,
    quality_label TEXT NOT NULL DEFAULT '',
    selected_format_id TEXT,
    requested_mode TEXT NOT NULL DEFAULT 'video',
    total_bytes INTEGER,
    downloaded_bytes INTEGER NOT NULL DEFAULT 0,
    etag TEXT,
    last_modified TEXT,
    sha256 TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    queue_order INTEGER,
    page_url TEXT,
    page_title TEXT
);
"""

_SQL_CREATE_INDEXES: Final[tuple[str, ...]] = (
    "CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);",
    "CREATE INDEX IF NOT EXISTS idx_tasks_category ON tasks(category);",
    "CREATE INDEX IF NOT EXISTS idx_tasks_created_at ON tasks(created_at DESC);",
)

_SQL_UPSERT_TASK: Final[str] = """
INSERT INTO tasks (
    task_id, url, final_url, engine, category, status, filename, site_key,
    target_path, staging_dir, quality_label, selected_format_id, requested_mode,
    total_bytes, downloaded_bytes, etag, last_modified, sha256, error_message,
    created_at, updated_at, queue_order, page_url, page_title
) VALUES (
    :task_id, :url, :final_url, :engine, :category, :status, :filename, :site_key,
    :target_path, :staging_dir, :quality_label, :selected_format_id, :requested_mode,
    :total_bytes, :downloaded_bytes, :etag, :last_modified, :sha256, :error_message,
    :created_at, :updated_at, :queue_order, :page_url, :page_title
)
ON CONFLICT(task_id) DO UPDATE SET
    url = excluded.url,
    final_url = excluded.final_url,
    engine = excluded.engine,
    category = excluded.category,
    status = excluded.status,
    filename = excluded.filename,
    site_key = excluded.site_key,
    target_path = excluded.target_path,
    staging_dir = excluded.staging_dir,
    quality_label = excluded.quality_label,
    selected_format_id = excluded.selected_format_id,
    requested_mode = excluded.requested_mode,
    total_bytes = excluded.total_bytes,
    downloaded_bytes = excluded.downloaded_bytes,
    etag = excluded.etag,
    last_modified = excluded.last_modified,
    sha256 = excluded.sha256,
    error_message = excluded.error_message,
    updated_at = excluded.updated_at,
    queue_order = excluded.queue_order,
    page_url = excluded.page_url,
    page_title = excluded.page_title;
"""

_SQL_GET_TASK: Final[str] = "SELECT * FROM tasks WHERE task_id = ?;"

_SQL_LIST_TASKS: Final[str] = """
SELECT * FROM tasks
WHERE (? IS NULL OR status = ?)
  AND (? IS NULL OR category = ?)
ORDER BY created_at DESC
LIMIT ?;
"""

_SQL_ACTIVE_TASKS: Final[str] = """
SELECT * FROM tasks
WHERE status IN (?, ?, ?, ?, ?);
"""

_SQL_RECENT_RESUMABLE_TASKS: Final[str] = """
SELECT * FROM tasks
WHERE status IN ('failed', 'cancelled')
  AND updated_at >= ?;
"""

_SQL_WAITING_TASKS: Final[str] = "SELECT * FROM tasks WHERE status = 'pending';"

_SQL_LAST_QUEUE_ORDER: Final[str] = "SELECT MAX(queue_order) FROM tasks;"

_SQL_HAS_RECORDS: Final[str] = """
SELECT EXISTS(SELECT 1 FROM tasks) OR EXISTS(SELECT 1 FROM settings);
"""

_SQL_CREATE_SETTINGS: Final[str] = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

_SQL_GET_SETTING: Final[str] = "SELECT value FROM settings WHERE key = ?;"

_SQL_SET_SETTING: Final[str] = """
INSERT INTO settings (key, value) VALUES (?, ?)
ON CONFLICT(key) DO UPDATE SET value = excluded.value;
"""

_SQL_DELETE_SETTING: Final[str] = "DELETE FROM settings WHERE key = ?;"

_SQL_DELETE_TASK: Final[str] = "DELETE FROM tasks WHERE task_id = ?;"

_SQL_CLEAR_FINISHED: Final[str] = """
DELETE FROM tasks
WHERE status NOT IN (?, ?, ?, ?, ?);
"""


def _is_corruption(exc: sqlite3.DatabaseError) -> bool:
    """True if the file itself is damaged, not merely locked, read-only or on a full disk."""
    code = getattr(exc, "sqlite_errorcode", None)
    return isinstance(code, int) and (code & 0xFF) in {
        sqlite3.SQLITE_CORRUPT,
        sqlite3.SQLITE_NOTADB,
    }


def _known[E: Enum](kind: type[E], raw: object, fallback: E) -> E:
    """Read an enum value written by another version of the program."""
    try:
        return kind(str(raw))
    except ValueError:
        logger.warning("Unknown %s in the history: %r", kind.__name__, raw)
        return fallback


def _as_int(raw: object) -> int | None:
    return raw if isinstance(raw, int) else None


def _storable(value: str | int | None) -> str | int | None:
    """Return what SQLite takes instead of a value from outside that it refuses."""
    if isinstance(value, str):
        # Damaged links and the texts of sites can have halves of characters
        return value.encode("utf-8", "replace").decode("utf-8")
    if value is not None and abs(value) > _MAX_SQLITE_INT:
        return None  # No file is that large
    return value


def _row_of(task: DownloadTask) -> dict[str, Any]:
    """Turn a task into a record. Cookies and other data of the session are left out."""
    values: dict[str, str | int | None] = {
        "task_id": task.task_id,
        "url": task.url,
        "final_url": task.final_url,
        "engine": task.engine.value,
        "category": task.category.value,
        "status": task.status.value,
        "filename": task.filename,
        "site_key": task.site_key,
        "target_path": str(task.target_path) if task.target_path else None,
        "staging_dir": str(task.staging_dir) if task.staging_dir else None,
        "quality_label": task.quality_label,
        "selected_format_id": task.selected_format_id,
        "requested_mode": task.requested_mode,
        "total_bytes": task.total_bytes,
        "downloaded_bytes": _storable(task.downloaded_bytes) or 0,
        "etag": task.etag,
        "last_modified": task.last_modified,
        "sha256": task.sha256,
        "error_message": task.error_message,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
        "queue_order": task.queue_order,
        "page_url": task.page_url,
        "page_title": task.page_title,
    }
    return {name: _storable(value) for name, value in values.items()}


def _has_records(conn: sqlite3.Connection) -> bool:
    """True if there is at least one download or setting."""
    return bool(conn.execute(_SQL_HAS_RECORDS).fetchone()[0])


def _is_healthy(conn: sqlite3.Connection) -> bool:
    row = conn.execute("PRAGMA quick_check(1);").fetchone()
    return row is not None and str(row[0]) == "ok"


def _is_useful_copy(path: Path) -> bool:
    """True if a copy of the history is whole and has something in it."""
    try:
        # "Immutable" also keeps SQLite from putting its journals beside the copy
        address = f"{path.absolute().as_uri()}?mode=ro&immutable=1"
        with closing(sqlite3.connect(address, uri=True)) as copy:
            return _is_healthy(copy) and _has_records(copy)
    except sqlite3.Error:
        return False


class DatabaseRecovery(Enum):
    """What happened at startup to a history file that was damaged or lost."""

    FROM_BACKUP = "backup"
    STARTED_EMPTY = "empty"


class TaskDatabase:
    """SQLite state store for download tasks and history.

    A download does not depend on it. A record that cannot be written now, because the disk
    is full or another program holds the file, waits in memory: every reader gets it from
    there, and the next change that succeeds writes it. Reading and the commands of the user
    (settings, removing) raise sqlite3.Error.

    Two copies of the healthy file are kept beside it: the newest one, and one that is about
    a day old. A copy takes the place of a file that is damaged, lost or emptied. A damaged
    file is set aside.
    """

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._backup_path = db_path.with_name(f"{db_path.stem}.backup{db_path.suffix}")
        self._older_backup_path = db_path.with_name(
            f"{db_path.stem}.backup-old{db_path.suffix}"
        )
        self.recovery: DatabaseRecovery | None = None
        self.damaged_copy: Path | None = None
        self._waiting: dict[str, dict[str, Any]] = {}
        self._last_queue_order: int | None = None
        self._retry: threading.Timer | None = None
        self._closed = False
        self._lock = threading.RLock()
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._conn = self._open()
        except sqlite3.DatabaseError as exc:
            if not _is_corruption(exc):
                raise
            logger.error("The history file is damaged: %s", exc)
            self._set_aside()
            self.recovery = DatabaseRecovery.STARTED_EMPTY
            self._conn = self._open()
        # Even a history that the user has cleared holds settings, so this one is new or lost
        if not _has_records(self._conn) and self._restore():
            self.recovery = DatabaseRecovery.FROM_BACKUP
        self._drop_old_damaged_copies()
        self._keep_older_backup()
        self._save_backup()

    def _open(self) -> sqlite3.Connection:
        """Open the file and check it; sqlite3.DatabaseError if it is damaged."""
        conn = sqlite3.connect(str(self._db_path), timeout=10.0, check_same_thread=False)
        try:
            conn.row_factory = sqlite3.Row
            self._initialize_schema(conn)
            if not _is_healthy(conn):
                damaged = sqlite3.DatabaseError("quick_check failed")
                damaged.sqlite_errorcode = sqlite3.SQLITE_CORRUPT
                raise damaged
        except BaseException:
            conn.close()  # Windows cannot rename a file that is still open
            raise
        return conn

    @staticmethod
    def _initialize_schema(conn: sqlite3.Connection) -> None:
        """Apply pragmas and create tables/indexes idempotently.

        A file that has them already is only read, so the program also starts while the disk
        is full or another program holds the file.
        """
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute(f"PRAGMA busy_timeout={_BUSY_TIMEOUT_MS};")
        conn.execute(_SQL_CREATE_TASKS)
        conn.execute(_SQL_CREATE_SETTINGS)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(tasks);")}
        # Files of versions before 15.3 and before 16.0
        added = {"queue_order": "INTEGER", "page_url": "TEXT", "page_title": "TEXT"}
        for name, kind in added.items():
            if name not in columns:
                conn.execute(f"ALTER TABLE tasks ADD COLUMN {name} {kind};")
        for idx_sql in _SQL_CREATE_INDEXES:
            conn.execute(idx_sql)
        if conn.execute("PRAGMA user_version;").fetchone()[0] != _SCHEMA_VERSION:
            conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION};")

    # --- Copies of the file ----------------------------------------------------------------

    def _set_aside(self) -> None:
        """Rename the damaged file, so that a new one can be made in its place."""
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
        damaged_copy = self._db_path.with_name(
            f"{self._db_path.stem}.damaged-{stamp}{self._db_path.suffix}"
        )
        retry_while_busy(lambda: self._db_path.replace(damaged_copy))
        self.damaged_copy = damaged_copy
        self._drop_journals()

    def _drop_journals(self) -> None:
        # The journals belong to the old file and would be replayed into the new one
        for suffix in ("-wal", "-shm"):
            Path(f"{self._db_path}{suffix}").unlink(missing_ok=True)

    def _restore(self) -> bool:
        """Put the newest useful copy in place of the empty file; False if there is none."""
        for copy in (self._backup_path, self._older_backup_path):
            if not _is_useful_copy(copy):
                continue
            self._conn.close()
            try:
                self._replace_with(copy)
                self._conn = self._open()
            except (sqlite3.Error, OSError) as exc:
                logger.error("The history was not restored from %s: %s", copy.name, exc)
                self._replace_with(None)
                self._conn = self._open()
            else:
                logger.warning("History restored from %s.", copy.name)
                return True
        return False

    def _replace_with(self, copy: Path | None) -> None:
        retry_while_busy(lambda: self._db_path.unlink(missing_ok=True))
        self._drop_journals()
        if copy is not None:
            shutil.copyfile(copy, self._db_path)

    def _drop_old_damaged_copies(self) -> None:
        pattern = f"{self._db_path.stem}.damaged-*{self._db_path.suffix}"
        # The names end with the time, so the last ones are the newest
        for path in sorted(self._db_path.parent.glob(pattern))[:-_DAMAGED_COPIES_KEPT]:
            self._drop_copy(path)

    @staticmethod
    def _drop_copy(path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("A copy of the history was not deleted: %s", exc)

    def _keep_older_backup(self) -> None:
        """Once a day put the copy of the last run aside, before a new one replaces it."""
        try:
            age = time.time() - self._older_backup_path.stat().st_mtime
            if 0 <= age < _OLDER_BACKUP_AGE_SEC:
                return
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning("The older copy of the history cannot be checked: %s", exc)
        if _is_useful_copy(self._backup_path):
            try:
                self._backup_path.replace(self._older_backup_path)
            except OSError as exc:
                logger.warning("The older copy of the history was not kept: %s", exc)

    def _save_backup(self) -> None:
        """Copy the healthy database beside itself; a failure never stops the program."""
        partial = Path(f"{self._backup_path}.tmp")
        try:
            with self._lock:
                if not _has_records(self._conn):
                    return  # Must not take the place of a copy that has some
                partial.unlink(missing_ok=True)
                with closing(sqlite3.connect(str(partial))) as target:
                    self._conn.backup(target)
            partial.replace(self._backup_path)
        except (sqlite3.Error, OSError) as exc:
            logger.warning("The history backup was not saved: %s", exc)
            self._drop_copy(partial)

    def _renew_backups(self) -> None:
        """Make the copies forget what the user has just removed."""
        self._drop_copy(self._older_backup_path)
        if not _has_records(self._conn):
            self._drop_copy(self._backup_path)
        self._save_backup()

    # --- Changes ---------------------------------------------------------------------------

    @contextmanager
    def _change(self) -> Iterator[sqlite3.Connection]:
        """Make a change in one transaction together with the records that wait in memory."""
        with self._lock:
            with self._conn:
                self._conn.executemany(_SQL_UPSERT_TASK, list(self._waiting.values()))
                yield self._conn
            self._waiting.clear()

    def _write_waiting(self) -> None:
        """Write the records that wait in memory; if that fails, try again later."""
        with self._lock:
            if self._closed or not self._waiting:
                return
            try:
                with self._change():
                    pass
            except sqlite3.Error as exc:
                logger.warning(
                    "The history was not saved, %d record(s) wait: %s", len(self._waiting), exc
                )
                self._stop_retry()
                self._retry = threading.Timer(_RETRY_SEC, self._write_waiting)
                self._retry.daemon = True
                self._retry.start()

    def _stop_retry(self) -> None:
        if self._retry is not None:
            self._retry.cancel()
            self._retry = None

    def close(self) -> None:
        """Close the underlying SQLite connection safely."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._stop_retry()
            try:
                if self._waiting:
                    with self._change():
                        pass
            except sqlite3.Error as exc:
                logger.error("%d record(s) of the history are lost: %s", len(self._waiting), exc)
            try:
                if _is_healthy(self._conn):
                    self._save_backup()
            except sqlite3.Error as exc:
                logger.warning("The history was not checked at exit: %s", exc)
            self._conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        self.close()

    def upsert_task(self, task: DownloadTask) -> None:
        """Insert or update a full DownloadTask record; it waits in memory if that fails."""
        task.updated_at = utc_now_iso()
        with self._lock:
            self._waiting[task.task_id] = _row_of(task)
            self._write_waiting()

    def enqueue(self, tasks: list[DownloadTask]) -> None:
        """Put downloads at the end of the queue, all of them in one change."""
        with self._lock:
            if self._last_queue_order is None:
                try:
                    last = self._conn.execute(_SQL_LAST_QUEUE_ORDER).fetchone()[0]
                except sqlite3.Error as exc:
                    logger.warning("The end of the queue is unknown: %s", exc)
                    last = None
                self._last_queue_order = _as_int(last) or 0
            for task in tasks:
                self._last_queue_order += 1
                task.queue_order = self._last_queue_order
                task.status = TaskStatus.PENDING
                task.error_message = None
            self.upsert_tasks(tasks)

    def upsert_tasks(self, tasks: list[DownloadTask]) -> None:
        """Insert or update several records in one change."""
        now = utc_now_iso()
        with self._lock:
            for task in tasks:
                task.updated_at = now
                self._waiting[task.task_id] = _row_of(task)
            self._write_waiting()

    def update_status(
        self, task_id: str, status: TaskStatus, *, error_message: str | None = None
    ) -> None:
        """Update task lifecycle status and the message that belongs to it."""
        with self._lock:
            task = self.get_task(task_id)
            if task is not None:
                task.status = status
                task.error_message = error_message
                self.upsert_task(task)

    def reconcile_interrupted_tasks(self) -> int:
        """Mark tasks left in an active state by a crash/close as failed (resumable).

        Must run at startup before any new download begins; otherwise such rows stay
        "active" forever and their staging folders are never reclaimed. Downloads that wait
        in the queue have not started and keep waiting.
        """
        with self._lock:
            interrupted = [
                row for row in self._active_rows() if row["status"] != TaskStatus.PENDING.value
            ]
            changes = {
                "status": TaskStatus.FAILED.value,
                "error_message": tr("core.db.interrupted"),
                "updated_at": utc_now_iso(),
            }
            for row in interrupted:
                self._waiting[row["task_id"]] = {**dict(row), **changes}
            self._write_waiting()
            return len(interrupted)

    def delete_task(self, task_id: str) -> None:
        """Delete a single task record by ID."""
        with self._lock:
            with self._change() as conn:
                conn.execute(_SQL_DELETE_TASK, (task_id,))
            self._renew_backups()

    def clear_finished(self) -> int:
        """Delete every record that is not an active download from history."""
        with self._lock:
            with self._change() as conn:
                removed = conn.execute(_SQL_CLEAR_FINISHED, _ACTIVE_STATUSES).rowcount
            self._renew_backups()
            return removed

    def set_setting(self, key: str, value: str) -> None:
        """Persist a UI/core setting value."""
        self.set_settings({key: value})

    def set_settings(self, values: dict[str, str]) -> None:
        """Persist several setting values atomically: all of them or none."""
        with self._change() as conn:
            conn.executemany(_SQL_SET_SETTING, list(values.items()))

    def delete_setting(self, key: str) -> None:
        """Remove a stored setting; does nothing if it is not there."""
        if self.get_setting(key) is not None:
            with self._change() as conn:
                conn.execute(_SQL_DELETE_SETTING, (key,))

    # --- Reading ---------------------------------------------------------------------------

    def _select(
        self, sql: str, params: tuple[object, ...], belongs: Callable[[_Row], bool]
    ) -> list[_Row]:
        """Read records of the file; those that wait in memory take the place of older ones."""
        with self._lock:
            rows: list[_Row] = self._conn.execute(sql, params).fetchall()
            if self._waiting:
                rows = [row for row in rows if row["task_id"] not in self._waiting]
                rows += [row for row in self._waiting.values() if belongs(row)]
        return rows

    def _active_rows(self) -> list[_Row]:
        return self._select(
            _SQL_ACTIVE_TASKS, _ACTIVE_STATUSES, lambda row: row["status"] in _ACTIVE_STATUSES
        )

    @staticmethod
    def _row_to_task(row: _Row) -> DownloadTask:
        """Convert a database row into a DownloadTask instance."""
        target_raw = row["target_path"]
        staging_raw = row["staging_dir"]
        return DownloadTask(
            task_id=str(row["task_id"]),
            url=str(row["url"]),
            final_url=row["final_url"],
            engine=_known(EngineKind, row["engine"], EngineKind.TURBO),
            category=_known(MediaCategory, row["category"], MediaCategory.FILE),
            status=_known(TaskStatus, row["status"], TaskStatus.FAILED),
            filename=str(row["filename"]),
            site_key=str(row["site_key"]),
            target_path=Path(target_raw) if target_raw else None,
            staging_dir=Path(staging_raw) if staging_raw else None,
            quality_label=str(row["quality_label"]),
            selected_format_id=row["selected_format_id"],
            requested_mode=str(row["requested_mode"]),
            total_bytes=_as_int(row["total_bytes"]),
            downloaded_bytes=_as_int(row["downloaded_bytes"]) or 0,
            etag=row["etag"],
            last_modified=row["last_modified"],
            sha256=row["sha256"],
            error_message=row["error_message"],
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
            queue_order=_as_int(row["queue_order"]),
            page_url=row["page_url"],
            page_title=row["page_title"],
        )

    def get_task(self, task_id: str) -> DownloadTask | None:
        """Fetch a single task by its identifier."""
        with self._lock:
            row: _Row | None = self._waiting.get(task_id)
            if row is None:
                row = self._conn.execute(_SQL_GET_TASK, (task_id,)).fetchone()
        return self._row_to_task(row) if row is not None else None

    def list_tasks(
        self,
        *,
        status: TaskStatus | None = None,
        category: MediaCategory | None = None,
        limit: int | None = 200,
    ) -> list[DownloadTask]:
        """Return tasks filtered by optional status and category, newest first.

        A limit of None returns all of them.
        """
        status_val = status.value if status is not None else None
        cat_val = category.value if category is not None else None
        safe_limit = None if limit is None else max(1, limit)
        rows = self._select(
            _SQL_LIST_TASKS,
            (status_val, status_val, cat_val, cat_val, -1 if safe_limit is None else safe_limit),
            lambda row: status_val in {None, row["status"]} and cat_val in {None, row["category"]},
        )
        rows.sort(key=lambda row: str(row["created_at"]), reverse=True)
        return [self._row_to_task(row) for row in rows[:safe_limit]]

    def list_waiting(self) -> list[DownloadTask]:
        """Return the downloads that wait in the queue, the next one first."""
        rows = self._select(
            _SQL_WAITING_TASKS, (), lambda row: row["status"] == TaskStatus.PENDING.value
        )
        tasks = [self._row_to_task(row) for row in rows]
        return sorted(tasks, key=lambda task: (task.queue_order or 0, task.created_at))

    def get_active_task_ids(self) -> set[str]:
        """Return IDs of tasks whose staging directories must be preserved."""
        return {str(row["task_id"]) for row in self._active_rows()}

    def get_preserved_staging_ids(self, *, max_age_days: int = 7) -> set[str]:
        """Return task IDs whose staging data must survive orphan cleanup.

        Active tasks are always kept; failed/cancelled tasks are kept for max_age_days so
        "Скачать заново" can resume them, after which their partial data is reclaimed.
        """
        cutoff = (datetime.now(UTC) - timedelta(days=max(0, max_age_days))).isoformat()
        unfinished = {TaskStatus.FAILED.value, TaskStatus.CANCELLED.value}
        rows = self._select(
            _SQL_RECENT_RESUMABLE_TASKS,
            (cutoff,),
            lambda row: row["status"] in unfinished and row["updated_at"] >= cutoff,
        )
        return self.get_active_task_ids() | {str(row["task_id"]) for row in rows}

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        """Return a persisted UI/core setting value."""
        with self._lock:
            row = self._conn.execute(_SQL_GET_SETTING, (key,)).fetchone()
        return str(row["value"]) if row is not None else default

"""Thread-safe SQLite persistence for download tasks, history, and Explorer-tree queries."""

from __future__ import annotations

import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final, Self

from uniload_core.i18n import tr
from uniload_core.models import (
    DownloadTask,
    EngineKind,
    MediaCategory,
    TaskStatus,
    utc_now_iso,
)

_SCHEMA_VERSION: Final[int] = 2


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
    updated_at TEXT NOT NULL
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
    created_at, updated_at
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(task_id) DO UPDATE SET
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
    updated_at = excluded.updated_at;
"""

_SQL_UPDATE_PROGRESS: Final[str] = """
UPDATE tasks
SET downloaded_bytes = ?,
    total_bytes = COALESCE(?, total_bytes),
    status = ?,
    updated_at = ?
WHERE task_id = ?;
"""

_SQL_UPDATE_STATUS: Final[str] = """
UPDATE tasks
SET status = ?,
    error_message = ?,
    sha256 = COALESCE(?, sha256),
    target_path = COALESCE(?, target_path),
    updated_at = ?
WHERE task_id = ?;
"""

_SQL_GET_TASK: Final[str] = "SELECT * FROM tasks WHERE task_id = ?;"

_SQL_LIST_TASKS: Final[str] = """
SELECT * FROM tasks
WHERE (? IS NULL OR status = ?)
  AND (? IS NULL OR category = ?)
ORDER BY created_at DESC
LIMIT ?;
"""

_SQL_ACTIVE_TASK_IDS: Final[str] = """
SELECT task_id FROM tasks
WHERE status IN (?, ?, ?, ?, ?);
"""

_SQL_RECONCILE_INTERRUPTED: Final[str] = """
UPDATE tasks
SET status = 'failed',
    error_message = ?,
    updated_at = ?
WHERE status IN (?, ?, ?, ?, ?);
"""

_SQL_RECENT_RESUMABLE_IDS: Final[str] = """
SELECT task_id FROM tasks
WHERE status IN ('failed', 'cancelled')
  AND updated_at >= ?;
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
WHERE status IN ('completed', 'skipped', 'cancelled', 'failed');
"""


class TaskDatabase:
    """SQLite state store for download tasks and history."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._lock = threading.RLock()
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(
            str(self._db_path),
            timeout=10.0,
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        self._initialize_schema()

    def _initialize_schema(self) -> None:
        """Apply pragmas and create tables/indexes idempotently."""
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._conn.execute(_SQL_CREATE_TASKS)
            self._conn.execute(_SQL_CREATE_SETTINGS)
            for idx_sql in _SQL_CREATE_INDEXES:
                self._conn.execute(idx_sql)
            self._conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION};")
            self._conn.commit()

    def close(self) -> None:
        """Close the underlying SQLite connection safely."""
        with self._lock:
            self._conn.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        self.close()

    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> DownloadTask:
        """Convert a database row into a DownloadTask instance."""
        target_raw = row["target_path"]
        staging_raw = row["staging_dir"]
        return DownloadTask(
            task_id=str(row["task_id"]),
            url=str(row["url"]),
            final_url=row["final_url"],
            engine=EngineKind(str(row["engine"])),
            category=MediaCategory(str(row["category"])),
            status=TaskStatus(str(row["status"])),
            filename=str(row["filename"]),
            site_key=str(row["site_key"]),
            target_path=Path(target_raw) if target_raw else None,
            staging_dir=Path(staging_raw) if staging_raw else None,
            quality_label=str(row["quality_label"]),
            selected_format_id=row["selected_format_id"],
            requested_mode=str(row["requested_mode"]),
            total_bytes=row["total_bytes"],
            downloaded_bytes=int(row["downloaded_bytes"]),
            etag=row["etag"],
            last_modified=row["last_modified"],
            sha256=row["sha256"],
            error_message=row["error_message"],
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    def upsert_task(self, task: DownloadTask) -> None:
        """Insert or update a full DownloadTask record (excluding sensitive session cookies)."""
        task.updated_at = utc_now_iso()
        params = (
            task.task_id,
            task.url,
            task.final_url,
            task.engine.value,
            task.category.value,
            task.status.value,
            task.filename,
            task.site_key,
            str(task.target_path) if task.target_path is not None else None,
            str(task.staging_dir) if task.staging_dir is not None else None,
            task.quality_label,
            task.selected_format_id,
            task.requested_mode,
            task.total_bytes,
            task.downloaded_bytes,
            task.etag,
            task.last_modified,
            task.sha256,
            task.error_message,
            task.created_at,
            task.updated_at,
        )
        with self._lock:
            self._conn.execute(_SQL_UPSERT_TASK, params)
            self._conn.commit()

    def update_progress(
        self,
        task_id: str,
        downloaded_bytes: int,
        *,
        total_bytes: int | None = None,
        status: TaskStatus = TaskStatus.DOWNLOADING,
    ) -> None:
        """Update byte progress and status for an active task."""
        with self._lock:
            self._conn.execute(
                _SQL_UPDATE_PROGRESS,
                (downloaded_bytes, total_bytes, status.value, utc_now_iso(), task_id),
            )
            self._conn.commit()

    def update_status(
        self,
        task_id: str,
        status: TaskStatus,
        *,
        error_message: str | None = None,
        sha256: str | None = None,
        target_path: Path | None = None,
    ) -> None:
        """Update task lifecycle status and optional completion metadata."""
        target_str = str(target_path) if target_path is not None else None
        with self._lock:
            self._conn.execute(
                _SQL_UPDATE_STATUS,
                (status.value, error_message, sha256, target_str, utc_now_iso(), task_id),
            )
            self._conn.commit()

    def get_task(self, task_id: str) -> DownloadTask | None:
        """Fetch a single task by its identifier."""
        with self._lock:
            row = self._conn.execute(_SQL_GET_TASK, (task_id,)).fetchone()
        return self._row_to_task(row) if row is not None else None

    def list_tasks(
        self,
        *,
        status: TaskStatus | None = None,
        category: MediaCategory | None = None,
        limit: int = 200,
    ) -> list[DownloadTask]:
        """Return tasks filtered by optional status and category, newest first."""
        status_val = status.value if status is not None else None
        cat_val = category.value if category is not None else None
        safe_limit = max(1, min(limit, 5000))
        with self._lock:
            rows = self._conn.execute(
                _SQL_LIST_TASKS,
                (status_val, status_val, cat_val, cat_val, safe_limit),
            ).fetchall()
        return [self._row_to_task(row) for row in rows]

    def get_active_task_ids(self) -> set[str]:
        """Return IDs of tasks whose staging directories must be preserved."""
        with self._lock:
            rows = self._conn.execute(_SQL_ACTIVE_TASK_IDS, _ACTIVE_STATUSES).fetchall()
        return {str(row["task_id"]) for row in rows}

    def reconcile_interrupted_tasks(self) -> int:
        """Mark tasks left in an active state by a crash/close as failed (resumable).

        Must run at startup before any new download begins; otherwise such rows stay
        "active" forever and their staging folders are never reclaimed.
        """
        with self._lock:
            cursor = self._conn.execute(
                _SQL_RECONCILE_INTERRUPTED,
                (tr("core.db.interrupted"), utc_now_iso(), *_ACTIVE_STATUSES),
            )
            self._conn.commit()
            return cursor.rowcount

    def get_preserved_staging_ids(self, *, max_age_days: int = 7) -> set[str]:
        """Return task IDs whose staging data must survive orphan cleanup.

        Active tasks are always kept; failed/cancelled tasks are kept for max_age_days so
        "Скачать заново" can resume them, after which their partial data is reclaimed.
        """
        cutoff = (datetime.now(UTC) - timedelta(days=max(0, max_age_days))).isoformat()
        with self._lock:
            rows = self._conn.execute(_SQL_RECENT_RESUMABLE_IDS, (cutoff,)).fetchall()
        return self.get_active_task_ids() | {str(row["task_id"]) for row in rows}

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        """Return a persisted UI/core setting value."""
        with self._lock:
            row = self._conn.execute(_SQL_GET_SETTING, (key,)).fetchone()
        return str(row["value"]) if row is not None else default

    def set_setting(self, key: str, value: str) -> None:
        """Persist a UI/core setting value."""
        with self._lock:
            self._conn.execute(_SQL_SET_SETTING, (key, value))
            self._conn.commit()

    def set_settings(self, values: dict[str, str]) -> None:
        """Persist several setting values atomically: all of them or none."""
        with self._lock:
            try:
                self._conn.executemany(_SQL_SET_SETTING, list(values.items()))
            except sqlite3.Error:
                self._conn.rollback()
                raise
            self._conn.commit()

    def delete_setting(self, key: str) -> None:
        """Remove a stored setting; does nothing if it is not there."""
        with self._lock:
            self._conn.execute(_SQL_DELETE_SETTING, (key,))
            self._conn.commit()

    def delete_task(self, task_id: str) -> None:
        """Delete a single task record by ID."""
        with self._lock:
            self._conn.execute(_SQL_DELETE_TASK, (task_id,))
            self._conn.commit()

    def clear_finished(self) -> int:
        """Delete completed, skipped, cancelled, and failed records from history."""
        with self._lock:
            cursor = self._conn.execute(_SQL_CLEAR_FINISHED)
            self._conn.commit()
            return cursor.rowcount

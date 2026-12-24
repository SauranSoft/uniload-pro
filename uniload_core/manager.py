"""High-level DownloadManager orchestrating inspection, routing, persistence, and engines."""

from __future__ import annotations

import codecs
import dataclasses
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Final, Self

from uniload_core.components import (
    ComponentError,
    ComponentManager,
    ComponentStatus,
    find_deno_binary,
)
from uniload_core.config import (
    DEFAULT_CONFIG,
    MAX_IMPORT_FILE_BYTES,
    MAX_IMPORT_URLS,
    QUALITY_BEST,
    CoreConfig,
)
from uniload_core.database import TaskDatabase
from uniload_core.engines import (
    DownloadController,
    EngineCancelledError,
    EngineError,
    MediaEngine,
    ProgressCallback,
    RemoteFileChangedError,
    TurboEngine,
)
from uniload_core.engines.cancellation import (
    CANCEL_GRACE_SEC,
    run_detached,
    until_cancelled,
)
from uniload_core.error_text import describe_error
from uniload_core.i18n import tr
from uniload_core.inspector import InspectionError, LinkInspector
from uniload_core.models import (
    BatchSummary,
    DownloadTask,
    EngineKind,
    MediaCategory,
    ProbeResult,
    ProgressSnapshot,
    RequestContext,
    TaskStatus,
)
from uniload_core.security import SecurityError, sanitize_log_text, sanitize_url_for_log
from uniload_core.settings import AppSettings, load_settings, save_settings
from uniload_core.storage import (
    AppPaths,
    apply_folder_overrides,
    cleanup_orphaned_staging,
    close_logging,
    initialize_app_paths,
    setup_logging,
)
from uniload_core.transfer import TransferMonitor
from uniload_core.ytdlp_guard import configure_js_runtime

logger = logging.getLogger(__name__)

# Partial data of failed/cancelled tasks is kept this long so "Скачать заново" can resume
RESUMABLE_STAGING_MAX_AGE_DAYS: Final[int] = 7
# After the file was replaced on the server this many times during one download, the next try
# takes it in one piece, which cannot be mixed from two versions
_MAX_FILE_CHANGES: Final[int] = 2


def load_urls_from_text_file(file_path: Path) -> list[str]:
    """Read URLs from a text file with size and count safeguards."""
    resolved = file_path.resolve()
    if not resolved.is_file():
        raise FileNotFoundError(tr("core.import.not_found", path=resolved))

    file_size = resolved.stat().st_size
    if file_size > MAX_IMPORT_FILE_BYTES:
        raise ValueError(
            tr("core.import.too_large", max_mb=MAX_IMPORT_FILE_BYTES // (1024 * 1024))
        )

    urls: list[str] = []
    for raw_line in _decode_text(resolved.read_bytes()).splitlines():
        cleaned = raw_line.strip()
        if not cleaned or cleaned.startswith("#"):
            continue
        urls.append(cleaned)
        if len(urls) >= MAX_IMPORT_URLS:
            logger.warning("URL import reached safety cap of %d entries.", MAX_IMPORT_URLS)
            break
    return urls


def _decode_text(data: bytes) -> str:
    """Decode a text file saved by any Windows editor: UTF-8, UTF-16 with BOM, or 1251."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1251", errors="replace")


def _take_over_row(task: DownloadTask, row: DownloadTask) -> None:
    """Continue a row of the history: what it shows stays until the link is checked again."""
    task.task_id = row.task_id
    task.created_at = row.created_at
    task.final_url = row.final_url
    task.engine = row.engine
    task.category = row.category
    task.filename = row.filename
    task.site_key = row.site_key
    task.target_path = row.target_path
    task.total_bytes = row.total_bytes
    task.last_modified = row.last_modified
    if row.status not in {TaskStatus.COMPLETED, TaskStatus.SKIPPED}:
        task.downloaded_bytes = row.downloaded_bytes


class DownloadManager:
    """Central facade uniting storage, SQLite history, inspector, and both engines."""

    def __init__(
        self,
        *,
        base_data_dir: Path | None = None,
        config: CoreConfig = DEFAULT_CONFIG,
    ) -> None:
        self._default_paths: AppPaths = initialize_app_paths(base_data_dir)
        self._paths: AppPaths = self._default_paths
        setup_logging(self._paths.logs_dir)
        self._db = TaskDatabase(self._paths.db_path)

        self._base_config = config
        self._settings: AppSettings = load_settings(
            self._db,
            AppSettings(threads=config.threads),
        )
        self._apply_runtime(self._settings)

        # Rows left "active" by a crash or forced close can never finish: mark them failed
        # (resumable) so their staging data is not pinned forever, then reclaim the rest.
        interrupted = self._db.reconcile_interrupted_tasks()
        if interrupted:
            logger.info("Marked %d interrupted task(s) as failed/resumable.", interrupted)
        cleanup_orphaned_staging(
            self._paths,
            self._db.get_preserved_staging_ids(max_age_days=RESUMABLE_STAGING_MAX_AGE_DAYS),
        )

    def _build_services(self, config: CoreConfig) -> None:
        """(Re)create inspector, engines, and component manager for a configuration."""
        self._config = config
        self._components = ComponentManager(self._paths, config=config)
        configure_js_runtime(find_deno_binary(self._paths.bin_dir))
        self._inspector = LinkInspector(config=config)
        self._turbo = TurboEngine(self._paths, config=config)
        self._media = MediaEngine(self._paths, self._components, config=config)

    def _apply_runtime(self, settings: AppSettings) -> None:
        """Point download roots and engines at the given settings."""
        self._paths = apply_folder_overrides(
            self._default_paths,
            video_dir=settings.video_dir,
            music_dir=settings.music_dir,
            files_dir=settings.files_dir,
        )
        self._build_services(
            dataclasses.replace(self._base_config, threads=settings.threads)
        )

    @property
    def settings(self) -> AppSettings:
        """Return the active user settings."""
        return self._settings

    @property
    def default_paths(self) -> AppPaths:
        """Return paths with the Windows default download folders (no user overrides)."""
        return self._default_paths

    def apply_settings(self, settings: AppSettings) -> None:
        """Save settings and apply them to download folders and engines.

        Call only while no download or inspection is running: engines are rebuilt.
        Folders must already have passed settings.validate_download_folder.
        """
        save_settings(self._db, settings)
        if settings != self._settings:
            self._settings = settings
            self._apply_runtime(settings)
            logger.info(
                "Settings applied: threads=%d, custom folders=%s.",
                settings.threads,
                [
                    name
                    for name, folder in (
                        ("video", settings.video_dir),
                        ("music", settings.music_dir),
                        ("files", settings.files_dir),
                    )
                    if folder is not None
                ],
            )

    @property
    def paths(self) -> AppPaths:
        """Return resolved application and Windows Explorer paths."""
        return self._paths

    @property
    def db(self) -> TaskDatabase:
        """Return the persistent SQLite task store."""
        return self._db

    @property
    def config(self) -> CoreConfig:
        """Return the active immutable core configuration."""
        return self._config

    def close(self) -> None:
        """Close persistent database and log file handles cleanly."""
        self._db.close()
        close_logging()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        self.close()

    def inspect_components(self) -> ComponentStatus:
        """Return current availability of FFmpeg, FFprobe, and Deno."""
        return self._components.inspect_status()

    def reinstall_ffmpeg(
        self,
        progress: Callable[[str], None] | None = None,
        monitor: TransferMonitor | None = None,
    ) -> None:
        """Download, verify and install the pinned FFmpeg build into the bin folder."""
        ComponentManager(
            self._paths, config=self._config, progress_callback=progress, monitor=monitor
        ).install_ffmpeg()

    def reinstall_deno(
        self,
        progress: Callable[[str], None] | None = None,
        monitor: TransferMonitor | None = None,
    ) -> None:
        """Download, verify and install the pinned Deno build, then use it from now on."""
        installed = ComponentManager(
            self._paths, config=self._config, progress_callback=progress, monitor=monitor
        ).install_deno()
        configure_js_runtime(installed)

    async def inspect_url(
        self,
        raw_url: str,
        *,
        context: RequestContext | None = None,
        requested_mode: str = "video",
        fetch_media_formats: bool = True,
    ) -> ProbeResult:
        """Probe a single URL before download to populate v13.0 format/quality pickers."""
        return await self._inspector.inspect(
            raw_url,
            context=context,
            requested_mode=requested_mode,
            fetch_media_formats=fetch_media_formats,
        )

    async def download_single(
        self,
        raw_url: str,
        *,
        requested_mode: str = "video",
        quality_label: str = QUALITY_BEST,
        selected_format_id: str | None = None,
        context: RequestContext | None = None,
        controller: DownloadController | None = None,
        progress_callback: ProgressCallback | None = None,
        probe: ProbeResult | None = None,
        item_index: int = 1,
        item_count: int = 1,
        task_id: str | None = None,
    ) -> DownloadTask:
        """Inspect, route, persist, and download a single URL using the appropriate engine.

        Pass task_id of an existing history row to retry/restart it in place: the row is
        reused (no duplicates) and its staging folder, if still present, is resumed.
        """
        active_controller = controller or DownloadController()
        ctx = context or RequestContext(impersonate=self._config.impersonate_profile)
        task = DownloadTask(
            url=raw_url.strip(),
            requested_mode=requested_mode,
            quality_label=quality_label,
            selected_format_id=selected_format_id,
            context=ctx,
            status=TaskStatus.INSPECTING,
        )
        existing = self._db.get_task(task_id) if task_id else None
        if existing is not None:
            _take_over_row(task, existing)
        self._db.upsert_task(task)

        def _emit(snapshot: ProgressSnapshot) -> None:
            if progress_callback is not None:
                progress_callback(snapshot)

        try:
            if active_controller.is_cancelled:
                raise EngineCancelledError(tr("core.cancelled_by_user"))

            if probe is None:
                _emit(
                    ProgressSnapshot(
                        task_id=task.task_id,
                        status=TaskStatus.INSPECTING,
                        message=tr("core.progress.inspecting", index=item_index, count=item_count),
                        percent=0,
                        item_index=item_index,
                        item_count=item_count,
                    )
                )
                probe = await self._check_link(task, active_controller)

            if probe.engine == EngineKind.MEDIA and self._turbo.has_saved_data(task.task_id):
                raise EngineError(tr("core.turbo.page_instead"))
            self._apply_probe(task, probe)

            if probe.engine == EngineKind.MEDIA:
                abandoned = False

                def _media_progress(snapshot: ProgressSnapshot) -> None:
                    if not abandoned:
                        _emit(snapshot)

                try:
                    # yt-dlp cannot be interrupted while it waits for a server, so it gets a
                    # copy of the task and is left to end by itself after Cancel
                    task = await until_cancelled(
                        run_detached(
                            self._media.download_sync,
                            dataclasses.replace(task),
                            probe,
                            active_controller,
                            progress_callback=_media_progress,
                            item_index=item_index,
                            item_count=item_count,
                        ),
                        active_controller,
                        grace_sec=CANCEL_GRACE_SEC,
                    )
                finally:
                    abandoned = True
            else:
                task = await self._download_direct(
                    task,
                    probe,
                    active_controller,
                    progress_callback=progress_callback,
                    item_index=item_index,
                    item_count=item_count,
                )

            self._db.upsert_task(task)
            return task

        except EngineCancelledError:
            task.status = TaskStatus.CANCELLED
            task.error_message = tr("core.operation_cancelled")
            self._db.upsert_task(task)
            return task
        except (InspectionError, SecurityError, EngineError, ComponentError, OSError) as exc:
            if active_controller.is_cancelled:
                task.status = TaskStatus.CANCELLED
                task.error_message = tr("core.operation_cancelled")
                self._db.upsert_task(task)
                return task
            reason = describe_error(exc)
            return self._fail_task(task, raw_url, reason, _emit, item_index, item_count)
        except Exception as exc:
            # Never leave a history row stuck in an active state on an unexpected error
            logger.exception("Unexpected error in task %s", task.task_id)
            return self._fail_task(
                task,
                raw_url,
                tr("core.internal_error", error_type=type(exc).__name__, error=exc),
                _emit,
                item_index,
                item_count,
            )

    async def _check_link(
        self, task: DownloadTask, controller: DownloadController
    ) -> ProbeResult:
        """Ask the server what the link leads to; Cancel does not wait for the answer."""
        return await until_cancelled(
            self._inspector.inspect(
                task.url,
                context=task.context,
                requested_mode=task.requested_mode,
                fetch_media_formats=False,
            ),
            controller,
        )

    def _apply_probe(self, task: DownloadTask, probe: ProbeResult) -> None:
        """Write to the row what the server said about the link."""
        task.final_url = probe.final_url
        task.engine = probe.engine
        task.category = probe.category
        task.filename = probe.filename
        task.site_key = probe.site_key
        task.total_bytes = probe.total_bytes
        task.etag = probe.etag
        task.last_modified = probe.last_modified
        self._db.upsert_task(task)

    async def _download_direct(
        self,
        task: DownloadTask,
        probe: ProbeResult,
        controller: DownloadController,
        *,
        progress_callback: ProgressCallback | None,
        item_index: int,
        item_count: int,
    ) -> DownloadTask:
        """Download a direct file; if it is replaced on the server meanwhile, start over."""
        changes = 0
        while True:
            is_last = changes == _MAX_FILE_CHANGES
            try:
                return await self._turbo.download(
                    task,
                    probe,
                    controller,
                    progress_callback=progress_callback,
                    item_index=item_index,
                    item_count=item_count,
                    in_one_piece=is_last,
                )
            except RemoteFileChangedError:
                if is_last:
                    raise
            changes += 1
            logger.info("The file changed on the server; checking the link again.")
            probe = await self._check_link(task, controller)
            if probe.engine != EngineKind.TURBO:
                raise EngineError(tr("core.turbo.page_instead"))
            self._apply_probe(task, probe)

    def _fail_task(
        self,
        task: DownloadTask,
        raw_url: str,
        reason: str,
        emit: ProgressCallback,
        item_index: int,
        item_count: int,
    ) -> DownloadTask:
        """Persist a FAILED task with a redacted reason and notify the UI."""
        safe_reason = sanitize_log_text(reason)
        task.status = TaskStatus.FAILED
        task.error_message = safe_reason
        self._db.upsert_task(task)
        logger.error(
            "Task %s failed for %s: %s",
            task.task_id,
            sanitize_url_for_log(raw_url),
            safe_reason,
        )
        emit(
            ProgressSnapshot(
                task_id=task.task_id,
                status=TaskStatus.FAILED,
                message=tr("core.progress.error", reason=safe_reason),
                percent=0,
                item_index=item_index,
                item_count=item_count,
            )
        )
        return task

    async def download_batch(
        self,
        urls: list[str],
        *,
        requested_mode: str = "video",
        quality_label: str = QUALITY_BEST,
        selected_format_id: str | None = None,
        context: RequestContext | None = None,
        controller: DownloadController | None = None,
        progress_callback: ProgressCallback | None = None,
    ) -> BatchSummary:
        """Process a mixed list of URLs, routing each link individually to the right engine."""
        active_controller = controller or DownloadController()
        summary = BatchSummary()
        total_items = len(urls)

        for idx, raw_url in enumerate(urls, start=1):
            if active_controller.is_cancelled:
                summary.cancelled = True
                break

            task = await self.download_single(
                raw_url,
                requested_mode=requested_mode,
                quality_label=quality_label,
                selected_format_id=selected_format_id,
                context=context,
                controller=active_controller,
                progress_callback=progress_callback,
                item_index=idx,
                item_count=total_items,
            )

            if task.status == TaskStatus.CANCELLED or active_controller.is_cancelled:
                summary.cancelled = True
                break
            if task.status == TaskStatus.COMPLETED:
                summary.success += 1
                summary.partial += bool(task.error_message)
            elif task.status == TaskStatus.SKIPPED:
                summary.skipped += 1
                summary.partial += bool(task.error_message)
            else:
                summary.failed += 1

        return summary

    def list_history(
        self,
        *,
        status: TaskStatus | None = None,
        category: MediaCategory | None = None,
        limit: int = 200,
    ) -> list[DownloadTask]:
        """Return persisted tasks for Explorer-style tree views."""
        return self._db.list_tasks(status=status, category=category, limit=limit)

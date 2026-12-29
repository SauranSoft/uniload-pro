"""High-level DownloadManager orchestrating inspection, routing, persistence, and engines."""

from __future__ import annotations

import asyncio
import codecs
import dataclasses
import logging
import re
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Final, NamedTuple, Self

from uniload_core.browser_file import BrowserFile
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
from uniload_core.engines.connection import pause_before_next_check, wait_for_internet_async
from uniload_core.error_text import describe_error, error_chain
from uniload_core.i18n import set_language, tr
from uniload_core.inspector import (
    InspectionError,
    LinkInspector,
    WebPageError,
    derive_site_key,
)
from uniload_core.models import (
    BatchSummary,
    DownloadTask,
    EngineKind,
    MediaCategory,
    ProbeResult,
    ProgressSnapshot,
    RequestContext,
    SavedData,
    TaskStatus,
)
from uniload_core.security import (
    SecurityError,
    complete_url,
    sanitize_filename,
    sanitize_log_text,
    sanitize_url_for_log,
)
from uniload_core.settings import AppSettings, load_settings, save_settings
from uniload_core.storage import (
    AppPaths,
    FolderUnavailableError,
    InsufficientDiskSpaceError,
    apply_folder_overrides,
    classify_media_category,
    cleanup_orphaned_staging,
    cleanup_staging_dir,
    close_logging,
    ensure_disk_space,
    folders_with_unfinished_copies,
    get_category_root_dir,
    initialize_app_paths,
    is_disk_full,
    remove_unfinished_copies,
    setup_logging,
    staging_dir_for,
)
from uniload_core.transfer import TransferMonitor
from uniload_core.ytdlp_guard import configure_js_runtime

logger = logging.getLogger(__name__)

# Partial data of failed/cancelled tasks is kept this long so "Скачать заново" can resume
RESUMABLE_STAGING_MAX_AGE_DAYS: Final[int] = 7
# After the file was replaced on the server this many times during one download, the next try
# takes it in one piece, which cannot be mixed from two versions
_MAX_FILE_CHANGES: Final[int] = 2
_LINK_RE: Final[re.Pattern[str]] = re.compile(r"https?://\S+", re.IGNORECASE)
# What a text puts right after a link
_AFTER_LINK: Final[str] = ".,;:!?)]}>\"'»"


class LinkList(NamedTuple):
    """What a text file of links has given."""

    urls: list[str]
    ignored: int  # Lines without a link
    left_out: int  # Links beyond the limit


def load_urls_from_text_file(file_path: Path) -> LinkList:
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
    ignored = 0
    for raw_line in _decode_text(resolved.read_bytes()).splitlines():
        cleaned = raw_line.strip()
        if not cleaned or cleaned.startswith("#"):
            continue
        found = _links_of(cleaned)
        urls += found
        ignored += not found
    left_out = max(0, len(urls) - MAX_IMPORT_URLS)
    return LinkList(urls[:MAX_IMPORT_URLS], ignored, left_out)


def _links_of(line: str) -> list[str]:
    """Return the links of a line, which can also have other text."""
    found = _LINK_RE.findall(line)
    if len(found) == 1 and line.lower().startswith(("http://", "https://")):
        return [line]  # Some links have spaces
    if found:
        return [link.rstrip(_AFTER_LINK) for link in found]
    is_address = "://" in line or complete_url(line) != line
    return [line] if is_address else []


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
    task.url = row.url
    task.created_at = row.created_at
    task.final_url = row.final_url
    task.engine = row.engine
    task.category = row.category
    task.filename = row.filename
    task.site_key = row.site_key
    task.target_path = row.target_path
    task.total_bytes = row.total_bytes
    task.last_modified = row.last_modified
    task.queue_order = row.queue_order
    task.sha256 = row.sha256
    task.page_url, task.page_title = row.page_url, row.page_title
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
        self._last_history: list[DownloadTask] = []
        # Rows that already had their file when they were put into the queue again
        self._had_file: dict[str, DownloadTask] = {}

        self._base_config = config
        self._settings: AppSettings = load_settings(
            self._db,
            AppSettings(threads=config.threads),
        )
        self._apply_runtime(self._settings)
        if self._settings.language is not None:
            set_language(self._settings.language)  # For what is written to the history below

        self._sort_out_unfinished_work()

    def _sort_out_unfinished_work(self) -> None:
        """Keep what can be continued after the last run and delete the rest."""
        finished = {
            folder.name
            for folder in self._staging_folders()
            if self.saved_data(folder.name) is SavedData.FINISHED
            and self._db.get_task(folder.name) is not None
        }
        # Rows left "active" by a crash or forced close can never finish: mark them failed
        # (resumable) so their staging data is not pinned forever, then reclaim the rest.
        waiting = {task.task_id for task in self._db.list_waiting()}
        active = self._db.get_active_task_ids() - waiting
        self._interrupted = active - finished
        interrupted = self._db.reconcile_interrupted_tasks()
        if interrupted:
            logger.info("Marked %d interrupted task(s) as failed/resumable.", interrupted)
        for task in filter(None, map(self._db.get_task, active)):
            if task.engine is EngineKind.TURBO:
                task.downloaded_bytes = self.saved_bytes(task.task_id)
            if task.task_id in finished:
                task.error_message = tr("core.db.move_interrupted")
            self._db.upsert_task(task)
        keep = finished | self._db.get_preserved_staging_ids(
            max_age_days=RESUMABLE_STAGING_MAX_AGE_DAYS
        )
        cleanup_orphaned_staging(self._paths, keep)
        if folders := folders_with_unfinished_copies(self._paths):
            self._in_background(lambda: remove_unfinished_copies(self._paths, folders, keep))

    @staticmethod
    def _in_background(work: Callable[[], None]) -> None:
        """Clean up without making anybody wait; the next start does what was not finished."""
        threading.Thread(target=work, name="uniload-cleanup", daemon=True).start()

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

        A running download keeps its engine; the new folders and threads count from the next.
        Folders must already have passed settings.validate_download_folder. Raises
        sqlite3.Error, and changes nothing, if the settings cannot be saved.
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
        folder: Path | None = None,
        browser_file: BrowserFile | None = None,
    ) -> DownloadTask:
        """Inspect, route, persist, and download a single URL using the appropriate engine.

        Pass task_id of an existing history row to retry/restart it in place: the row is
        reused (no duplicates) and its staging folder, if still present, is resumed. If the
        URL differs from that of the row, it must lead to the file that is partly downloaded.
        A file that is complete and was only not moved is moved now, to `folder` if it is
        given, else to the usual place.
        """
        active_controller = controller or DownloadController()
        ctx = context or RequestContext(impersonate=self._config.impersonate_profile)
        link = complete_url(raw_url.strip())
        task = DownloadTask(
            url=link,
            requested_mode=requested_mode,
            quality_label=quality_label,
            selected_format_id=selected_format_id,
            context=ctx,
            status=TaskStatus.INSPECTING,
        )
        existing = self.get_task(task_id) if task_id else None
        if existing is not None:
            _take_over_row(task, existing)
            if (finished := self._with_file(existing)) is not None:
                self._had_file[existing.task_id] = finished
        # The settings can change meanwhile; they count from the next download
        turbo = self._turbo
        # A row keeps its link until the new one is checked
        is_new_link = task.url != link
        only_move = not is_new_link and self.saved_data(task.task_id) is SavedData.FINISHED
        self._db.upsert_task(task)

        def _emit(snapshot: ProgressSnapshot) -> None:
            if progress_callback is not None:
                progress_callback(snapshot)

        try:
            if active_controller.is_cancelled:
                raise EngineCancelledError(tr("core.cancelled_by_user"))

            if only_move or folder is not None:
                task = await turbo.move_finished(
                    task, active_controller, folder=folder, progress_callback=progress_callback
                )
                self._db.upsert_task(task)
                return task

            if browser_file is None and not is_new_link:
                browser_file = BrowserFile.kept_in(
                    self.staging_dir_of(task.task_id), task.filename, link
                )
            if browser_file is not None:
                task = await turbo.take_from_browser(
                    task,
                    browser_file,
                    active_controller,
                    progress_callback=progress_callback,
                    item_index=item_index,
                    item_count=item_count,
                )
                self._had_file.pop(task.task_id, None)
                self._db.upsert_task(task)
                return task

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
                probe = await self._check_link(
                    link, task, active_controller, _emit, item_index, item_count
                )

            if probe.engine == EngineKind.MEDIA and self._was_file(task):
                raise EngineError(tr("core.turbo.page_instead"))
            if is_new_link:
                await turbo.check_new_link(task, probe, active_controller)
                task.url = link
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
                    turbo,
                    task,
                    probe,
                    active_controller,
                    progress_callback=progress_callback,
                    item_index=item_index,
                    item_count=item_count,
                )

            self._had_file.pop(task.task_id, None)
            self._db.upsert_task(task)
            return task

        except EngineCancelledError:
            return self._cancel_task(task, active_controller)
        except (InspectionError, SecurityError, EngineError, ComponentError, OSError) as exc:
            if active_controller.is_cancelled:
                return self._cancel_task(task, active_controller)
            reason = describe_error(exc)
            task.blocks_queue = self._blocks_queue(exc, task.category)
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
        self,
        link: str,
        task: DownloadTask,
        controller: DownloadController,
        emit: ProgressCallback,
        item_index: int,
        item_count: int,
    ) -> ProbeResult:
        """Ask the server what the link leads to; Cancel does not wait for the answer.

        Waits for the internet, and gives a busy server several chances.
        """

        def tell_offline() -> None:
            text = tr("core.progress.offline")
            emit(
                ProgressSnapshot(
                    task_id=task.task_id,
                    status=TaskStatus.INSPECTING,
                    message=text,
                    downloaded_bytes=task.downloaded_bytes,
                    total_bytes=task.total_bytes,
                    item_index=item_index,
                    item_count=item_count,
                    is_offline=True,
                    notice=text if is_news else None,
                )
            )

        failures, is_news = 0, True
        while True:
            try:
                return await until_cancelled(
                    self._inspector.inspect(
                        link,
                        context=task.context,
                        requested_mode=task.requested_mode,
                        fetch_media_formats=False,
                    ),
                    controller,
                )
            except (InspectionError, SecurityError, OSError) as exc:
                if await wait_for_internet_async(exc, controller, tell_offline):
                    failures, is_news = 0, False
                    continue
                failures += 1
                pause = pause_before_next_check(exc, failures, self._config)
                if pause is None:
                    if isinstance(exc, WebPageError) and self._was_file(task):
                        # It used to be a file: more likely the login page of a network
                        raise EngineError(tr("core.turbo.page_instead")) from exc
                    raise
                logger.info("The check of the link failed, next try in %.0f s: %s", pause, exc)
            await until_cancelled(asyncio.sleep(pause), controller)

    def _was_file(self, task: DownloadTask) -> bool:
        """Tell if the link of a row is known to have led to a file and not to a page."""
        if self.saved_bytes(task.task_id):
            return True
        is_from_browser = task.page_url is not None and bool(task.filename)
        return is_from_browser and task.engine is EngineKind.TURBO

    def describe_browser_file(self, task: DownloadTask, file: BrowserFile) -> None:
        """Write to a waiting row what the browser knows about its file."""
        task.engine = EngineKind.TURBO
        task.final_url = file.address
        task.filename = sanitize_filename(file.name)
        task.category = classify_media_category(task.filename, content_type=file.content_type)
        task.site_key = derive_site_key(file.address)
        task.total_bytes = file.size
        self._db.upsert_task(task)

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
        turbo: TurboEngine,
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
                return await turbo.download(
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
            probe = await self._check_link(
                task.url,
                task,
                controller,
                progress_callback or (lambda _snapshot: None),
                item_index,
                item_count,
            )
            if probe.engine != EngineKind.TURBO:
                raise EngineError(tr("core.turbo.page_instead"))
            self._apply_probe(task, probe)

    def _with_file(self, row: DownloadTask) -> DownloadTask | None:
        """Return a row as it was when it got its file; None if it has none."""
        path = row.target_path
        if path is None or not path.is_file():
            return None
        if row.status in {TaskStatus.COMPLETED, TaskStatus.SKIPPED}:
            return dataclasses.replace(row)
        if (known := self._had_file.get(row.task_id)) is not None:
            return known
        if row.sha256 is None and row.engine is EngineKind.TURBO:
            return None  # Only the place that the file was going to have
        # It was put into the queue again before the last exit
        size = path.stat().st_size
        return dataclasses.replace(
            row,
            status=TaskStatus.COMPLETED,
            error_message=None,
            filename=path.name,
            downloaded_bytes=size,
            total_bytes=size,
        )

    def _cancel_task(
        self, task: DownloadTask, controller: DownloadController
    ) -> DownloadTask:
        """Write that the user has cancelled; a file of an earlier download stays in its row."""
        task.status = TaskStatus.CANCELLED
        task.error_message = tr("core.operation_cancelled")
        finished = self._had_file.get(task.task_id)
        if finished is not None and controller.wipe_on_cancel:
            self._db.upsert_task(finished)
            return task
        if finished is not None:  # The program is closing; the next start goes on
            task.target_path, task.sha256 = finished.target_path, finished.sha256
        self._db.upsert_task(task)
        return task

    def _blocks_queue(self, exc: BaseException, category: MediaCategory) -> bool:
        """Tell if the next downloads would fail for the same reason."""
        chain = list(error_chain(exc))
        if any(isinstance(cause, FolderUnavailableError) for cause in chain):
            return True
        if not any(isinstance(c, InsufficientDiskSpaceError) or is_disk_full(c) for c in chain):
            return False
        # One file can be too large although there is room for others
        try:
            for folder in (
                self._paths.staging_dir, get_category_root_dir(self._paths, category)
            ):
                ensure_disk_space(folder, min_free_mb=self._config.min_disk_space_mb)
        except OSError:
            return True
        return False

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
        if self.saved_data(task.task_id) is SavedData.PART:
            safe_reason = f"{safe_reason.rstrip(' .')}. {tr('core.part_kept')}"
        task.status = TaskStatus.FAILED
        task.error_message = safe_reason
        if (finished := self._had_file.get(task.task_id)) is not None:
            task.target_path, task.sha256 = finished.target_path, finished.sha256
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
            summary.add(task)

        return summary

    # --- The queue --------------------------------------------------------------------------

    def enqueue(
        self,
        urls: list[str],
        *,
        requested_mode: str = "video",
        quality_label: str = QUALITY_BEST,
        selected_format_id: str | None = None,
        context: RequestContext | None = None,
    ) -> list[DownloadTask]:
        """Write new downloads to the history as waiting, before any of them starts."""
        page_url = page_title = None
        if context is not None and context.from_browser:
            page_url, page_title = context.referer or "", context.title
        tasks = [
            DownloadTask(
                url=complete_url(url.strip()),
                requested_mode=requested_mode,
                quality_label=quality_label,
                selected_format_id=selected_format_id,
                page_url=page_url,
                page_title=page_title,
            )
            for url in urls
        ]
        self._db.enqueue(tasks)
        return tasks

    def enqueue_again(self, task_id: str) -> DownloadTask | None:
        """Put a row of the history at the end of the queue; None if there is no such row."""
        task = self.get_task(task_id)
        if task is not None:
            if (finished := self._with_file(task)) is not None:
                self._had_file[task_id] = finished
            if task.status in {TaskStatus.COMPLETED, TaskStatus.SKIPPED}:
                task.downloaded_bytes = 0
            self._db.enqueue([task])
        return task

    def return_to_queue(self, task_ids: list[str]) -> list[DownloadTask]:
        """Let downloads that were stopped half way wait again, in their former places."""
        tasks = [task for task in map(self.get_task, task_ids) if task is not None]
        for task in tasks:
            if task.status in {TaskStatus.COMPLETED, TaskStatus.SKIPPED}:
                task.downloaded_bytes = 0
            task.status = TaskStatus.PENDING
            task.error_message = None
        self._interrupted -= {task.task_id for task in tasks}
        self._db.upsert_tasks(tasks)
        return sorted(tasks, key=lambda task: (task.queue_order or 0, task.created_at))

    def cancel_waiting(self, task_ids: list[str]) -> list[DownloadTask]:
        """Take downloads out of the queue; they stay in the history as cancelled.

        A row that already has a file from an earlier download is finished again.
        """
        found = (self.get_task(task_id) for task_id in task_ids)
        tasks = [task for task in found if task and task.status is TaskStatus.PENDING]
        for task in tasks:
            task.status = TaskStatus.CANCELLED
            task.error_message = tr("core.operation_cancelled")
        tasks = [self._with_file(task) or task for task in tasks]
        self._db.upsert_tasks(tasks)
        return tasks

    def waiting_tasks(self) -> list[DownloadTask]:
        """Return the downloads that wait in the queue, the next one first."""
        try:
            return self._db.list_waiting()
        except sqlite3.Error as exc:
            logger.error("The queue cannot be read: %s", exc)
            return []

    @property
    def interrupted_task_ids(self) -> list[str]:
        """Downloads that were running when the program ended without a normal exit."""
        return sorted(self._interrupted)

    def list_history(
        self,
        *,
        status: TaskStatus | None = None,
        category: MediaCategory | None = None,
        limit: int | None = 200,
    ) -> list[DownloadTask]:
        """Return persisted tasks for Explorer-style tree views; a limit of None means all.

        If the file cannot be read, these are the rows that were returned last.
        """
        try:
            self._last_history = self._db.list_tasks(
                status=status, category=category, limit=limit
            )
        except sqlite3.Error as exc:
            logger.error("The history cannot be read: %s", exc)
        return list(self._last_history)

    def get_task(self, task_id: str) -> DownloadTask | None:
        """Return a row of the history, also if the file cannot be read any more."""
        try:
            return self._db.get_task(task_id)
        except sqlite3.Error as exc:
            logger.error("The history cannot be read: %s", exc)
            return next((task for task in self._last_history if task.task_id == task_id), None)

    def set_paused(self, task_id: str, paused: bool) -> None:
        """Show in the history that a running download waits or goes on."""
        status = TaskStatus.PAUSED if paused else TaskStatus.DOWNLOADING
        try:
            self._db.update_status(task_id, status)
        except sqlite3.Error as exc:
            logger.error("The history cannot be read: %s", exc)

    def saved_data(self, task_id: str) -> SavedData:
        """Tell what is already downloaded for a row that is not finished."""
        return self._turbo.saved_data(task_id)

    def staging_dir_of(self, task_id: str) -> Path:
        """Return the temporary folder of a download."""
        return staging_dir_for(self._paths, task_id)

    def saved_bytes(self, task_id: str | None = None) -> int:
        """Return how much unfinished downloads have on the disk: one of them, or all."""
        task_ids = [task_id] if task_id else [folder.name for folder in self._staging_folders()]
        return sum(self._turbo.saved_bytes(name) for name in task_ids)

    def delete_task(self, task_id: str) -> None:
        """Remove a row from the history together with what is left of its download.

        Raises sqlite3.Error, and removes nothing, if the history cannot be changed.
        """
        self._db.delete_task(task_id)
        self._discard([staging_dir_for(self._paths, task_id)])

    def clear_finished(self) -> int:
        """Remove all rows but the active ones, and what is left of their downloads.

        Raises sqlite3.Error, and removes nothing, if the history cannot be changed.
        """
        removed = self._db.clear_finished()
        active = self._db.get_active_task_ids()
        self._discard([folder for folder in self._staging_folders() if folder.name not in active])
        return removed

    def _staging_folders(self) -> list[Path]:
        try:
            return list(self._paths.staging_dir.iterdir())
        except OSError as exc:
            logger.warning("Temporary files cannot be listed: %s", exc)
            return []

    def _discard(self, folders: list[Path]) -> None:
        paths = self._paths

        def discard() -> None:
            for folder in folders:
                cleanup_staging_dir(paths, folder)

        self._in_background(discard)

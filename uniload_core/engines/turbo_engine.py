"""Multi-threaded anti-DDoS HTTP/HTTPS engine powered by curl_cffi."""

from __future__ import annotations

import asyncio
import errno
import functools
import logging
import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from curl_cffi import CurlECode, CurlHttpVersion
from curl_cffi.curl import CurlError
from curl_cffi.requests import AsyncSession

from uniload_core.browser_file import BrowserFile, BrowserFileState, Wish
from uniload_core.config import (
    DEFAULT_ACCEPT_LANGUAGE,
    DEFAULT_CONFIG,
    LEGACY_SEGMENT_THREADS,
    PERMANENT_HTTP_ERROR_CODES,
    RATE_LIMIT_HTTP_CODES,
    CoreConfig,
)
from uniload_core.engines.base import (
    ConnectionLostError,
    DownloadController,
    EngineCancelledError,
    EngineError,
    ProgressCallback,
    ProgressThrottler,
    RemoteFileChangedError,
)
from uniload_core.engines.cancellation import run_detached, until_cancelled
from uniload_core.engines.connection import parse_retry_after, wait_for_internet_async
from uniload_core.engines.staging import PartFile, PartWriter, StagingFolder
from uniload_core.error_text import describe_error
from uniload_core.file_marks import (
    FileMarks,
    Likeness,
    mime_type,
    parse_content_range,
    parse_http_date,
    parse_server_checksum,
)
from uniload_core.i18n import tr
from uniload_core.models import (
    DownloadTask,
    ProbeResult,
    ProgressSnapshot,
    RequestContext,
    SavedData,
    TaskStatus,
)
from uniload_core.netpin import apply_resolve_pins
from uniload_core.security import (
    InvalidURLError,
    SecurityError,
    SSRFBlockedError,
    compute_file_sha256,
    is_content_encoded,
    prepare_request_target,
    sanitize_log_text,
    sanitize_url_for_log,
    strip_credentials_on_redirect,
    validate_redirect,
    validate_url,
    verify_file_checksum,
)
from uniload_core.site_session import fill_cookie_jar, identity_headers
from uniload_core.storage import (
    AppPaths,
    InsufficientDiskSpaceError,
    cleanup_staging_dir,
    create_staging_dir,
    ensure_disk_space,
    ensure_folder_writable,
    is_disk_full,
    is_same_volume,
    prepare_target_directory,
    promote_staging_file,
    resolve_unique_target_path,
    retry_while_busy,
    staging_dir_for,
)
from uniload_core.system_proxy import as_curl_proxies, proxy_for

logger = logging.getLogger(__name__)

# What a server answers if an address was good only once or for a short time
_EXPIRED_STATUSES: Final[frozenset[int]] = frozenset({401, 403, 404, 410})
_REDIRECT_STATUSES: Final[frozenset[int]] = frozenset({301, 302, 303, 307, 308})
# Unknown-size streams re-check free disk space after every this many bytes
_DISK_RECHECK_BYTES: Final[int] = 64 * 1024 * 1024
# A connection that brought less than this before it broke counts as a failed attempt
_MIN_PROGRESS_BYTES: Final[int] = 64 * 1024
# How much of the saved data is compared with what a new link gives, at two places
_SAMPLE_BYTES: Final[int] = 64 * 1024
# Replies in a row about another version of the file before it is believed: behind one address
# there can be several servers, and the next connection may reach the right one again
_MAX_STRANGE_REPLIES: Final[int] = 3
# How often the window hears of a download that brings no data
_SILENCE_REPORT_SEC: Final[float] = 1.0
_BROWSER_LOOK_SEC: Final[float] = 0.2
_BROWSER_STOP_SEC: Final[float] = 3.0


class _RangeRejectedError(EngineError):
    """The server sent the whole file, or a wrong piece, instead of the requested one."""


class _PermanentHTTPError(EngineError):
    """Internal signal for non-retryable HTTP client errors (400/401/403/404/410/451)."""


class _BadDataError(EngineError):
    """The downloaded data itself is wrong, so it must not be kept for another attempt."""


class _RateLimitedError(EngineError):
    """Internal exception carrying HTTP status and Retry-After seconds."""

    def __init__(self, status_code: int, retry_after: float) -> None:
        super().__init__(f"Rate limited with HTTP {status_code}")
        self.status_code = status_code
        self.retry_after = retry_after


class _RetryBudget:
    """Counts failed attempts in a row; one that moved the file forward starts a new count.

    Progress is measured against the best size so far, so a server that breaks off at the
    same place every time cannot keep the download going forever.
    """

    def __init__(self, limit: int, start_size: int = 0) -> None:
        self._limit = limit
        self._best_size = start_size
        self.failures = 0

    def register_failure(self, size: int) -> bool:
        """Record a failure with this many bytes on disk; False if no attempts are left."""
        if size >= self._best_size + _MIN_PROGRESS_BYTES:
            self.failures = 0
        self._best_size = max(self._best_size, size)
        self.failures += 1
        return self.failures < self._limit


class _Patience:
    """Decides after a failed attempt whether to try again and how long to wait first."""

    def __init__(self, config: CoreConfig, size: int, *, max_refusals: int | None = None) -> None:
        self._config = config
        self._budget = _RetryBudget(config.max_retries, size)
        self._size = size
        # How often in a row the server may refuse to continue the file before that is final.
        # The break before the first refusal has already used up one attempt.
        self._max_refusals = max_refusals or max(1, config.max_retries - 1)
        self._refusals = 0
        self._strange_replies = 0

    def start_over(self, size: int) -> None:
        """Forget the failures: it was the internet that was missing."""
        self._budget = _RetryBudget(self._config.max_retries, size)

    def delay_after(self, exc: Exception, size: int) -> float:
        """Return the pause before the next attempt, or raise the error that ends them."""
        if isinstance(exc, (_PermanentHTTPError, _BadDataError, InsufficientDiskSpaceError)):
            raise exc
        if is_disk_full(exc):
            raise InsufficientDiskSpaceError(tr("core.disk.full")) from exc
        if size != self._size:
            self._refusals = self._strange_replies = 0
            self._size = size

        if isinstance(exc, RemoteFileChangedError):
            self._strange_replies += 1
            if exc.other_size or self._strange_replies >= _MAX_STRANGE_REPLIES:
                raise exc
            return min(1.0, self._config.base_retry_delay_sec)

        attempts_left = self._budget.register_failure(size)
        if isinstance(exc, _RangeRejectedError):
            self._refusals += 1
            if self._refusals >= self._max_refusals:
                raise exc
        if not attempts_left:
            if isinstance(exc, _RateLimitedError):
                reason = tr("core.turbo.requests_limited", status=exc.status_code)
            else:
                reason = tr("core.turbo.download_error", error=describe_error(exc))
            raise EngineError(reason) from exc

        logger.warning("Attempt %d failed: %s", self._budget.failures, exc)
        if isinstance(exc, _RateLimitedError):
            return exc.retry_after
        return min(
            self._config.base_retry_delay_sec * (2 ** (self._budget.failures - 1)),
            self._config.max_retry_delay_sec,
        )


@dataclass(slots=True)
class _AdaptiveLimiter:
    """Dynamically steps down concurrency when servers signal rate limiting (429/503)."""

    max_workers: int
    current_limit: int
    active_workers: int
    condition: asyncio.Condition

    @classmethod
    def create(cls, max_workers: int) -> _AdaptiveLimiter:
        clamped = max(1, max_workers)
        return cls(
            max_workers=clamped,
            current_limit=clamped,
            active_workers=0,
            condition=asyncio.Condition(),
        )

    async def acquire(self) -> None:
        async with self.condition:
            while self.active_workers >= self.current_limit:
                await self.condition.wait()
            self.active_workers += 1

    async def release(self) -> None:
        async with self.condition:
            self.active_workers = max(0, self.active_workers - 1)
            self.condition.notify_all()

    async def reduce_concurrency(self) -> int:
        async with self.condition:
            if self.current_limit > 1:
                self.current_limit = max(1, self.current_limit // 2)
                logger.info(
                    "Adaptive anti-DDoS step-down: active thread cap -> %d",
                    self.current_limit,
                )
            return self.current_limit


def _build_session_headers(context: RequestContext) -> dict[str, str | None]:
    """Build consistent browser headers shared by all segments in one task."""
    headers: dict[str, str | None] = {
        "Accept": "*/*",
        "Accept-Language": DEFAULT_ACCEPT_LANGUAGE,
        **identity_headers(context),
    }
    if context.referer:
        headers["Referer"] = context.referer
    for key, value in context.headers.items():
        if key.lower() not in {"range", "accept-encoding"}:
            headers[key] = value
    # The file exactly as stored: sizes and ranges of a compressed reply describe other bytes
    headers["Accept-Encoding"] = "identity"
    return headers


def _build_existing_file_verifier(probe: ProbeResult) -> Callable[[Path], bool]:
    """Return a callback deciding if an existing same-size file is really this download.

    Same name + same size alone is not proof (e.g. a new build of setup.exe). Use the
    server checksum when available, otherwise Last-Modified vs. the local mtime.
    """

    def _verify(existing: Path) -> bool:
        try:
            if probe.server_checksum_algo and probe.server_checksum_value:
                return verify_file_checksum(
                    existing,
                    probe.server_checksum_value,
                    probe.server_checksum_algo,
                )
            remote_ts = parse_http_date(probe.last_modified)
            if remote_ts is not None:
                return existing.stat().st_mtime >= remote_ts - 1.0
        except (OSError, SecurityError):
            return False
        return False

    return _verify


def _verify_and_hash_sync(
    staged_file: Path,
    *,
    expected_size: int | None,
    server_algo: str | None,
    server_digest: str | None,
) -> str:
    """Verify final file size and optional server digest, then return local SHA-256."""
    actual_size = staged_file.stat().st_size
    if expected_size is not None and expected_size > 0 and actual_size != expected_size:
        raise _BadDataError(
            tr("core.turbo.size_mismatch", actual=actual_size, expected=expected_size)
        )
    if (
        server_algo
        and server_digest
        and not verify_file_checksum(staged_file, server_digest, server_algo)
    ):
        raise _BadDataError(
            tr("core.turbo.checksum_mismatch", algo=server_algo.upper())
        )
    return compute_file_sha256(staged_file)


@dataclass(frozen=True, slots=True)
class _Segment:
    """A piece of the file with its own connection."""

    index: int
    start: int
    end: int  # The last byte, inclusive
    part: PartFile

    @property
    def length(self) -> int:
        return self.end - self.start + 1


@dataclass(slots=True)
class _Job:
    """What the steps of one download share."""

    task: DownloadTask
    url: str
    marks: FileMarks
    staging: StagingFolder
    controller: DownloadController
    throttler: ProgressThrottler
    item_index: int = 1
    item_count: int = 1
    supports_ranges: bool = False
    source_url: str | None = None  # The link itself, if it leads to `url` by redirects
    is_unverified: bool = False  # Nothing tells whether the file came to its end
    in_one_piece: bool = False
    checksum: tuple[str | None, str | None] = (None, None)
    received: tuple[int, int] = (0, 1)  # Bytes and connections in the last report
    offline_connections: int = 0  # How many wait for the internet
    has_told_offline: bool = False

    def emit(
        self, status: TaskStatus, message: str, *, force: bool = True, **details: Any
    ) -> None:
        """Send a progress message about this download."""
        self.throttler.emit(
            ProgressSnapshot(
                task_id=self.task.task_id,
                status=status,
                message=message,
                item_index=self.item_index,
                item_count=self.item_count,
                **details,
            ),
            force=force,
        )

    def report(self, downloaded: int, threads: int) -> None:
        """Show the progress; the throttler keeps it from coming too often."""
        if downloaded != self.received[0] and not self.offline_connections:
            self.has_told_offline = False
        self.received = (downloaded, threads)
        self.task.downloaded_bytes = downloaded
        percent, speed_bps, eta_sec = self.throttler.compute_metrics(downloaded, self.marks.size)
        self.emit(
            TaskStatus.DOWNLOADING,
            f"[{self.item_index}/{self.item_count}] {_short_name(self.task, 28)}",
            force=False,
            percent=percent,
            downloaded_bytes=downloaded,
            total_bytes=self.marks.size,
            speed_bps=speed_bps,
            eta_seconds=eta_sec,
            active_threads=threads,
        )

    def show_offline(self) -> None:
        """Show that the download waits for the internet; the user hears it once."""
        text = tr("core.progress.offline")
        downloaded, _threads = self.received
        size = self.marks.size
        self.emit(
            TaskStatus.DOWNLOADING,
            text,
            percent=min(100, downloaded * 100 // size) if size else 0,
            downloaded_bytes=downloaded,
            total_bytes=size,
            is_offline=True,
            notice=None if self.has_told_offline else text,
        )
        self.has_told_offline = True

    async def report_silence(self) -> None:
        """Keep the speed on the screen true while no data comes."""
        while True:
            await asyncio.sleep(_SILENCE_REPORT_SEC)
            if self.controller.is_paused:
                continue
            if self.offline_connections:
                self.show_offline()
            else:
                self.report(*self.received)

    async def wait_for_internet(self, exc: Exception) -> bool:
        """After a break, wait if the computer is offline; True if the failure does not count."""
        loop = asyncio.get_running_loop()
        is_waiting = False

        def start() -> None:
            nonlocal is_waiting
            is_waiting = True
            self.offline_connections += 1
            self.show_offline()

        def tell() -> None:
            loop.call_soon_threadsafe(start)

        try:
            return await wait_for_internet_async(exc, self.controller, tell)
        finally:
            self.offline_connections -= is_waiting


def _ended_early(exc: Exception) -> bool:
    """Tell if the reply came to its end before the announced size."""
    return isinstance(exc, ConnectionLostError) or (
        isinstance(exc, CurlError) and exc.code == CurlECode.PARTIAL_FILE
    )


def _short_name(task: DownloadTask, limit: int) -> str:
    name = task.filename
    return name if len(name) <= limit else f"{name[: limit - 3]}..."


def _marks_of(probe: ProbeResult) -> FileMarks:
    """Return the marks of the file that was seen when the link was checked."""
    return FileMarks(
        size=probe.total_bytes,
        etag=probe.etag,
        modified=probe.last_modified,
        mime=mime_type(probe.content_type),
    )


def _expect_piece(job: _Job, first: int, status: int, headers: Mapping[str, Any]) -> None:
    """Make sure that a reply continues the file whose beginning is saved, exactly from here."""
    seen = FileMarks.of_reply(status, headers)
    likeness = job.marks.compare(seen)
    if likeness is Likeness.PAGE:
        raise EngineError(tr("core.turbo.page_instead"))
    # The marks of a compressed reply are those of the compressed data
    is_encoded = is_content_encoded(headers.get("content-encoding"))
    if likeness is Likeness.CHANGED and not is_encoded:
        raise RemoteFileChangedError(
            tr("core.turbo.file_changed"),
            other_size=seen.size is not None and seen.size != job.marks.size,
        )
    content_range = parse_content_range(headers.get("content-range"))
    is_right_piece = content_range is not None and content_range.first == first
    if status != 206 or is_encoded or not is_right_piece:
        raise _RangeRejectedError(tr("core.turbo.range_ignored"))


def _accept_whole_file(job: _Job, status: int, headers: Mapping[str, Any]) -> None:
    """Look at a reply that starts from the beginning of the file.

    Nothing saved is mixed with it, so a new version is welcome: from now on its marks are
    the ones that count.
    """
    if status != 200:
        raise EngineError(tr("core.turbo.unexpected_status", status=status))
    seen = FileMarks.of_reply(status, headers)
    likeness = job.marks.compare(seen)
    if likeness is Likeness.PAGE:
        raise EngineError(tr("core.turbo.page_instead"))
    if is_content_encoded(headers.get("content-encoding")):
        # curl hands over the unpacked file, whose size nobody has told
        job.supports_ranges = False
    elif likeness is Likeness.SAME:
        return
    else:
        logger.info("The file differs from the one seen when the link was checked.")
    job.marks = seen
    job.checksum = parse_server_checksum(headers)
    job.task.total_bytes = seen.size
    job.task.etag = seen.etag
    job.task.last_modified = seen.modified
    job.staging.save_marks(seen, can_resume=job.supports_ranges)


class TurboEngine:
    """Multi-connection HTTP/HTTPS downloader that keeps every byte it can trust."""

    def __init__(
        self,
        paths: AppPaths,
        config: CoreConfig = DEFAULT_CONFIG,
    ) -> None:
        self._paths = paths
        self._config = config

    async def download(
        self,
        task: DownloadTask,
        probe: ProbeResult,
        controller: DownloadController,
        *,
        progress_callback: ProgressCallback | None = None,
        item_index: int = 1,
        item_count: int = 1,
        in_one_piece: bool = False,
    ) -> DownloadTask:
        """Download a direct file into staging, verify integrity, and promote atomically.

        Raises RemoteFileChangedError if the file was replaced on the server meanwhile; the
        next call, with a new check of the link, starts over. in_one_piece never puts a file
        together from several replies, which helps if the server keeps mixing two versions.
        """
        throttler = ProgressThrottler(
            progress_callback,
            controller,
            min_interval_sec=self._config.progress_throttle_sec,
        )
        throttler.reset_clock()

        target_dir = prepare_target_directory(self._paths, probe.category, probe.site_key)
        target_path, already_complete = resolve_unique_target_path(
            target_dir,
            probe.filename,
            expected_size=probe.total_bytes,
            verify_existing=_build_existing_file_verifier(probe),
        )

        task.final_url = probe.final_url
        task.category = probe.category
        task.site_key = probe.site_key
        task.filename = target_path.name
        task.target_path = target_path
        task.total_bytes = probe.total_bytes
        task.etag = probe.etag
        task.last_modified = probe.last_modified

        if already_complete:
            cleanup_staging_dir(self._paths, staging_dir_for(self._paths, task.task_id))
            task.status = TaskStatus.SKIPPED
            task.downloaded_bytes = probe.total_bytes or target_path.stat().st_size
            throttler.emit(
                ProgressSnapshot(
                    task_id=task.task_id,
                    status=TaskStatus.SKIPPED,
                    message=tr("core.turbo.already_exists", name=target_path.name),
                    percent=100,
                    downloaded_bytes=task.downloaded_bytes,
                    total_bytes=task.total_bytes,
                    item_index=item_index,
                    item_count=item_count,
                ),
                force=True,
            )
            return task

        job = _Job(
            task=task,
            url=probe.final_url,
            marks=_marks_of(probe),
            staging=StagingFolder(create_staging_dir(self._paths, task.task_id)),
            controller=controller,
            throttler=throttler,
            item_index=item_index,
            item_count=item_count,
            supports_ranges=probe.supports_ranges and not in_one_piece,
            source_url=probe.source_url if probe.source_url != probe.final_url else None,
            in_one_piece=in_one_piece,
            checksum=(probe.server_checksum_algo, probe.server_checksum_value),
        )
        return await self._supervise(
            job, self._download(job, target_path, single=probe.requires_single_thread)
        )

    async def _download(self, job: _Job, target_path: Path, *, single: bool) -> DownloadTask:
        """The steps of a download, one after another."""
        task = job.task
        self._review_saved_data(job)
        segments = self._plan_segments(job, single=single)
        self._check_disk_space(job, segments, target_path.parent)

        size = job.marks.size
        threads = min(self._config.threads, max(1, len(segments)))
        size_label = f" ({size / (1024 * 1024):.1f} MB)" if size else ""
        mode_label = (
            tr("core.turbo.mode_multi", threads=threads)
            if threads > 1
            else tr("core.turbo.mode_single")
        )
        task.status = TaskStatus.DOWNLOADING
        job.emit(
            TaskStatus.DOWNLOADING,
            f"[{job.item_index}/{job.item_count}] "
            f"{_short_name(task, 32)}{size_label} - {mode_label}",
            total_bytes=size,
            active_threads=threads,
        )

        ticker = asyncio.create_task(job.report_silence())
        try:
            await until_cancelled(self._fetch(job, segments), job.controller)
        finally:
            ticker.cancel()
        if job.controller.is_cancelled:
            raise EngineCancelledError(tr("core.cancelled_by_user"))

        payload = job.staging.payload
        task.status = TaskStatus.ASSEMBLING
        job.emit(
            TaskStatus.ASSEMBLING,
            tr("core.turbo.verifying", name=_short_name(task, 32)),
            percent=100,
            downloaded_bytes=payload.size,
            total_bytes=job.marks.size or payload.size,
        )
        await asyncio.to_thread(payload.settle)
        algo, checksum = job.checksum
        check = functools.partial(
            _verify_and_hash_sync,
            payload.path,
            expected_size=job.marks.size,
            server_algo=algo,
            server_digest=checksum,
        )
        digest = await asyncio.to_thread(retry_while_busy, check)
        if job.controller.is_cancelled:
            raise EngineCancelledError(tr("core.cancelled_by_user"))
        try:
            await asyncio.to_thread(job.staging.mark_ready, digest)
        except OSError as exc:
            logger.warning("Could not note that the file is complete: %s", exc)
        return await self._deliver(job, target_path, digest)

    # --- What earlier attempts have left ------------------------------------------------

    def _staging_of(self, task_id: str) -> StagingFolder:
        return StagingFolder(staging_dir_for(self._paths, task_id))

    def saved_data(self, task_id: str) -> SavedData:
        """Tell what is already downloaded for a task."""
        staging = self._staging_of(task_id)
        if staging.ready_digest() is not None:
            return SavedData.FINISHED
        marks = staging.load_marks()
        if marks is None or marks.size is None or not staging.could_resume():
            return SavedData.NONE
        return SavedData.PART if staging.saved_bytes() else SavedData.NONE

    def saved_bytes(self, task_id: str) -> int:
        """Return with how many bytes of its file a task can go on."""
        return self._staging_of(task_id).saved_bytes()

    async def check_new_link(
        self, task: DownloadTask, probe: ProbeResult, controller: DownloadController
    ) -> None:
        """Make sure that another link leads to the file whose part is already downloaded.

        Raises EngineError if it does not. Another server may describe the same file by other
        marks, so pieces of the saved data are compared with what it has in their place.
        """
        staging, seen = self._staging_of(task.task_id), _marks_of(probe)
        saved = staging.load_marks()
        if saved is None or saved.size is None or not staging.saved_bytes():
            return  # There is nothing to continue
        if seen.size is None or not probe.supports_ranges:
            raise EngineError(tr("core.turbo.link_cannot_resume"))
        if seen.size != saved.size:
            raise EngineError(tr("core.turbo.other_file"))
        job = _Job(
            task=task,
            url=probe.final_url,
            marks=seen,
            staging=staging,
            controller=controller,
            throttler=ProgressThrottler(None, controller),
        )
        try:
            is_same = await until_cancelled(self._has_same_data(job), controller)
        except RemoteFileChangedError as exc:
            raise EngineError(tr("core.turbo.other_file")) from exc
        except _RangeRejectedError as exc:
            raise EngineError(tr("core.turbo.link_cannot_resume")) from exc
        if not is_same:
            raise EngineError(tr("core.turbo.other_file"))
        staging.save_marks(seen, can_resume=True)

    async def _has_same_data(self, job: _Job) -> bool:
        """Ask the server for the pieces that are saved and compare the bytes."""
        async with self._open_session(job) as session:
            for first, saved in await asyncio.to_thread(self._samples, job):
                byte_range = f"{first}-{first + len(saved) - 1}"
                received = bytearray()
                async with self._request(session, job, byte_range) as (status, resp):
                    _expect_piece(job, first, status, resp.headers)
                    async for chunk in resp.aiter_content():
                        received += chunk
                        if len(received) > len(saved):
                            break
                if len(received) < len(saved):
                    raise ConnectionLostError(tr("net.dropped"))
                if received != saved:
                    return False
        return True

    def _samples(self, job: _Job) -> list[tuple[int, bytes]]:
        """Read the beginning and the end of the saved data, with their places in the file."""
        pieces = [(0, job.staging.payload)]
        total = job.marks.size or 0
        count = job.staging.saved_layout(self._segments_before_14(total))
        if count is not None:
            pieces += [(total // count * i, job.staging.part(i)) for i in range(count)]
        filled = [(start, part) for start, part in pieces if part.confirmed_size]
        if not filled:
            return []
        start, part = filled[0]
        samples = {start: part.read(0, min(_SAMPLE_BYTES, part.confirmed_size))}
        start, part = max(filled, key=lambda piece: piece[1].confirmed_size)
        length = min(_SAMPLE_BYTES, part.confirmed_size)
        first = part.confirmed_size - length
        samples[start + first] = part.read(first, length)
        return list(samples.items())

    def _segments_before_14(self, total: int) -> int:
        """Return into how many segments versions before 14.0 cut a file of this size."""
        return min(LEGACY_SEGMENT_THREADS, self._most_segments(total))

    def _most_segments(self, total: int) -> int:
        return max(1, total // self._config.min_split_size_bytes)

    # --- A file that the browser downloads -----------------------------------------------

    async def take_from_browser(
        self,
        task: DownloadTask,
        file: BrowserFile,
        controller: DownloadController,
        *,
        progress_callback: ProgressCallback | None = None,
        item_index: int = 1,
        item_count: int = 1,
    ) -> DownloadTask:
        """Wait for the browser to bring a file, then check it and put it into its folder."""
        await self._refuse_home_network(file)
        job = _Job(
            task=task,
            url=file.address,
            marks=FileMarks(size=file.size, mime=mime_type(file.content_type)),
            staging=self._staging_of(task.task_id),
            controller=controller,
            throttler=ProgressThrottler(
                progress_callback, controller, min_interval_sec=self._config.progress_throttle_sec
            ),
            item_index=item_index,
            item_count=item_count,
        )
        job.throttler.reset_clock()
        task.status = TaskStatus.DOWNLOADING
        return await self._supervise(job, self._take(job, file))

    async def _refuse_home_network(self, file: BrowserFile) -> None:
        """Hold the browser to the rule that every link of the program obeys."""
        if self._config.allow_private_ips:
            return
        proxy = await run_detached(proxy_for, file.address)
        try:
            await run_detached(validate_url, file.address, via_proxy=proxy is not None)
        except SSRFBlockedError:
            await self._stop_browser(file)
            if file.path is not None:
                with suppress(OSError):
                    file.path.unlink(missing_ok=True)
            raise
        except InvalidURLError as exc:  # No network now: the browser already has the file
            logger.info("The address of the file was not checked: %s", exc)

    @staticmethod
    async def _stop_browser(file: BrowserFile) -> None:
        """Stop the browser; until then it holds the file, which could not be deleted."""
        file.wish = Wish.CANCEL
        until = time.monotonic() + _BROWSER_STOP_SEC
        while file.is_active and time.monotonic() < until:
            await asyncio.sleep(_BROWSER_LOOK_SEC)

    async def _take(self, job: _Job, file: BrowserFile) -> DownloadTask:
        controller, task = job.controller, job.task
        while file.is_active:
            if controller.is_cancelled:
                await self._stop_browser(file)
                raise EngineCancelledError(tr("core.cancelled_by_user"))
            file.wish = Wish.PAUSE if controller.is_paused else Wish.GO_ON
            if file.state is BrowserFileState.WAITS and not controller.is_paused:
                job.show_offline()
            elif not controller.is_paused:
                job.report(file.received, 1)
            await asyncio.sleep(_BROWSER_LOOK_SEC)
        if controller.is_cancelled:
            raise EngineCancelledError(tr("core.cancelled_by_user"))
        if file.is_disk_full:
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        if file.state is BrowserFileState.FAILED or file.path is None:
            raise EngineError(tr("core.turbo.browser_failed"))
        payload, source = job.staging.payload, PartFile(file.path)
        if not source.size:
            raise EngineError(tr("core.turbo.browser_failed"))
        task.status = TaskStatus.ASSEMBLING
        job.emit(
            TaskStatus.ASSEMBLING,
            tr("core.turbo.verifying", name=_short_name(task, 32)),
            percent=100,
            downloaded_bytes=source.size,
            total_bytes=source.size,
        )
        # The browser has compared the size with the reply
        digest = await asyncio.to_thread(
            retry_while_busy, functools.partial(compute_file_sha256, source.path)
        )
        if controller.is_cancelled:
            raise EngineCancelledError(tr("core.cancelled_by_user"))
        await asyncio.to_thread(payload.delete)
        await asyncio.to_thread(source.become, payload)
        await asyncio.to_thread(job.staging.mark_ready, digest)
        target_dir = prepare_target_directory(self._paths, task.category, task.site_key)
        if not is_same_volume(job.staging.path, target_dir):
            ensure_disk_space(target_dir, payload.size)
        target_path, _ = resolve_unique_target_path(target_dir, task.filename)
        return await self._deliver(job, target_path, digest)

    # --- The end of a download ----------------------------------------------------------

    async def move_finished(
        self,
        task: DownloadTask,
        controller: DownloadController,
        *,
        folder: Path | None = None,
        progress_callback: ProgressCallback | None = None,
    ) -> DownloadTask:
        """Put a finished file into its folder, or into another one, without the network."""
        job = _Job(
            task=task,
            url=task.final_url or task.url,
            marks=FileMarks(modified=task.last_modified),
            staging=self._staging_of(task.task_id),
            controller=controller,
            throttler=ProgressThrottler(progress_callback, controller),
        )

        async def move() -> DownloadTask:
            digest = job.staging.ready_digest()
            if digest is None:
                raise EngineError(tr("storage.error.part_missing", name=task.filename))
            if folder is None:
                target_dir = prepare_target_directory(self._paths, task.category, task.site_key)
            else:
                target_dir = folder
                ensure_folder_writable(folder)
            size = job.staging.payload.size
            if not is_same_volume(job.staging.path, target_dir):
                ensure_disk_space(target_dir, size)
            task.status = TaskStatus.ASSEMBLING
            job.emit(
                TaskStatus.ASSEMBLING,
                tr("core.turbo.moving", name=_short_name(task, 32)),
                percent=100,
                downloaded_bytes=size,
                total_bytes=size,
            )
            target_path, _ = resolve_unique_target_path(target_dir, task.filename)
            return await self._deliver(job, target_path, digest)

        return await self._supervise(job, move(), keep_after_cancel=True)

    async def _deliver(self, job: _Job, target_path: Path, digest: str) -> DownloadTask:
        """Move the checked file to its folder and describe the result in the task."""
        task = job.task
        loop = asyncio.get_running_loop()

        def tell_about_waiting() -> None:
            text = tr("core.turbo.file_busy", name=_short_name(task, 32))
            loop.call_soon_threadsafe(
                functools.partial(
                    job.emit, TaskStatus.ASSEMBLING, text, percent=100, notice=text
                )
            )

        final_location = await asyncio.to_thread(
            promote_staging_file,
            job.staging.payload.path,
            target_path,
            job.url,
            referrer_url=task.context.referer,
            on_wait=tell_about_waiting,
            check=job.controller.wait_if_paused_sync,
        )
        remote_mtime = parse_http_date(job.marks.modified)
        if remote_mtime is not None:
            # Mirror server Last-Modified so a later re-download can recognise the file
            try:
                os.utime(final_location, (time.time(), remote_mtime))
            except OSError as exc:
                logger.debug("Could not set file mtime for %s: %s", final_location.name, exc)

        task.filename = final_location.name
        task.target_path = final_location
        task.sha256 = digest
        task.downloaded_bytes = final_location.stat().st_size
        task.total_bytes = task.downloaded_bytes
        task.status = TaskStatus.COMPLETED
        task.error_message = tr("core.turbo.size_unknown") if job.is_unverified else None
        job.emit(
            TaskStatus.COMPLETED,
            tr("core.downloaded", name=final_location.name),
            percent=100,
            downloaded_bytes=task.downloaded_bytes,
            total_bytes=task.total_bytes,
        )
        return task

    async def _supervise(
        self, job: _Job, work: Awaitable[DownloadTask], *, keep_after_cancel: bool = False
    ) -> DownloadTask:
        """Await the work and leave the task and the temporary folder in order after it.

        What is downloaded stays for another attempt after any failure, unless the data itself
        is wrong.
        """
        task = job.task
        task.staging_dir = job.staging.path
        keep = True
        try:
            result = await work
            keep = False
            return result
        except RemoteFileChangedError:
            raise
        except EngineCancelledError:
            task.status = TaskStatus.CANCELLED
            task.error_message = tr("core.operation_cancelled")
            keep = keep_after_cancel or not job.controller.wipe_on_cancel
            raise
        except (EngineError, SecurityError, OSError) as exc:
            task.status = TaskStatus.FAILED
            task.error_message = sanitize_log_text(describe_error(exc))
            keep = not isinstance(exc, _BadDataError)
            logger.error(
                "TurboEngine failed for %s: %s",
                sanitize_url_for_log(task.url),
                exc,
            )
            raise EngineError(describe_error(exc)) from exc
        finally:
            if not keep:
                cleanup_staging_dir(self._paths, job.staging.path)
                task.staging_dir = None

    # --- Before the download ------------------------------------------------------------

    def _review_saved_data(self, job: _Job) -> None:
        """Keep what an earlier attempt left if it belongs to the same file."""
        staging = job.staging
        saved = staging.load_marks()
        if saved is None:
            staging.clear()  # Nobody knows which file the data belongs to
        else:
            likeness = saved.compare(job.marks)
            if likeness is Likeness.PAGE and (saved.mime or saved.size):
                raise EngineError(tr("core.turbo.page_instead"))
            if not staging.saved_bytes():
                pass
            elif saved.size is None or job.in_one_piece:
                staging.clear()  # Nobody can continue a file of unknown size
            elif likeness is not Likeness.SAME:
                logger.info("The file on the server has changed; starting from zero.")
                staging.clear()
                text = tr("core.turbo.file_changed")
                job.emit(TaskStatus.DOWNLOADING, text, notice=text)
            elif job.marks.size is None:
                logger.info("The server no longer tells the size; starting from zero.")
                staging.clear()
            elif staging.could_resume():
                # One reply without support for parts does not mean that it is gone
                job.supports_ranges = True
        staging.save_marks(job.marks, can_resume=job.supports_ranges)

    def _plan_segments(self, job: _Job, *, single: bool) -> list[_Segment]:
        """Cut the missing data into segments; an empty list means one stream."""
        staging, total = job.staging, job.marks.size
        count = 1
        if total is not None and job.supports_ranges:
            saved_count = staging.saved_layout(self._segments_before_14(total))
            if saved_count is not None:
                # Finished pieces are worth more than the thread count chosen now
                count = saved_count
                if not staging.payload.has_record:
                    staging.payload.delete()  # Unfinished work of a version before 15.2.1
            elif not single:
                count = min(self._config.threads, self._most_segments(total))

        ready = staging.payload.restore(total)
        if total is None or ready == total or not 1 < count <= total:
            staging.drop_parts()
            return []

        staging.use_layout(count)
        chunk = total // count
        # The payload always ends where a segment does, except after a single stream
        joined = min(ready // chunk, count - 1) * chunk
        if joined < ready:
            staging.payload.cut(joined)
        segments: list[_Segment] = []
        for index in range(count):
            start = index * chunk
            end = total - 1 if index == count - 1 else start + chunk - 1
            part = staging.part(index)
            if end < joined:
                part.delete()
                continue
            part.restore(end - start + 1)
            segments.append(_Segment(index, start, end, part))
        return segments

    def _check_disk_space(self, job: _Job, segments: list[_Segment], target_dir: Path) -> None:
        """Make sure that the rest of the file fits, counting what is already downloaded."""
        total, floor_mb = job.marks.size, self._config.min_disk_space_mb
        missing: int | None = None
        if total is not None:
            # While parts are being joined, one of them is on the disk twice
            missing = max(0, total - job.staging.saved_bytes())
            missing += max((segment.length for segment in segments), default=0)
        if missing != 0:
            ensure_disk_space(job.staging.path, missing, min_free_mb=floor_mb)
        if not is_same_volume(job.staging.path, target_dir):
            ensure_disk_space(target_dir, total, min_free_mb=floor_mb)

    # --- Requests -----------------------------------------------------------------------

    async def _prepare_request(self, session: AsyncSession, url: str, proxy: str | None) -> str:
        """Validate a URL against SSRF and pin the session's DNS to the verified addresses.

        DNS work runs in a worker thread so it never blocks the event loop. With a proxy
        the proxy performs name resolution, so the URL is only checked, not pinned.
        """
        validated, pins = await run_detached(
            prepare_request_target,
            url,
            allow_private_ips=self._config.allow_private_ips,
            via_proxy=proxy is not None,
        )
        apply_resolve_pins(session, pins)
        return validated

    async def _follow_redirect(self, current_url: str, location: str, proxy: str | None) -> str:
        """Validate a redirect hop (SSRF + HTTPS downgrade) off the event loop."""
        return await run_detached(
            validate_redirect,
            current_url,
            location,
            allow_private_ips=self._config.allow_private_ips,
            via_proxy=proxy is not None,
        )

    @asynccontextmanager
    async def _request(
        self, session: AsyncSession, job: _Job, byte_range: str | None
    ) -> AsyncIterator[tuple[int, Any]]:
        """Ask for the file, follow redirects safely, and hand over the reply with the data."""
        context, url = job.task.context, job.url
        headers = _build_session_headers(context)
        if byte_range is not None:
            headers["Range"] = f"bytes={byte_range}"
        start_url, original_headers, redirects = url, dict(headers), 0
        connect_sec, read_sec = self._config.connect_timeout_sec, self._config.sock_read_timeout_sec
        if job.supports_ranges:
            # curl_cffi allows a silence as long as both together
            read_sec = max(0.0, self._config.stall_timeout_sec - connect_sec)
        for _ in range(self._config.max_redirects + 1):
            await job.controller.wait_if_paused_async()
            proxy = proxy_for(url, context.proxy)
            url = await self._prepare_request(session, url, proxy)
            async with session.stream(
                "GET",
                url,
                headers=headers,
                allow_redirects=False,
                timeout=(connect_sec, read_sec),
                verify=True,
                proxies=as_curl_proxies(proxy),
            ) as resp:
                status = int(resp.status_code)
                if status in _REDIRECT_STATUSES:
                    location = resp.headers.get("location")
                    if not location:
                        raise EngineError(tr("core.turbo.bad_redirect"))
                    next_url = await self._follow_redirect(url, location, proxy)
                    headers = strip_credentials_on_redirect(headers, url, next_url)
                    url = next_url
                    redirects += 1
                    continue
                is_direct = not redirects and job.source_url not in {None, start_url}
                if status in _EXPIRED_STATUSES and is_direct:
                    # File hosts give addresses for one use, which the check has used up. The
                    # link itself leads to a new address every time.
                    logger.info("The direct address does not work; following the link again.")
                    url = job.url = start_url = str(job.source_url)
                    headers = dict(original_headers)
                    continue
                self._raise_for_status(status, resp.headers)
                yield status, resp
                return
        raise EngineError(tr("core.too_many_redirects"))

    def _raise_for_status(self, status: int, headers: Mapping[str, Any]) -> None:
        """Turn everything but a reply with data into an error."""
        if status in RATE_LIMIT_HTTP_CODES:
            retry_after = parse_retry_after(
                headers.get("retry-after"),
                self._config.base_retry_delay_sec * 2,
                self._config.max_retry_delay_sec,
            )
            raise _RateLimitedError(status, retry_after)
        if status in PERMANENT_HTTP_ERROR_CODES:
            raise _PermanentHTTPError(tr("core.turbo.http_error", status=status))
        if status not in {200, 206, 416}:
            raise EngineError(tr("core.turbo.unexpected_status", status=status))

    @asynccontextmanager
    async def _open_session(self, job: _Job) -> AsyncIterator[AsyncSession]:
        """Open a session that looks like a browser, with the cookies of the task."""
        context = job.task.context
        async with AsyncSession(
            impersonate=context.impersonate or self._config.impersonate_profile,
        ) as session:
            fill_cookie_jar(session.cookies.jar, context.cookies)
            yield session

    async def _fetch(self, job: _Job, segments: list[_Segment]) -> None:
        """Bring all missing data to the payload."""
        async with self._open_session(job) as session:
            if segments:
                try:
                    await self._download_segments(session, job, segments)
                    return
                except _RangeRejectedError:
                    logger.info(
                        "Server rejected Range for %s; falling back to single stream.",
                        sanitize_url_for_log(job.url),
                    )
                    job.staging.drop_parts()
            await self._download_single_stream(session, job)

    # --- Many connections ---------------------------------------------------------------

    async def _download_segments(
        self, session: AsyncSession, job: _Job, segments: list[_Segment]
    ) -> None:
        """Download the segments in staggered parallel connections and join them."""
        sizes = {segment.index: segment.part.size for segment in segments}
        joined = job.staging.payload.size
        limiter = _AdaptiveLimiter.create(min(self._config.threads, len(segments)))
        job.throttler.start_from(joined + sum(sizes.values()))
        job.received = (joined + sum(sizes.values()), limiter.current_limit)
        # With nothing to lose, a server that cannot send parts is not asked for long
        max_refusals = None if joined or any(sizes.values()) else 2

        def report(segment: _Segment, size: int) -> None:
            sizes[segment.index] = size
            job.report(joined + sum(sizes.values()), limiter.current_limit)

        async def fetch(segment: _Segment, position: int) -> None:
            # Stagger connection start to avoid triggering anti-DDoS burst detectors
            await asyncio.sleep(position * self._config.segment_stagger_delay_sec)
            patience = _Patience(self._config, segment.part.size, max_refusals=max_refusals)
            while segment.part.size < segment.length:
                await job.controller.wait_if_paused_async()
                await limiter.acquire()
                try:
                    await self._fetch_segment_rest(session, job, segment, report)
                except EngineCancelledError:
                    raise
                except (EngineError, SecurityError, OSError) as exc:
                    if isinstance(exc, (_RateLimitedError, _RangeRejectedError)):
                        await limiter.reduce_concurrency()
                    if await job.wait_for_internet(exc):
                        patience.start_over(segment.part.size)
                    else:
                        await asyncio.sleep(patience.delay_after(exc, segment.part.size))
                finally:
                    await limiter.release()

        try:
            async with asyncio.TaskGroup() as group:
                for position, segment in enumerate(segments):
                    group.create_task(fetch(segment, position))
        except ExceptionGroup as failures:
            for kind in (
                EngineCancelledError,
                RemoteFileChangedError,
                InsufficientDiskSpaceError,
                _PermanentHTTPError,
                _RangeRejectedError,
            ):
                if (matching := failures.subgroup(kind)) is not None:
                    raise matching.exceptions[0] from None
            raise failures.exceptions[0] from None

        if job.controller.is_cancelled:
            raise EngineCancelledError(tr("core.cancelled_by_user"))
        job.task.status = TaskStatus.ASSEMBLING
        job.emit(
            TaskStatus.ASSEMBLING,
            tr("core.turbo.assembling", name=_short_name(job.task, 28)),
            percent=100,
            downloaded_bytes=job.marks.size or 0,
            total_bytes=job.marks.size,
        )

        def stop_if_cancelled() -> None:
            if job.controller.is_cancelled:
                raise EngineCancelledError(tr("core.turbo.assembly_cancelled"))

        parts = [segment.part for segment in segments]
        try:
            await asyncio.to_thread(job.staging.join, parts, stop_if_cancelled)
        except OSError as exc:
            if is_disk_full(exc):
                raise InsufficientDiskSpaceError(tr("core.disk.full")) from exc
            raise

    async def _fetch_segment_rest(
        self,
        session: AsyncSession,
        job: _Job,
        segment: _Segment,
        report: Callable[[_Segment, int], None],
    ) -> None:
        """Ask for the missing end of a segment and append whatever comes."""
        saved = segment.part.size
        first, missing = segment.start + saved, segment.length - saved
        async with self._request(session, job, f"{first}-{segment.end}") as (status, resp):
            _expect_piece(job, first, status, resp.headers)
            async with PartWriter(segment.part, job.controller, append=True) as writer:
                async for chunk in resp.aiter_content():
                    await job.controller.wait_if_paused_async()
                    if len(chunk) > missing:
                        raise _RangeRejectedError(tr("core.turbo.range_overflow"))
                    await writer.write(chunk)
                    missing -= len(chunk)
                    report(segment, writer.size)
        if missing:
            raise ConnectionLostError(tr("net.dropped"))

    # --- One connection -----------------------------------------------------------------

    async def _download_single_stream(self, session: AsyncSession, job: _Job) -> None:
        """Download in one stream; after a break go on from there if the server can."""
        payload = job.staging.payload
        patience = _Patience(self._config, payload.size)
        job.throttler.start_from(payload.size)
        job.received = (payload.size, 1)
        while job.marks.size is None or payload.size < job.marks.size:
            saved = payload.size
            resuming = saved > 0 and job.supports_ranges
            await job.controller.wait_if_paused_async()
            try:
                async with self._request(
                    session, job, f"{saved}-" if resuming else None
                ) as (status, resp):
                    if resuming:
                        _expect_piece(job, saved, status, resp.headers)
                    else:
                        _accept_whole_file(job, status, resp.headers)
                    await self._save_stream(job, resp, append=resuming)
                return
            except EngineCancelledError:
                raise
            except (EngineError, SecurityError, OSError) as exc:
                if await job.wait_for_internet(exc):
                    patience.start_over(payload.size)
                    continue
                is_repeated = not resuming and 0 < payload.size == saved
                if is_repeated and job.marks.size is not None and _ended_early(exc):
                    # From the beginning again, and it ended at the very same byte
                    raise EngineError(
                        tr("core.turbo.short_file", actual=saved, expected=job.marks.size)
                    ) from exc
                try:
                    delay = patience.delay_after(exc, payload.size)
                except _RangeRejectedError:
                    logger.info("The server does not continue files; starting from zero.")
                    job.supports_ranges = False
                    patience, delay = _Patience(self._config, 0), 0.0
                await asyncio.sleep(delay)

    async def _save_stream(self, job: _Job, resp: Any, *, append: bool) -> None:
        """Write the body of a reply to the payload."""
        total = job.marks.size
        is_chunked = "chunked" in str(resp.headers.get("transfer-encoding") or "").lower()
        # Otherwise the end of the connection is the only sign of the end of the file
        job.is_unverified = (
            total is None
            and not is_chunked
            and not resp.headers.get("content-length")
            and resp.http_version in {CurlHttpVersion.V1_0, CurlHttpVersion.V1_1}
        )
        async with PartWriter(job.staging.payload, job.controller, append=append) as writer:
            next_disk_check = writer.size + _DISK_RECHECK_BYTES
            async for chunk in resp.aiter_content():
                await job.controller.wait_if_paused_async()
                if total is not None and writer.size + len(chunk) > total:
                    raise _BadDataError(tr("core.turbo.oversized", total=total))
                await writer.write(chunk)
                if total is None and writer.size >= next_disk_check:
                    # Size unknown: never fill the disk to zero
                    next_disk_check = writer.size + _DISK_RECHECK_BYTES
                    await asyncio.to_thread(
                        ensure_disk_space,
                        job.staging.path,
                        min_free_mb=self._config.min_disk_space_mb,
                    )
                job.report(writer.size, 1)
        if total is not None and writer.size < total:
            # Connection closed early: retry, resuming from the partial file
            raise ConnectionLostError(tr("net.dropped"))

"""Multi-threaded anti-DDoS HTTP/HTTPS engine powered by curl_cffi."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Final

import aiofiles
from curl_cffi.requests import AsyncSession

from uniload_core.config import (
    DEFAULT_ACCEPT_LANGUAGE,
    DEFAULT_CONFIG,
    LEGACY_SEGMENT_THREADS,
    PERMANENT_HTTP_ERROR_CODES,
    RATE_LIMIT_HTTP_CODES,
    CoreConfig,
)
from uniload_core.engines.base import (
    DownloadController,
    EngineCancelledError,
    EngineError,
    ProgressCallback,
    ProgressThrottler,
)
from uniload_core.engines.cancellation import run_detached, until_cancelled
from uniload_core.error_text import describe_error
from uniload_core.i18n import tr
from uniload_core.models import (
    DownloadTask,
    ProbeResult,
    ProgressSnapshot,
    RequestContext,
    TaskStatus,
)
from uniload_core.netpin import apply_resolve_pins, apply_scoped_cookies
from uniload_core.security import (
    SecurityError,
    compute_file_sha256,
    ensure_path_within_base,
    is_content_encoded,
    prepare_request_target,
    sanitize_log_text,
    sanitize_url_for_log,
    strip_credentials_on_redirect,
    validate_redirect,
    verify_file_checksum,
)
from uniload_core.storage import (
    AppPaths,
    InsufficientDiskSpaceError,
    cleanup_staging_dir,
    create_staging_dir,
    ensure_disk_space,
    prepare_target_directory,
    promote_staging_file,
    resolve_unique_target_path,
)

logger = logging.getLogger(__name__)

_REDIRECT_STATUSES: Final[frozenset[int]] = frozenset({301, 302, 303, 307, 308})
_CONTENT_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^bytes\s+(\d+)-(\d+)/(\d+|\*)$",
    re.IGNORECASE,
)
_MANIFEST_FILENAME: Final[str] = "manifest.json"
# Records how many segments the part files in staging were cut into
_LAYOUT_FILENAME: Final[str] = "layout.json"
_ASSEMBLY_BUFFER_BYTES: Final[int] = 1024 * 1024
# Unknown-size streams re-check free disk space after every this many bytes
_DISK_RECHECK_BYTES: Final[int] = 64 * 1024 * 1024


# A connection that brought less than this before it broke counts as a failed attempt
_MIN_PROGRESS_BYTES: Final[int] = 64 * 1024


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


def _size_of(path: Path) -> int:
    return path.stat().st_size if path.is_file() else 0


class _RangeRejectedError(EngineError):
    """Internal signal that the server ignored Range and requires single-stream fallback."""


class _PermanentHTTPError(EngineError):
    """Internal signal for non-retryable HTTP client errors (400/401/403/404/410/451)."""


class _RateLimitedError(EngineError):
    """Internal exception carrying HTTP status and Retry-After seconds."""

    def __init__(self, status_code: int, retry_after: float) -> None:
        super().__init__(f"Rate limited with HTTP {status_code}")
        self.status_code = status_code
        self.retry_after = retry_after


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


def _build_session_headers(context: RequestContext) -> dict[str, str]:
    """Build consistent browser headers shared by all segments in one task."""
    headers: dict[str, str] = {
        "Accept": "*/*",
        "Accept-Language": DEFAULT_ACCEPT_LANGUAGE,
    }
    if context.referer:
        headers["Referer"] = context.referer
    for key, value in context.headers.items():
        if key.lower() not in {"range", "accept-encoding"}:
            headers[key] = value
    # The file exactly as stored: sizes and ranges of a compressed reply describe other bytes
    headers["Accept-Encoding"] = "identity"
    return headers


def _is_encoded(resp: Any) -> bool:
    """True if the server compressed the reply although "identity" was asked for."""
    return is_content_encoded(resp.headers.get("content-encoding"))


def _parse_retry_after(raw_value: str | None, default_delay: float, max_delay: float) -> float:
    """Parse Retry-After (delta-seconds or HTTP-date, RFC 9110) within bounded limits."""
    if not raw_value:
        return min(default_delay, max_delay)
    text = raw_value.strip()
    try:
        parsed = float(text)
    except ValueError:
        try:
            when = parsedate_to_datetime(text)
        except (TypeError, ValueError, IndexError):
            return min(default_delay, max_delay)
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        parsed = (when - datetime.now(UTC)).total_seconds()
    return max(1.0, min(parsed, max_delay))


def _parse_http_date_ts(raw_value: str | None) -> float | None:
    """Parse an HTTP-date header (e.g. Last-Modified) into a POSIX timestamp."""
    if not raw_value:
        return None
    try:
        when = parsedate_to_datetime(raw_value.strip())
    except (TypeError, ValueError, IndexError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when.timestamp()


def _build_existing_file_verifier(probe: ProbeResult) -> Any:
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
            remote_ts = _parse_http_date_ts(probe.last_modified)
            if remote_ts is not None:
                return existing.stat().st_mtime >= remote_ts - 1.0
        except (OSError, SecurityError):
            return False
        return False

    return _verify


def _assemble_parts_sync(
    part_paths: list[Path],
    output_file: Path,
    controller: DownloadController,
) -> int:
    """Concatenate verified segment files into output_file inside a worker thread."""
    total_written = 0
    with output_file.open("wb") as out_fh:
        for part_path in part_paths:
            if controller.is_cancelled:
                raise EngineCancelledError(tr("core.turbo.assembly_cancelled"))
            with part_path.open("rb") as in_fh:
                while chunk := in_fh.read(_ASSEMBLY_BUFFER_BYTES):
                    if controller.is_cancelled:
                        raise EngineCancelledError(tr("core.turbo.assembly_cancelled"))
                    out_fh.write(chunk)
                    total_written += len(chunk)
    return total_written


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
        raise EngineError(
            tr("core.turbo.size_mismatch", actual=actual_size, expected=expected_size)
        )
    if (
        server_algo
        and server_digest
        and not verify_file_checksum(staged_file, server_digest, server_algo)
    ):
        raise EngineError(
            tr("core.turbo.checksum_mismatch", algo=server_algo.upper())
        )
    return compute_file_sha256(staged_file)


class TurboEngine:
    """Multi-connection HTTP/HTTPS downloader with strict 206 verification and staging."""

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
    ) -> DownloadTask:
        """Download a direct file into staging, verify integrity, and promote atomically."""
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

        use_multipart = (
            not probe.requires_single_thread
            and probe.supports_ranges
            and probe.total_bytes is not None
            and probe.total_bytes >= self._config.min_split_size_bytes
            and self._config.threads > 1
        )
        space_multiplier = (
            self._config.disk_space_safety_multiplier if use_multipart else 1
        )
        ensure_disk_space(
            self._paths.staging_dir,
            expected_bytes=probe.total_bytes,
            multiplier=space_multiplier,
            min_free_mb=self._config.min_disk_space_mb,
        )
        ensure_disk_space(
            target_dir,
            expected_bytes=probe.total_bytes,
            multiplier=1,
            min_free_mb=self._config.min_disk_space_mb,
        )

        staging_dir = create_staging_dir(self._paths, task.task_id)
        task.staging_dir = staging_dir
        self._sync_staging_manifest(staging_dir, probe)

        should_cleanup_staging = False
        verifying = False
        try:
            task.status = TaskStatus.DOWNLOADING
            display_name = (
                target_path.name
                if len(target_path.name) <= 32
                else f"{target_path.name[:29]}..."
            )
            size_label = (
                f" ({probe.total_bytes / (1024 * 1024):.1f} MB)"
                if probe.total_bytes
                else ""
            )
            mode_label = (
                tr("core.turbo.mode_multi", threads=self._config.threads)
                if use_multipart
                else tr("core.turbo.mode_single")
            )
            throttler.emit(
                ProgressSnapshot(
                    task_id=task.task_id,
                    status=TaskStatus.DOWNLOADING,
                    message=(
                        f"[{item_index}/{item_count}] "
                        f"{display_name}{size_label} - {mode_label}"
                    ),
                    percent=0,
                    total_bytes=probe.total_bytes,
                    active_threads=self._config.threads if use_multipart else 1,
                    item_index=item_index,
                    item_count=item_count,
                ),
                force=True,
            )

            staged_final = ensure_path_within_base(staging_dir, staging_dir / "payload.bin")
            proxies: Any = (
                {"http": task.context.proxy, "https": task.context.proxy}
                if task.context.proxy
                else None
            )

            async def _fetch() -> None:
                async with AsyncSession(
                    impersonate=task.context.impersonate or self._config.impersonate_profile,
                    proxies=proxies,
                ) as session:
                    apply_scoped_cookies(session, probe.final_url, task.context.cookies)
                    if use_multipart and probe.total_bytes is not None:
                        try:
                            await self._download_multipart(
                                session=session,
                                task=task,
                                probe=probe,
                                staging_dir=staging_dir,
                                staged_final=staged_final,
                                controller=controller,
                                throttler=throttler,
                                item_index=item_index,
                                item_count=item_count,
                            )
                        except _RangeRejectedError:
                            logger.info(
                                "Server rejected Range for %s; falling back to single stream.",
                                sanitize_url_for_log(probe.final_url),
                            )
                            self._clear_part_files(staging_dir)
                            await self._download_single_stream(
                                session=session,
                                task=task,
                                probe=probe,
                                staged_final=staged_final,
                                controller=controller,
                                throttler=throttler,
                                item_index=item_index,
                                item_count=item_count,
                            )
                    else:
                        await self._download_single_stream(
                            session=session,
                            task=task,
                            probe=probe,
                            staged_final=staged_final,
                            controller=controller,
                            throttler=throttler,
                            item_index=item_index,
                            item_count=item_count,
                        )

            await until_cancelled(_fetch(), controller)

            if controller.is_cancelled:
                raise EngineCancelledError(tr("core.cancelled_by_user"))

            task.status = TaskStatus.ASSEMBLING
            verifying = True
            throttler.emit(
                ProgressSnapshot(
                    task_id=task.task_id,
                    status=TaskStatus.ASSEMBLING,
                    message=tr("core.turbo.verifying", name=display_name),
                    percent=100,
                    downloaded_bytes=staged_final.stat().st_size,
                    total_bytes=probe.total_bytes or staged_final.stat().st_size,
                    item_index=item_index,
                    item_count=item_count,
                ),
                force=True,
            )

            digest_sha256 = await asyncio.to_thread(
                _verify_and_hash_sync,
                staged_final,
                expected_size=probe.total_bytes,
                server_algo=probe.server_checksum_algo,
                server_digest=probe.server_checksum_value,
            )

            final_location = await asyncio.to_thread(
                promote_staging_file,
                staged_final,
                target_path,
                probe.final_url,
                referrer_url=task.context.referer,
            )
            remote_mtime = _parse_http_date_ts(probe.last_modified)
            if remote_mtime is not None:
                # Mirror server Last-Modified so a later re-download can recognise the file
                try:
                    os.utime(final_location, (time.time(), remote_mtime))
                except OSError as exc:
                    logger.debug("Could not set file mtime for %s: %s", final_location.name, exc)

            task.target_path = final_location
            task.sha256 = digest_sha256
            task.downloaded_bytes = final_location.stat().st_size
            task.total_bytes = probe.total_bytes or task.downloaded_bytes
            task.status = TaskStatus.COMPLETED
            task.error_message = None
            should_cleanup_staging = True

            throttler.emit(
                ProgressSnapshot(
                    task_id=task.task_id,
                    status=TaskStatus.COMPLETED,
                    message=tr("core.downloaded", name=final_location.name),
                    percent=100,
                    downloaded_bytes=task.downloaded_bytes,
                    total_bytes=task.total_bytes,
                    item_index=item_index,
                    item_count=item_count,
                ),
                force=True,
            )
            return task

        except EngineCancelledError:
            task.status = TaskStatus.CANCELLED
            task.error_message = tr("core.operation_cancelled")
            should_cleanup_staging = controller.wipe_on_cancel
            raise
        except (EngineError, SecurityError, OSError) as exc:
            task.status = TaskStatus.FAILED
            task.error_message = sanitize_log_text(describe_error(exc))
            # Keep partial data after transient (network) failures so a retry can resume;
            # discard it when the data itself is bad or the resource is gone/forbidden.
            should_cleanup_staging = verifying or isinstance(
                exc, (_PermanentHTTPError, SecurityError)
            )
            logger.error(
                "TurboEngine failed for %s: %s",
                sanitize_url_for_log(task.url),
                exc,
            )
            raise EngineError(describe_error(exc)) from exc
        finally:
            if should_cleanup_staging:
                cleanup_staging_dir(self._paths, staging_dir)
                task.staging_dir = None

    async def _prepare_request(
        self,
        session: AsyncSession,
        url: str,
        context: RequestContext,
    ) -> str:
        """Validate a URL against SSRF and pin the session's DNS to the verified addresses.

        DNS work runs in a worker thread so it never blocks the event loop. With a proxy
        the proxy performs name resolution, so the URL is only checked, not pinned.
        """
        validated, pins = await run_detached(
            prepare_request_target,
            url,
            allow_private_ips=self._config.allow_private_ips,
            via_proxy=bool(context.proxy),
        )
        apply_resolve_pins(session, pins)
        return validated

    async def _follow_redirect(self, current_url: str, location: str) -> str:
        """Validate a redirect hop (SSRF + HTTPS downgrade) off the event loop."""
        return await run_detached(
            validate_redirect,
            current_url,
            location,
            allow_private_ips=self._config.allow_private_ips,
        )

    def _sync_staging_manifest(self, staging_dir: Path, probe: ProbeResult) -> None:
        """Check ETag/Last-Modified against cached manifest; wipe parts if server file changed."""
        manifest_path = ensure_path_within_base(staging_dir, staging_dir / _MANIFEST_FILENAME)
        current_meta = {
            "final_url": probe.final_url,
            "total_bytes": probe.total_bytes,
            "etag": probe.etag,
            "last_modified": probe.last_modified,
        }
        if manifest_path.is_file():
            try:
                cached = json.loads(manifest_path.read_text(encoding="utf-8"))
                same_size = cached.get("total_bytes") == probe.total_bytes
                same_etag = (
                    probe.etag is None
                    or cached.get("etag") is None
                    or cached.get("etag") == probe.etag
                )
                same_modified = (
                    probe.last_modified is None
                    or cached.get("last_modified") is None
                    or cached.get("last_modified") == probe.last_modified
                )
                if not (same_size and same_etag and same_modified):
                    logger.info("Remote file metadata changed; resetting cached staging parts.")
                    self._clear_part_files(staging_dir)
            except (OSError, ValueError):
                self._clear_part_files(staging_dir)

        manifest_path.write_text(json.dumps(current_meta, indent=2), encoding="utf-8")

    def _sync_segment_layout(
        self,
        staging_dir: Path,
        segment_count: int,
        total_bytes: int,
    ) -> None:
        """Drop part files cut for a different segment count before resuming.

        Part N covers a byte range that depends on the segment count, so parts written
        with another thread setting would be stitched at wrong offsets.
        """
        layout_path = ensure_path_within_base(staging_dir, staging_dir / _LAYOUT_FILENAME)
        stored_count: int | None = None
        if layout_path.is_file():
            try:
                raw = json.loads(layout_path.read_text(encoding="utf-8")).get("segments")
                stored_count = raw if isinstance(raw, int) else None
            except (OSError, ValueError, AttributeError):
                stored_count = None
        elif any(staging_dir.glob("part_*.dat")):
            # Parts left by a release before 14.0, which always used 8 threads
            stored_count = min(
                LEGACY_SEGMENT_THREADS,
                max(1, total_bytes // self._config.min_split_size_bytes),
            )

        if stored_count != segment_count:
            if stored_count is not None or layout_path.is_file():
                logger.info(
                    "Segment layout changed (%s -> %d); restarting parts from zero.",
                    stored_count,
                    segment_count,
                )
            self._clear_part_files(staging_dir)
            layout_path.write_text(json.dumps({"segments": segment_count}), encoding="utf-8")

    def _clear_part_files(self, staging_dir: Path) -> None:
        """Remove temporary part files and partial payload inside staging_dir."""
        for entry in staging_dir.iterdir():
            if entry.name == _MANIFEST_FILENAME:
                continue
            try:
                verified = ensure_path_within_base(staging_dir, entry)
                if verified.is_file():
                    verified.unlink()
                elif verified.is_dir():
                    shutil.rmtree(verified)
            except (OSError, ValueError) as exc:
                logger.debug("Staging part cleanup warning for %s: %s", entry.name, exc)

    async def _download_multipart(
        self,
        *,
        session: AsyncSession,
        task: DownloadTask,
        probe: ProbeResult,
        staging_dir: Path,
        staged_final: Path,
        controller: DownloadController,
        throttler: ProgressThrottler,
        item_index: int,
        item_count: int,
    ) -> None:
        """Download a file in staggered parallel segments with strict 206 checks and assembly."""
        total_bytes = probe.total_bytes
        if total_bytes is None or total_bytes <= 0:
            raise _RangeRejectedError("Missing total file size for multipart download.")

        thread_count = min(
            self._config.threads,
            max(1, total_bytes // self._config.min_split_size_bytes),
        )
        if thread_count <= 1:
            await self._download_single_stream(
                session=session,
                task=task,
                probe=probe,
                staged_final=staged_final,
                controller=controller,
                throttler=throttler,
                item_index=item_index,
                item_count=item_count,
            )
            return

        self._sync_segment_layout(staging_dir, thread_count, total_bytes)
        chunk_size = total_bytes // thread_count
        segments: list[tuple[int, int, int, Path]] = []
        segment_bytes: list[int] = [0] * thread_count

        for idx in range(thread_count):
            start = idx * chunk_size
            end = (start + chunk_size - 1) if idx < (thread_count - 1) else (total_bytes - 1)
            part_path = ensure_path_within_base(staging_dir, staging_dir / f"part_{idx:02d}.dat")
            expected_len = end - start + 1
            if part_path.is_file():
                existing_size = part_path.stat().st_size
                if existing_size > expected_len:
                    part_path.unlink()
                    existing_size = 0
                segment_bytes[idx] = existing_size
            segments.append((idx, start, end, part_path))
        throttler.start_from(sum(segment_bytes))

        limiter = _AdaptiveLimiter.create(thread_count)
        progress_lock = asyncio.Lock()
        display_name = (
            task.filename if len(task.filename) <= 28 else f"{task.filename[:25]}..."
        )

        async def _report_progress() -> None:
            async with progress_lock:
                downloaded = sum(segment_bytes)
                task.downloaded_bytes = downloaded
                percent, speed_bps, eta_sec = throttler.compute_metrics(downloaded, total_bytes)
                throttler.emit(
                    ProgressSnapshot(
                        task_id=task.task_id,
                        status=TaskStatus.DOWNLOADING,
                        message=f"[{item_index}/{item_count}] {display_name}",
                        percent=percent,
                        downloaded_bytes=downloaded,
                        total_bytes=total_bytes,
                        speed_bps=speed_bps,
                        eta_seconds=eta_sec,
                        active_threads=limiter.current_limit,
                        item_index=item_index,
                        item_count=item_count,
                    )
                )

        async def _worker(idx: int, start: int, end: int, part_path: Path) -> None:
            # Stagger connection start to avoid triggering anti-DDoS burst detectors
            stagger_sec = idx * self._config.segment_stagger_delay_sec
            if stagger_sec > 0:
                await asyncio.sleep(stagger_sec)
            await controller.wait_if_paused_async()

            expected_len = end - start + 1
            base_headers = _build_session_headers(task.context)

            budget = _RetryBudget(self._config.max_retries, _size_of(part_path))
            while True:
                await controller.wait_if_paused_async()
                current_size = _size_of(part_path)
                if current_size == expected_len:
                    segment_bytes[idx] = expected_len
                    return
                if current_size > expected_len:
                    part_path.unlink()
                    current_size = 0
                    segment_bytes[idx] = 0

                dynamic_start = start + current_size
                req_headers = dict(base_headers)
                req_headers["Range"] = f"bytes={dynamic_start}-{end}"

                await limiter.acquire()
                try:
                    await self._stream_segment_attempt(
                        session=session,
                        url=probe.final_url,
                        context=task.context,
                        headers=req_headers,
                        part_path=part_path,
                        expected_start=dynamic_start,
                        expected_end=end,
                        segment_index=idx,
                        segment_bytes=segment_bytes,
                        controller=controller,
                        on_chunk=_report_progress,
                    )
                    final_size = _size_of(part_path)
                    segment_bytes[idx] = final_size
                    if final_size == expected_len:
                        return
                    raise EngineError(
                        tr(
                            "core.turbo.segment_incomplete",
                            index=idx,
                            size=final_size,
                            expected=expected_len,
                        )
                    )
                except (EngineCancelledError, _RangeRejectedError, _PermanentHTTPError):
                    raise
                except _RateLimitedError as exc:
                    await limiter.reduce_concurrency()
                    if not budget.register_failure(_size_of(part_path)):
                        raise EngineError(
                            tr("core.turbo.rate_limited", status=exc.status_code)
                        ) from exc
                    await asyncio.sleep(exc.retry_after)
                except (EngineError, SecurityError, OSError) as exc:
                    if not budget.register_failure(_size_of(part_path)):
                        raise EngineError(
                            tr("core.turbo.segment_failed", index=idx, error=describe_error(exc))
                        ) from exc
                    delay = min(
                        self._config.base_retry_delay_sec * (2 ** (budget.failures - 1)),
                        self._config.max_retry_delay_sec,
                    )
                    logger.warning("Segment %d retry %d: %s", idx, budget.failures, exc)
                    await asyncio.sleep(delay)
                finally:
                    await limiter.release()

        try:
            async with asyncio.TaskGroup() as group:
                for idx, start, end, part_path in segments:
                    group.create_task(_worker(idx, start, end, part_path))
        except ExceptionGroup as eg:
            cancelled = eg.subgroup(EngineCancelledError)
            if cancelled is not None:
                raise cancelled.exceptions[0] from None
            rejected = eg.subgroup(_RangeRejectedError)
            if rejected is not None:
                raise rejected.exceptions[0] from None
            permanent = eg.subgroup(_PermanentHTTPError)
            if permanent is not None:
                raise permanent.exceptions[0] from None
            first_exc = eg.exceptions[0]
            raise EngineError(str(first_exc)) from first_exc

        if controller.is_cancelled:
            raise EngineCancelledError(tr("core.cancelled_by_user"))

        task.status = TaskStatus.ASSEMBLING
        throttler.emit(
            ProgressSnapshot(
                task_id=task.task_id,
                status=TaskStatus.ASSEMBLING,
                message=tr("core.turbo.assembling", name=display_name),
                percent=100,
                downloaded_bytes=total_bytes,
                total_bytes=total_bytes,
                item_index=item_index,
                item_count=item_count,
            ),
            force=True,
        )

        ordered_parts = [seg[3] for seg in segments]
        await asyncio.to_thread(_assemble_parts_sync, ordered_parts, staged_final, controller)

    async def _stream_segment_attempt(
        self,
        *,
        session: AsyncSession,
        url: str,
        context: RequestContext,
        headers: dict[str, str],
        part_path: Path,
        expected_start: int,
        expected_end: int,
        segment_index: int,
        segment_bytes: list[int],
        controller: DownloadController,
        on_chunk: Any,
    ) -> None:
        """Execute one verified 206 Partial Content request for a single segment."""
        current_url = url
        expected_remaining = expected_end - expected_start + 1
        hop_headers = dict(headers)

        for _ in range(self._config.max_redirects + 1):
            await controller.wait_if_paused_async()
            current_url = await self._prepare_request(session, current_url, context)
            async with session.stream(
                "GET",
                current_url,
                headers=hop_headers,
                allow_redirects=False,
                timeout=(self._config.connect_timeout_sec, self._config.sock_read_timeout_sec),
                verify=True,
            ) as resp:
                status = int(resp.status_code)
                if status in _REDIRECT_STATUSES:
                    location = resp.headers.get("location")
                    if not location:
                        raise EngineError(tr("core.turbo.bad_redirect"))
                    next_url = await self._follow_redirect(current_url, location)
                    hop_headers = strip_credentials_on_redirect(
                        hop_headers, current_url, next_url
                    )
                    current_url = next_url
                    continue

                if status in RATE_LIMIT_HTTP_CODES:
                    retry_after = _parse_retry_after(
                        resp.headers.get("retry-after"),
                        self._config.base_retry_delay_sec * 2,
                        self._config.max_retry_delay_sec,
                    )
                    raise _RateLimitedError(status, retry_after)

                if status in PERMANENT_HTTP_ERROR_CODES:
                    raise _PermanentHTTPError(tr("core.turbo.http_error", status=status))

                if status == 200:
                    raise _RangeRejectedError(tr("core.turbo.range_ignored"))

                if _is_encoded(resp):
                    raise _RangeRejectedError(tr("core.turbo.range_ignored"))

                if status != 206:
                    raise EngineError(tr("core.turbo.segment_status", status=status))

                content_range = resp.headers.get("content-range", "")
                match = _CONTENT_RANGE_RE.match(content_range.strip())
                if not match or int(match.group(1)) != expected_start:
                    raise _RangeRejectedError(tr("core.turbo.content_range_mismatch"))

                written_now = 0
                async with aiofiles.open(part_path, "ab") as fh:
                    async for chunk in resp.aiter_content():
                        await controller.wait_if_paused_async()
                        if not chunk:
                            continue
                        if written_now + len(chunk) > expected_remaining:
                            raise _RangeRejectedError(tr("core.turbo.range_overflow"))
                        await fh.write(chunk)
                        written_now += len(chunk)
                        segment_bytes[segment_index] = part_path.stat().st_size
                        await on_chunk()
                return

        raise EngineError(tr("core.turbo.segment_redirects"))

    async def _download_single_stream(
        self,
        *,
        session: AsyncSession,
        task: DownloadTask,
        probe: ProbeResult,
        staged_final: Path,
        controller: DownloadController,
        throttler: ProgressThrottler,
        item_index: int,
        item_count: int,
    ) -> None:
        """Download a file in a single stream with safe resume (never appends 200 onto partial)."""
        base_headers = _build_session_headers(task.context)
        display_name = (
            task.filename if len(task.filename) <= 28 else f"{task.filename[:25]}..."
        )
        total_bytes = probe.total_bytes
        budget = _RetryBudget(self._config.max_retries, _size_of(staged_final))
        throttler.start_from(_size_of(staged_final))

        while True:
            await controller.wait_if_paused_async()
            existing_size = _size_of(staged_final)
            if total_bytes and existing_size == total_bytes:
                return
            if total_bytes and existing_size > total_bytes:
                staged_final.unlink()
                existing_size = 0

            req_headers = dict(base_headers)
            attempting_resume = existing_size > 0 and probe.supports_ranges
            if attempting_resume:
                req_headers["Range"] = f"bytes={existing_size}-"

            try:
                current_url = probe.final_url
                hop_headers = req_headers
                for _ in range(self._config.max_redirects + 1):
                    await controller.wait_if_paused_async()
                    current_url = await self._prepare_request(
                        session, current_url, task.context
                    )
                    async with session.stream(
                        "GET",
                        current_url,
                        headers=hop_headers,
                        allow_redirects=False,
                        timeout=(
                            self._config.connect_timeout_sec,
                            self._config.sock_read_timeout_sec,
                        ),
                        verify=True,
                    ) as resp:
                        status = int(resp.status_code)
                        if status in _REDIRECT_STATUSES:
                            location = resp.headers.get("location")
                            if not location:
                                raise EngineError(tr("core.turbo.bad_redirect"))
                            next_url = await self._follow_redirect(current_url, location)
                            hop_headers = strip_credentials_on_redirect(
                                hop_headers, current_url, next_url
                            )
                            current_url = next_url
                            continue

                        if status in RATE_LIMIT_HTTP_CODES:
                            retry_after = _parse_retry_after(
                                resp.headers.get("retry-after"),
                                self._config.base_retry_delay_sec * 2,
                                self._config.max_retry_delay_sec,
                            )
                            raise _RateLimitedError(status, retry_after)

                        if status in PERMANENT_HTTP_ERROR_CODES:
                            raise _PermanentHTTPError(tr("core.turbo.http_error", status=status))

                        if status not in {200, 206}:
                            raise EngineError(tr("core.turbo.unexpected_status", status=status))

                        if _is_encoded(resp):
                            # The announced size and checksum are those of the compressed
                            # data, while curl hands over the unpacked file
                            probe.total_bytes = total_bytes = None
                            probe.supports_ranges = False
                            probe.server_checksum_algo = probe.server_checksum_value = None
                            if status == 206:
                                staged_final.unlink(missing_ok=True)
                                raise EngineError(tr("core.turbo.resume_bad_range"))

                        if attempting_resume and status == 206:
                            # Appending is only safe if the server resumed exactly where the
                            # partial file ends; otherwise discard it and restart cleanly.
                            content_range = resp.headers.get("content-range", "")
                            range_match = _CONTENT_RANGE_RE.match(content_range.strip())
                            if not range_match or int(range_match.group(1)) != existing_size:
                                staged_final.unlink(missing_ok=True)
                                raise EngineError(tr("core.turbo.resume_bad_range"))
                            write_mode = "ab"
                            downloaded = existing_size
                        else:
                            # Server returned 200 OK; truncate to avoid appending full file to part
                            write_mode = "wb"
                            downloaded = 0

                        next_disk_check = downloaded + _DISK_RECHECK_BYTES
                        async with aiofiles.open(staged_final, write_mode) as fh:
                            async for chunk in resp.aiter_content():
                                await controller.wait_if_paused_async()
                                if not chunk:
                                    continue
                                if total_bytes and downloaded + len(chunk) > total_bytes:
                                    raise _PermanentHTTPError(
                                        tr("core.turbo.oversized", total=total_bytes)
                                    )
                                await fh.write(chunk)
                                downloaded += len(chunk)
                                if downloaded >= next_disk_check:
                                    # Size unknown or growing: never fill the disk to zero
                                    next_disk_check = downloaded + _DISK_RECHECK_BYTES
                                    await asyncio.to_thread(
                                        ensure_disk_space,
                                        staged_final.parent,
                                        min_free_mb=self._config.min_disk_space_mb,
                                    )
                                task.downloaded_bytes = downloaded
                                percent, speed_bps, eta_sec = throttler.compute_metrics(
                                    downloaded,
                                    total_bytes,
                                )
                                throttler.emit(
                                    ProgressSnapshot(
                                        task_id=task.task_id,
                                        status=TaskStatus.DOWNLOADING,
                                        message=f"[{item_index}/{item_count}] {display_name}",
                                        percent=percent,
                                        downloaded_bytes=downloaded,
                                        total_bytes=total_bytes,
                                        speed_bps=speed_bps,
                                        eta_seconds=eta_sec,
                                        active_threads=1,
                                        item_index=item_index,
                                        item_count=item_count,
                                    )
                                )
                        if total_bytes and downloaded < total_bytes:
                            # Connection closed early: retry, resuming from the partial file
                            raise EngineError(
                                tr(
                                    "core.turbo.connection_dropped",
                                    downloaded=downloaded,
                                    total=total_bytes,
                                )
                            )
                        return
                raise EngineError(tr("core.too_many_redirects"))
            except (EngineCancelledError, _PermanentHTTPError, InsufficientDiskSpaceError):
                raise
            except _RateLimitedError as exc:
                if not budget.register_failure(_size_of(staged_final)):
                    raise EngineError(
                        tr("core.turbo.requests_limited", status=exc.status_code)
                    ) from exc
                await asyncio.sleep(exc.retry_after)
            except (EngineError, SecurityError, OSError) as exc:
                if not budget.register_failure(_size_of(staged_final)):
                    raise EngineError(
                        tr("core.turbo.download_error", error=describe_error(exc))
                    ) from exc
                delay = min(
                    self._config.base_retry_delay_sec * (2 ** (budget.failures - 1)),
                    self._config.max_retry_delay_sec,
                )
                logger.warning("Single-stream retry %d: %s", budget.failures, exc)
                await asyncio.sleep(delay)

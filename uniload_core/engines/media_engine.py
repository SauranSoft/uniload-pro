"""Media download engine powered by yt-dlp with strict TLS, real cancellation, and MotW."""

from __future__ import annotations

import dataclasses
import errno
import http.cookiejar
import logging
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

import yt_dlp
from yt_dlp.networking.exceptions import RequestError

from uniload_core.child_processes import ProcessGroup
from uniload_core.components import ComponentError, ComponentManager
from uniload_core.config import DEFAULT_CONFIG, MAX_MEDIA_FRAGMENT_THREADS, CoreConfig
from uniload_core.engines.base import (
    DownloadController,
    EngineCancelledError,
    EngineError,
    ProgressCallback,
    ProgressThrottler,
)
from uniload_core.engines.connection import (
    is_network_error,
    pause_before_next_check,
    wait_for_internet,
)
from uniload_core.error_text import describe_media_error, error_chain
from uniload_core.file_marks import MAX_FILE_BYTES
from uniload_core.i18n import tr
from uniload_core.models import (
    DownloadTask,
    MediaCategory,
    ProbeResult,
    ProgressSnapshot,
    TaskStatus,
)
from uniload_core.security import (
    SecurityError,
    compute_file_sha256,
    cookie_domain_for_url,
    sanitize_log_text,
    sanitize_url_for_log,
    validate_media_info_urls,
    validate_url,
)
from uniload_core.storage import (
    AppPaths,
    InsufficientDiskSpaceError,
    cleanup_staging_dir,
    create_staging_dir,
    ensure_category_root_dir,
    ensure_disk_space,
    ensure_folder_writable,
    is_same_volume,
    max_name_length_for_dir,
    promote_staging_file,
    staging_dir_for,
)
from uniload_core.system_proxy import proxy_for
from uniload_core.transfer import TransferCancelledError, TransferMonitor
from uniload_core.ytdlp_guard import LiveStreamError, PlaylistStoppedError, open_youtube_dl

logger = logging.getLogger(__name__)

# Held for one media download; module-wide because settings rebuild the engine
_MEDIA_LOCK: Final = threading.Lock()
# Room for the "<extractor_key>/" folder yt-dlp creates under the category root
_EXTRACTOR_DIR_RESERVE: Final[int] = 32
# Pauses of 2, 4, 8, 8... seconds: a piece that the server has lost must not take minutes
_MAX_PAUSE_DOUBLINGS: Final[int] = 2
# How often free disk space is re-checked while yt-dlp writes data
_DISK_RECHECK_INTERVAL_SEC: Final[float] = 5.0
# After this many entries in a row without a connection the playlist is stopped
_MAX_OFFLINE_ENTRIES: Final[int] = 3
# Longer lists are cut in the report; the log has every entry
_MAX_REPORTED_ENTRIES: Final[int] = 10
_MAX_TITLE_CHARS: Final[int] = 180
# Credentials go to yt-dlp only through the site-scoped cookie jar, never as global headers
_CREDENTIAL_HEADER_NAMES: Final[frozenset[str]] = frozenset(
    {"authorization", "proxy-authorization", "cookie"}
)


def build_ytdlp_http_headers(
    headers: Mapping[str, str],
    referer: str | None,
) -> dict[str, str]:
    """Return headers safe to hand to yt-dlp, which sends them to every host it contacts."""
    safe = {
        key: value
        for key, value in headers.items()
        if key.lower() not in _CREDENTIAL_HEADER_NAMES and key.lower() != "range"
    }
    if referer:
        safe["Referer"] = referer
    return safe


def apply_context_cookies(
    cookiejar: http.cookiejar.CookieJar,
    url: str,
    cookies: Mapping[str, str],
) -> int:
    """Install RequestContext cookies into a yt-dlp cookie jar scoped to the URL's site.

    Cookies are bound to the registrable host of the URL (and its subdomains) so they
    are not leaked to unrelated CDN or third-party hosts yt-dlp may contact.
    """
    domain, secure = cookie_domain_for_url(url)
    if not domain or not cookies:
        return 0
    installed = 0
    for name, value in cookies.items():
        if not name:
            continue
        cookiejar.set_cookie(
            http.cookiejar.Cookie(
                version=0,
                name=str(name),
                value=str(value),
                port=None,
                port_specified=False,
                domain=domain,
                domain_specified=True,
                domain_initial_dot=domain.startswith("."),
                path="/",
                path_specified=True,
                secure=secure,
                expires=None,
                discard=True,
                comment=None,
                comment_url=None,
                rest={},
            )
        )
        installed += 1
    return installed


def _playlist_report(failed_entries: list[str]) -> str:
    """List the videos of a playlist that could not be downloaded."""
    lines = [tr("core.media.playlist_failed", count=len(failed_entries))]
    lines += failed_entries[:_MAX_REPORTED_ENTRIES]
    hidden = len(failed_entries) - _MAX_REPORTED_ENTRIES
    if hidden > 0:
        lines.append(tr("core.media.playlist_failed_more", count=hidden))
    return "\n".join(lines)


class _MediaEngineLogger:
    """Routes yt-dlp diagnostics to sanitized application logs and skip/error counters."""

    def __init__(
        self,
        *,
        on_skip: Any,
        on_error_text: Any,
        on_message: Any = None,
    ) -> None:
        self._on_message = on_message or (lambda: None)
        self._on_skip = on_skip
        self._on_error_text = on_error_text

    def debug(self, msg: str) -> None:
        self._on_message()
        if "has already been downloaded" in msg.lower():
            self._on_skip()

    def info(self, msg: str) -> None:
        logger.info("yt-dlp: %s", sanitize_log_text(msg))

    def warning(self, msg: str) -> None:
        logger.warning("yt-dlp warning: %s", sanitize_log_text(msg))

    def error(self, msg: str) -> None:
        clean = sanitize_log_text(msg)
        logger.error("yt-dlp error: %s", clean)
        self._on_error_text(clean)


def build_ytdlp_format_selector(
    mode: str,
    quality_label: str,
    selected_format_id: str | None = None,
) -> str:
    """Build an accurate yt-dlp format selector string (fixing the 720p bug)."""
    if selected_format_id:
        if mode == "audio":
            return f"{selected_format_id}/bestaudio/best"
        return f"{selected_format_id}+bestaudio/{selected_format_id}/best"

    if mode == "audio":
        return "bestaudio/best"

    q_lower = quality_label.lower()
    if "4k" in q_lower or "2160" in q_lower:
        return "bestvideo[height<=2160]+bestaudio/best[height<=2160]/best"
    if "1440" in q_lower or "2k" in q_lower:
        return "bestvideo[height<=1440]+bestaudio/best[height<=1440]/best"
    if "1080" in q_lower:
        return "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best"
    if "720" in q_lower:
        return "bestvideo[height<=720]+bestaudio/best[height<=720]/best"
    if "480" in q_lower:
        return "bestvideo[height<=480]+bestaudio/best[height<=480]/best"
    return "bestvideo+bestaudio/best"


class MediaEngine:
    """yt-dlp wrapper with TLS verification, FFmpeg/FFprobe management, and cleanup."""

    def __init__(
        self,
        paths: AppPaths,
        components: ComponentManager,
        config: CoreConfig = DEFAULT_CONFIG,
    ) -> None:
        self._paths = paths
        self._components = components
        self._config = config

    def download_sync(
        self,
        task: DownloadTask,
        probe: ProbeResult,
        controller: DownloadController,
        *,
        progress_callback: ProgressCallback | None = None,
        item_index: int = 1,
        item_count: int = 1,
    ) -> DownloadTask:
        """Download a media URL synchronously (intended for execution inside a worker thread).

        Only one runs at a time: after Cancel the previous one may still be leaving a silent
        connection, and it must not delete the partial files of its own restart.
        """
        while not _MEDIA_LOCK.acquire(timeout=0.1):
            if controller.is_cancelled:
                raise EngineCancelledError(tr("core.cancelled_by_user"))
        # Unlike the other engine, this one leaves a part here after an error: "Download again"
        # goes on with it, and the cleanup at a later start removes what nobody asked for
        keep = True
        try:
            result = self._download_locked(
                task,
                probe,
                controller,
                progress_callback=progress_callback,
                item_index=item_index,
                item_count=item_count,
            )
            keep = False
            return result
        except EngineCancelledError:
            keep = not controller.wipe_on_cancel
            raise
        finally:
            if not keep:
                cleanup_staging_dir(self._paths, staging_dir_for(self._paths, task.task_id))
            _MEDIA_LOCK.release()

    def _download_locked(
        self,
        task: DownloadTask,
        probe: ProbeResult,
        controller: DownloadController,
        *,
        progress_callback: ProgressCallback | None = None,
        item_index: int = 1,
        item_count: int = 1,
    ) -> DownloadTask:
        """The download itself; see download_sync."""
        url = probe.final_url or task.url
        validated_url = validate_url(
            url,
            allow_private_ips=self._config.allow_private_ips,
            resolve_dns=True,
            via_proxy=proxy_for(url, task.context.proxy) is not None,
        )

        throttler = ProgressThrottler(
            progress_callback,
            controller,
            min_interval_sec=self._config.progress_throttle_sec,
        )
        throttler.reset_clock()

        category = MediaCategory.AUDIO if task.requested_mode == "audio" else MediaCategory.VIDEO
        task.category = category
        task.final_url = validated_url

        root_dir = ensure_category_root_dir(self._paths, category)
        ensure_folder_writable(root_dir)
        staging_dir = create_staging_dir(self._paths, task.task_id)
        for folder in (root_dir, staging_dir):
            ensure_disk_space(folder, min_free_mb=self._config.min_disk_space_mb)

        last_shown = ProgressSnapshot(
            task_id=task.task_id,
            status=TaskStatus.DOWNLOADING,
            message="",
            item_index=item_index,
            item_count=item_count,
        )
        has_told_offline = False

        def _tell_offline() -> None:
            nonlocal has_told_offline
            text = tr("core.progress.offline")
            throttler.emit(
                dataclasses.replace(
                    last_shown,
                    message=text,
                    speed_bps=0.0,
                    eta_seconds=None,
                    is_offline=True,
                    notice=None if has_told_offline else text,
                ),
                force=True,
            )
            has_told_offline = True

        # Ensure verified FFmpeg and FFprobe binaries are available
        status_snapshot = self._components.inspect_status()
        if status_snapshot.ffmpeg_path is not None and status_snapshot.ffprobe_path is not None:
            ffmpeg_location = str(status_snapshot.ffmpeg_path.parent)
        else:
            throttler.emit(
                ProgressSnapshot(
                    task_id=task.task_id,
                    status=TaskStatus.INSPECTING,
                    message=tr("core.media.installing_components"),
                    item_index=item_index,
                    item_count=item_count,
                ),
                force=True,
            )

            def _on_ffmpeg_percent(percent: int) -> None:
                throttler.emit(
                    ProgressSnapshot(
                        task_id=task.task_id,
                        status=TaskStatus.INSPECTING,
                        message=tr("core.media.installing_components"),
                        percent=percent,
                        item_index=item_index,
                        item_count=item_count,
                    )
                )

            monitor = TransferMonitor(
                on_percent=_on_ffmpeg_percent, should_cancel=lambda: controller.is_cancelled
            )
            while True:
                try:
                    ffmpeg_path, _ = self._components.ensure_ffmpeg(monitor)
                    break
                except TransferCancelledError as exc:
                    raise EngineCancelledError(tr("core.cancelled_by_user")) from exc
                except ComponentError as exc:
                    if not wait_for_internet(exc, controller, _tell_offline):
                        raise
            ffmpeg_location = str(ffmpeg_path.parent)

        if status_snapshot.deno_path is None:
            logger.info("Deno runtime not found in PATH; YouTube JS challenges may be limited.")

        skipped_count = 0
        finished_downloads = 0
        last_error_text: str | None = None
        blocked_reason: str | None = None
        disk_full_reason: str | None = None
        stop_reason: str | None = None
        playlist_title = ""
        failed_entries: list[str] = []
        offline_entries = 0
        last_disk_check = time.monotonic()
        final_files: list[Path] = []
        check_urls = not (self._config.allow_private_ips or task.context.proxy)

        def _ssrf_match_filter(info: dict[str, Any], *, incomplete: bool = False) -> None:
            """Block yt-dlp from fetching formats/manifests hosted on private networks."""
            nonlocal blocked_reason
            del incomplete
            if info.get("is_live") or info.get("live_status") == "is_live":
                raise LiveStreamError
            if not check_urls:
                return None
            try:
                validate_media_info_urls(info, allow_private_ips=False)
            except SecurityError as exc:
                blocked_reason = tr("core.media.internal_blocked", error=exc)
                raise yt_dlp.utils.DownloadError(blocked_reason) from exc
            return None

        def _on_skip() -> None:
            nonlocal skipped_count
            skipped_count += 1
            throttler.emit(
                ProgressSnapshot(
                    task_id=task.task_id,
                    status=TaskStatus.SKIPPED,
                    message=tr("core.media.already_exists"),
                    percent=100,
                    item_index=item_index,
                    item_count=item_count,
                ),
                force=True,
            )

        def _on_error_text(msg: str) -> None:
            nonlocal last_error_text
            last_error_text = msg

        def _wait_for_internet(exc: Exception | None) -> bool:
            try:
                return wait_for_internet(exc, controller, _tell_offline)
            except EngineCancelledError as cancelled:
                raise yt_dlp.utils.DownloadCancelled(str(cancelled)) from cancelled

        def _on_entry_error(index: int | None, title: str, exc: Exception) -> bool:
            nonlocal blocked_reason, stop_reason, offline_entries
            _stop_if_cancelled()
            chain = list(error_chain(exc))
            if any(isinstance(e, OSError) and e.errno == errno.ENOSPC for e in chain):
                stop_reason = tr("core.disk.full")
                raise PlaylistStoppedError(stop_reason) from exc
            if blocked_reason is None and _wait_for_internet(exc):
                return True
            reason = blocked_reason or describe_media_error(str(exc))
            blocked_reason = None
            name = sanitize_log_text(title) or tr("core.media.untitled")
            label = f"{index}. {name}" if index else name
            failed_entries.append(f"{label}: {reason}")
            logger.warning("Playlist entry skipped: %s", failed_entries[-1])
            offline = is_network_error(exc)
            offline_entries = offline_entries + 1 if offline else 0
            if offline_entries >= _MAX_OFFLINE_ENTRIES:
                stop_reason = tr("core.media.playlist_interrupted", reason=reason)
                raise PlaylistStoppedError(stop_reason) from exc
            return False

        def _stop_if_cancelled() -> None:
            # yt-dlp logs every retry, so a silent server cannot outlast Cancel for long
            if controller.is_cancelled:
                raise yt_dlp.utils.DownloadCancelled(tr("core.cancelled_by_user"))

        def _check_disk_space() -> None:
            nonlocal last_disk_check, disk_full_reason
            now = time.monotonic()
            if now - last_disk_check < _DISK_RECHECK_INTERVAL_SEC:
                return
            last_disk_check = now
            try:
                ensure_disk_space(staging_dir, min_free_mb=self._config.min_disk_space_mb)
            except InsufficientDiskSpaceError as exc:
                disk_full_reason = str(exc)
                raise yt_dlp.utils.DownloadCancelled(disk_full_reason) from exc

        def _progress_hook(data: dict[str, Any]) -> None:
            nonlocal finished_downloads, offline_entries, playlist_title
            nonlocal last_shown, has_told_offline
            if controller.is_cancelled:
                raise yt_dlp.utils.DownloadCancelled(tr("core.cancelled_by_user"))
            while controller.is_paused:
                if controller.is_cancelled:
                    raise yt_dlp.utils.DownloadCancelled(tr("core.cancelled_by_user"))
                time.sleep(0.2)

            status_str = str(data.get("status") or "")
            if status_str == "downloading":
                _check_disk_space()
                total = data.get("total_bytes") or data.get("total_bytes_estimate")
                downloaded = int(data.get("downloaded_bytes") or 0)
                total_int = (
                    int(total)
                    if isinstance(total, (int, float)) and 0 < total <= MAX_FILE_BYTES
                    else None
                )
                percent = (
                    max(0, min(100, int((downloaded * 100) / total_int)))
                    if total_int
                    else 0
                )
                speed_val = data.get("speed")
                speed_bps = float(speed_val) if isinstance(speed_val, (int, float)) else 0.0
                eta_val = data.get("eta")
                eta_sec = int(eta_val) if isinstance(eta_val, (int, float)) else None

                info_dict = data.get("info_dict") or {}
                title = str(info_dict.get("title") or task.filename or tr("core.media.untitled"))
                short_title = title if len(title) <= 26 else f"{title[:23]}..."
                pl_idx = data.get("playlist_index") or item_index
                pl_cnt = data.get("n_entries") or item_count

                task.downloaded_bytes = downloaded
                if total_int:
                    task.total_bytes = total_int

                last_shown = ProgressSnapshot(
                    task_id=task.task_id,
                    status=TaskStatus.DOWNLOADING,
                    message=f"[{pl_idx}/{pl_cnt}] {short_title}",
                    percent=percent,
                    downloaded_bytes=downloaded,
                    total_bytes=total_int,
                    speed_bps=speed_bps,
                    eta_seconds=eta_sec,
                    active_threads=min(self._config.threads, MAX_MEDIA_FRAGMENT_THREADS),
                    item_index=int(pl_idx) if isinstance(pl_idx, int) else item_index,
                    item_count=int(pl_cnt) if isinstance(pl_cnt, int) else item_count,
                )
                has_told_offline = False
                throttler.emit(last_shown)
            elif status_str == "finished":
                finished_downloads += 1
                if not playlist_title:
                    info_dict = data.get("info_dict") or {}
                    playlist_title = sanitize_log_text(str(info_dict.get("playlist_title") or ""))
                offline_entries = 0
                throttler.emit(
                    ProgressSnapshot(
                        task_id=task.task_id,
                        status=TaskStatus.ASSEMBLING,
                        message=tr("core.media.postprocessing"),
                        percent=100,
                        item_index=item_index,
                        item_count=item_count,
                    ),
                    force=True,
                )

        def _postprocessor_hook(data: dict[str, Any]) -> None:
            if controller.is_cancelled:
                raise yt_dlp.utils.DownloadCancelled(tr("core.cancelled_by_user"))

        def _move_file(source: Path, target: Path) -> Path:
            def tell_about_waiting() -> None:
                text = tr("core.turbo.file_busy", name=target.name)
                throttler.emit(
                    ProgressSnapshot(
                        task_id=task.task_id,
                        status=TaskStatus.ASSEMBLING,
                        message=text,
                        percent=100,
                        item_index=item_index,
                        item_count=item_count,
                        notice=text,
                    ),
                    force=True,
                )

            if not is_same_volume(source, root_dir):
                ensure_disk_space(root_dir, source.stat().st_size)
            moved = promote_staging_file(
                source,
                target,
                validated_url,
                referrer_url=task.context.referer,
                note_dir=staging_dir,
                on_wait=tell_about_waiting,
                check=_stop_if_cancelled,
            )
            final_files.append(moved)
            return moved

        def _sleep(seconds: float) -> None:
            """Wait instead of yt-dlp, which would not notice Cancel meanwhile."""
            deadline = time.monotonic() + seconds
            while (left := deadline - time.monotonic()) > 0:
                _stop_if_cancelled()
                time.sleep(min(left, 0.1))

        def _pause_before_retry(n: int) -> float:
            if _wait_for_internet(None):
                return 0.0
            # The old speed must not stay on the screen
            throttler.emit(dataclasses.replace(last_shown, speed_bps=0.0, eta_seconds=None))
            delay = min(
                self._config.base_retry_delay_sec * 2 ** min(n, _MAX_PAUSE_DOUBLINGS),
                self._config.max_retry_delay_sec,
            )
            _sleep(delay)
            return 0.0

        # Keep "<folder>/<extractor>/<name>" under MAX_PATH; ".part"/".f137" need extra room
        trim_length = max(
            40,
            min(
                180,
                min(map(max_name_length_for_dir, (root_dir, staging_dir)))
                - _EXTRACTOR_DIR_RESERVE,
            ),
        )
        ydl_opts: dict[str, Any] = {
            "outtmpl": str(Path("%(extractor_key)s") / "%(title)s [%(id)s].%(ext)s"),
            "paths": {"home": str(root_dir), "temp": str(staging_dir)},
            "ffmpeg_location": ffmpeg_location,
            "progress_hooks": [_progress_hook],
            "postprocessor_hooks": [_postprocessor_hook],
            "match_filter": _ssrf_match_filter,
            "logger": _MediaEngineLogger(
                on_skip=_on_skip,
                on_error_text=_on_error_text,
                on_message=_stop_if_cancelled,
            ),
            "quiet": True,
            "no_warnings": True,
            "nooverwrites": True,
            "continuedl": True,
            "windowsfilenames": True,
            "trim_file_name": trim_length,
            "socket_timeout": self._config.connect_timeout_sec,
            "retries": self._config.max_retries,
            "fragment_retries": self._config.max_retries,
            "retry_sleep_functions": dict.fromkeys(("http", "fragment"), _pause_before_retry),
            # Without a piece the video is damaged; with True yt-dlp also hides the real reason
            "skip_unavailable_fragments": False,
            "concurrent_fragment_downloads": min(
                self._config.threads, MAX_MEDIA_FRAGMENT_THREADS
            ),
            # Native HLS keeps fragment traffic inside the guarded Python/curl handlers
            "hls_prefer_native": True,
            "format": build_ytdlp_format_selector(
                task.requested_mode,
                task.quality_label,
                task.selected_format_id,
            ),
        }

        if task.context.proxy:
            ydl_opts["proxy"] = task.context.proxy
        http_headers = build_ytdlp_http_headers(task.context.headers, task.context.referer)
        if http_headers:
            ydl_opts["http_headers"] = http_headers

        if category == MediaCategory.VIDEO:
            ydl_opts["merge_output_format"] = "mp4"
        else:
            q_lower = task.quality_label.lower()
            pref_quality = "320" if "320" in q_lower else "192"
            pref_codec = "wav" if "wav" in q_lower else "mp3"
            ydl_opts["postprocessors"] = [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": pref_codec,
                    "preferredquality": pref_quality,
                }
            ]

        task.status = TaskStatus.DOWNLOADING
        throttler.emit(
            ProgressSnapshot(
                task_id=task.task_id,
                status=TaskStatus.DOWNLOADING,
                message=tr("core.media.preparing", index=item_index, count=item_count),
                percent=0,
                item_index=item_index,
                item_count=item_count,
            ),
            force=True,
        )

        processes = ProcessGroup()
        try:
            failures = 0
            while True:
                try:
                    with controller.on_cancel(processes.stop), open_youtube_dl(
                        ydl_opts,
                        enforce_ssrf=check_urls,
                        proxy=task.context.proxy,
                        on_entry_error=_on_entry_error,
                        move_file=_move_file,
                        sleep=_sleep,
                        processes=processes,
                    ) as ydl:
                        if task.context.cookies:
                            apply_context_cookies(
                                ydl.cookiejar, validated_url, task.context.cookies
                            )
                        ydl.download([validated_url])
                    break
                except (yt_dlp.utils.DownloadError, RequestError) as exc:
                    if stop_reason or blocked_reason:
                        raise
                    if _wait_for_internet(exc):
                        failures = 0
                        continue
                    if last_shown.message:
                        raise  # yt-dlp has already tried to go on with the data
                    failures += 1
                    pause = pause_before_next_check(exc, failures, self._config)
                    if pause is None:
                        raise
                    logger.info("The site failed, next try in %.0f s: %s", pause, exc)
                _sleep(pause)
        except yt_dlp.utils.DownloadCancelled as exc:
            if disk_full_reason is not None and not controller.is_cancelled:
                task.status = TaskStatus.FAILED
                task.error_message = disk_full_reason
                raise EngineError(disk_full_reason) from exc
            task.status = TaskStatus.CANCELLED
            task.error_message = tr("core.operation_cancelled")
            raise EngineCancelledError(tr("core.cancelled_by_user")) from exc
        except (yt_dlp.utils.DownloadError, RequestError) as exc:
            if controller.is_cancelled:
                task.status = TaskStatus.CANCELLED
                task.error_message = tr("core.operation_cancelled")
                raise EngineCancelledError(tr("core.cancelled_by_user")) from exc
            task.status = TaskStatus.FAILED
            task.error_message = (
                stop_reason
                or blocked_reason
                or describe_media_error(last_error_text or str(exc))
            )
            logger.error(
                "MediaEngine failed for %s: %s",
                sanitize_url_for_log(validated_url),
                task.error_message,
            )
            raise EngineError(task.error_message) from exc

        existing_outputs = [p for p in final_files if p.is_file()]

        report = _playlist_report(failed_entries) if failed_entries else None
        if existing_outputs:
            primary_file = existing_outputs[-1]
            task.target_path = primary_file
            # A playlist is one row of the history: its own title and the size of all its files
            task.filename = playlist_title.strip()[:_MAX_TITLE_CHARS] or primary_file.name
            # The folder yt-dlp really used, which the check of the link could only foresee
            task.site_key = primary_file.parent.name
            task.downloaded_bytes = sum(p.stat().st_size for p in existing_outputs)
            task.total_bytes = task.downloaded_bytes
            if len(existing_outputs) == 1:
                task.sha256 = compute_file_sha256(primary_file)
            task.status = TaskStatus.COMPLETED
            task.error_message = report
        elif skipped_count > 0:
            task.status = TaskStatus.SKIPPED
            task.error_message = report
        elif finished_downloads > 0:
            # Something was downloaded but post-processing moved it beyond our hooks' view
            task.status = TaskStatus.COMPLETED
            task.error_message = report
        else:
            task.status = TaskStatus.FAILED
            task.error_message = report or tr("core.media.nothing_downloaded")
            logger.warning(
                "MediaEngine produced no files for %s", sanitize_url_for_log(validated_url)
            )
            throttler.emit(
                ProgressSnapshot(
                    task_id=task.task_id,
                    status=TaskStatus.FAILED,
                    message=task.error_message,
                    item_index=item_index,
                    item_count=item_count,
                ),
                force=True,
            )
            raise EngineError(task.error_message)

        throttler.emit(
            ProgressSnapshot(
                task_id=task.task_id,
                status=task.status,
                message=(
                    tr("core.downloaded", name=task.filename)
                    if task.status == TaskStatus.COMPLETED and task.filename
                    else tr("core.media.processing_done")
                ),
                percent=100,
                downloaded_bytes=task.downloaded_bytes,
                total_bytes=task.total_bytes,
                item_index=item_index,
                item_count=item_count,
            ),
            force=True,
        )
        return task

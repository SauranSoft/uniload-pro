"""Universal URL inspector: engine routing, HTTP probing, checksums, and media formats."""

from __future__ import annotations

import logging
import mimetypes
import urllib.parse
from pathlib import Path
from typing import Any, Final

import yt_dlp
from curl_cffi.requests import AsyncSession
from yt_dlp.networking.exceptions import RequestError

from uniload_core.config import (
    DEFAULT_ACCEPT_LANGUAGE,
    DEFAULT_CONFIG,
    MEDIA_SITE_DOMAINS,
    STRICT_SINGLE_THREAD_DOMAINS,
    CoreConfig,
)
from uniload_core.engines.cancellation import run_detached
from uniload_core.engines.media_engine import (
    build_ytdlp_http_headers,
    media_title,
)
from uniload_core.error_text import describe_error, describe_media_error, error_chain
from uniload_core.file_marks import FileMarks, is_html, mime_type, parse_server_checksum
from uniload_core.i18n import tr
from uniload_core.models import (
    EngineKind,
    MediaCategory,
    MediaFormat,
    ProbeResult,
    RequestContext,
)
from uniload_core.netpin import apply_resolve_pins
from uniload_core.security import (
    complete_url,
    extract_filename_from_disposition,
    host_matches_any,
    is_attachment,
    prepare_request_target,
    sanitize_filename,
    sanitize_folder_name,
    sanitize_url_for_log,
    strip_credentials_on_redirect,
    validate_media_info_urls,
    validate_redirect,
    validate_url,
)
from uniload_core.site_session import fill_cookie_jar, identity_headers
from uniload_core.storage import classify_media_category
from uniload_core.system_proxy import as_curl_proxies, proxy_for
from uniload_core.ytdlp_guard import open_youtube_dl

logger = logging.getLogger(__name__)

_REDIRECT_STATUSES: Final[frozenset[int]] = frozenset({301, 302, 303, 307, 308})
# Built-in table only: the Windows registry may name odd extensions for common types
_MIME_TYPES: Final = mimetypes.MimeTypes()
_MIME_EXTENSIONS: Final[dict[str, str]] = {
    "application/gzip": ".gz",
    "application/java-archive": ".jar",
    "application/vnd.android.package-archive": ".apk",
    "application/vnd.apple.mpegurl": ".m3u8",
    "application/vnd.microsoft.portable-executable": ".exe",
    "application/vnd.rar": ".rar",
    "application/x-7z-compressed": ".7z",
    "application/x-bittorrent": ".torrent",
    "application/x-gzip": ".gz",
    "application/x-iso9660-image": ".iso",
    "application/x-mpegurl": ".m3u8",
    "application/x-msdownload": ".exe",
    "application/x-msi": ".msi",
    "application/x-rar-compressed": ".rar",
    "application/x-zip-compressed": ".zip",
    "audio/flac": ".flac",
    "audio/mp4": ".m4a",
    "audio/mpeg": ".mp3",
    "audio/ogg": ".ogg",
    "audio/wav": ".wav",
    "audio/webm": ".weba",
    "audio/x-m4a": ".m4a",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "text/html": ".html",
    "video/mp4": ".mp4",
    "video/x-matroska": ".mkv",
}
# Sent for anything the server does not recognise, e.g. LICENSE or Makefile
_VAGUE_MIME_TYPES: Final[frozenset[str]] = frozenset(
    {"", "application/octet-stream", "binary/octet-stream", "text/plain"}
)
# Playlists of pieces, which only yt-dlp can put together
_STREAM_TYPES: Final[frozenset[str]] = frozenset(
    {"application/vnd.apple.mpegurl", "application/x-mpegurl", "application/dash+xml"}
)
# Extensions of programs on the server: what they send is described by its type
_SCRIPT_SUFFIXES: Final[frozenset[str]] = frozenset(
    {".php", ".asp", ".aspx", ".ashx", ".jsp", ".cgi", ".do", ".action"}
)
_AUDIO_FIRST_HOSTS: Final[frozenset[str]] = frozenset(
    {"soundcloud.com", "music.youtube.com"}
)


class InspectionError(RuntimeError):
    """Raised when a URL cannot be inspected safely."""


class RefusedError(InspectionError):
    """The server answers the check of a link with an error."""

    def __init__(self, status: int, retry_after: str | None) -> None:
        super().__init__(tr("core.inspect.http_rejected", status=status))
        self.status = status
        self.retry_after = retry_after


class WebPageError(InspectionError):
    """The link leads to a web page without a video that can be downloaded."""

    def __init__(self, reason: str, *, is_ordinary_page: bool = True) -> None:
        super().__init__(reason)
        self.is_ordinary_page = is_ordinary_page  # False: a video is there, but not to be had


class _NoMediaError(InspectionError):
    """yt-dlp cannot get a video from an address; the text says why."""

    def __init__(self, reason: str, *, is_ordinary_page: bool) -> None:
        super().__init__(reason)
        self.is_ordinary_page = is_ordinary_page


def _media_site_key(info: dict[str, Any], fallback: str) -> str:
    """Return the folder yt-dlp will use: that of the videos, not of the playlist page.

    YouTube playlists come from "YoutubeTab", but their videos are saved to "Youtube".
    """
    entries = info.get("entries")
    first: dict[str, Any] = {}
    if isinstance(entries, list):
        first = next((entry for entry in entries if isinstance(entry, dict)), {})
    key = str(first.get("ie_key") or info.get("extractor_key") or fallback)
    return sanitize_folder_name("Youtube" if key == "YoutubeTab" else key, fallback=fallback)


def _duration(info: dict[str, Any]) -> float | None:
    seconds = info.get("duration")
    return float(seconds) if isinstance(seconds, (int, float)) and seconds > 0 else None


def derive_site_key(url: str) -> str:
    """Extract a clean folder-safe site key from a URL hostname."""
    host = urllib.parse.urlsplit(url).hostname or "General"
    if host.startswith("www."):
        host = host[4:]
    return sanitize_folder_name(host, fallback="General")


def _extension_for(content_type: str | None) -> str | None:
    """Return the usual extension of a MIME type, or None if the type says nothing."""
    mime = (content_type or "").split(";", 1)[0].strip().lower()
    if mime in _VAGUE_MIME_TYPES:
        return None
    return _MIME_EXTENSIONS.get(mime) or _MIME_TYPES.guess_extension(mime)


def _with_extension(filename: str, content_type: str | None) -> str:
    """Add an extension to a name without one: Windows cannot open "photo", only "photo.jpg"."""
    path, extension = Path(filename), _extension_for(content_type)
    if path.suffix.lower() in _SCRIPT_SUFFIXES and extension and not is_html(content_type):
        return sanitize_filename(f"{path.stem}{extension}")
    if path.suffix:
        return filename
    return sanitize_filename(f"{filename}{extension}") if extension else filename


def derive_filename(
    final_url: str,
    content_disposition: str | None,
    content_type: str | None,
) -> str:
    """Resolve a clean filename from Content-Disposition, URL path, or Content-Type."""
    from_cd = extract_filename_from_disposition(content_disposition)
    if from_cd:
        return _with_extension(from_cd, content_type)

    path_part = urllib.parse.urlsplit(final_url).path
    url_basename = path_part.rsplit("/", 1)[-1] if path_part else ""
    if url_basename:
        return _with_extension(sanitize_filename(url_basename), content_type)
    return sanitize_filename(f"download{_extension_for(content_type) or '.bin'}")


def _is_stream(probe: ProbeResult) -> bool:
    """True for the playlist of an HLS or DASH video, but not for a .m3u list of stations."""
    suffixes = {
        Path(name).suffix.lower()
        for name in (probe.filename, urllib.parse.urlsplit(probe.final_url).path)
    }
    if ".m3u" in suffixes:
        return False
    return bool(suffixes & {".m3u8", ".mpd"}) or mime_type(probe.content_type) in _STREAM_TYPES


def _build_request_headers(
    context: RequestContext,
    *,
    include_range_probe: bool = False,
) -> dict[str, str | None]:
    """Assemble consistent browser headers for a single session identity."""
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
    # Same as in the engine: ask for the file as stored, or its size is unknown
    headers["Accept-Encoding"] = "identity"
    if include_range_probe:
        headers["Range"] = "bytes=0-0"
    return headers


def _extract_ytdlp_formats(info: dict[str, Any]) -> list[MediaFormat]:
    """Convert raw yt-dlp format entries into clean MediaFormat options for UI selection.

    yt-dlp lists them from the worst to the best, so the last one of a size is offered.
    """
    raw_formats = info.get("formats")
    if not isinstance(raw_formats, list):
        return []

    best_by_size: dict[int, MediaFormat] = {}
    audio_formats: list[MediaFormat] = []

    for fmt in raw_formats:
        if not isinstance(fmt, dict):
            continue
        fmt_id = str(fmt.get("format_id") or "").strip()
        if not fmt_id:
            continue

        vcodec = fmt.get("vcodec")
        acodec = fmt.get("acodec")
        ext = str(fmt.get("ext") or "mp4").lower()
        height = fmt.get("height")
        width = fmt.get("width")
        fps = fmt.get("fps")
        abr = fmt.get("abr")
        filesize = fmt.get("filesize")
        filesize_approx = fmt.get("filesize_approx")

        has_video = isinstance(vcodec, str) and vcodec != "none"
        has_audio = isinstance(acodec, str) and acodec != "none"

        if has_video and isinstance(height, int) and height > 0:
            # "720p" is the short side: a vertical video of 720x1280 has it as well
            size = min(height, width) if isinstance(width, int) and width > 0 else height
            fps_int = int(round(fps)) if isinstance(fps, (int, float)) and fps > 0 else None
            fps_tag = f" {fps_int}fps" if fps_int and fps_int >= 48 else ""
            label = f"{size}p{fps_tag} ({ext.upper()})"
            candidate = MediaFormat(
                format_id=fmt_id,
                label=label,
                ext=ext,
                category=MediaCategory.VIDEO,
                height=height,
                width=width if isinstance(width, int) else None,
                fps=float(fps) if isinstance(fps, (int, float)) else None,
                abr_kbps=float(abr) if isinstance(abr, (int, float)) else None,
                vcodec=vcodec,
                acodec=acodec if isinstance(acodec, str) else None,
                filesize_bytes=filesize if isinstance(filesize, int) else None,
                filesize_approx_bytes=(
                    filesize_approx if isinstance(filesize_approx, int) else None
                ),
            )
            known = best_by_size.get(size)
            if known is None or (candidate.fps or 0.0) >= (known.fps or 0.0):
                best_by_size[size] = candidate
        elif has_audio and not has_video:
            abr_val = float(abr) if isinstance(abr, (int, float)) and abr > 0 else None
            abr_text = f"{int(round(abr_val))} kbps" if abr_val else "Audio"
            audio_formats.append(
                MediaFormat(
                    format_id=fmt_id,
                    label=tr("core.inspect.audio_format", bitrate=abr_text, ext=ext.upper()),
                    ext=ext,
                    category=MediaCategory.AUDIO,
                    abr_kbps=abr_val,
                    acodec=acodec if isinstance(acodec, str) else None,
                    filesize_bytes=filesize if isinstance(filesize, int) else None,
                    filesize_approx_bytes=(
                        filesize_approx if isinstance(filesize_approx, int) else None
                    ),
                )
            )

    sorted_video = [best_by_size[size] for size in sorted(best_by_size, reverse=True)]
    sorted_audio = sorted(audio_formats, key=lambda item: item.abr_kbps or 0.0, reverse=True)[:4]
    return [*sorted_video, *sorted_audio]


class LinkInspector:
    """Probes URLs before downloading to choose the right engine, folder, and formats."""

    def __init__(self, config: CoreConfig = DEFAULT_CONFIG) -> None:
        self._config = config

    def is_known_media_host(self, url: str) -> bool:
        """Return True if the URL hostname belongs to a known media platform."""
        hostname = urllib.parse.urlsplit(url).hostname
        return host_matches_any(hostname, MEDIA_SITE_DOMAINS)

    async def inspect(
        self,
        raw_url: str,
        *,
        context: RequestContext | None = None,
        requested_mode: str = "video",
        fetch_media_formats: bool = True,
    ) -> ProbeResult:
        """Inspect a URL safely and return a structured ProbeResult.

        fetch_media_formats controls only the (slow) format listing for known media
        hosts. Unknown hosts that answer with an HTML page are always offered to yt-dlp,
        so batch imports and "start before probe finished" never save a web page
        instead of the video it embeds.
        """
        ctx = context or RequestContext(impersonate=self._config.impersonate_profile)
        raw_url = complete_url(raw_url)
        validated_url = await run_detached(
            validate_url,
            raw_url,
            allow_private_ips=self._config.allow_private_ips,
            resolve_dns=True,
            via_proxy=proxy_for(raw_url, ctx.proxy) is not None,
        )

        if self.is_known_media_host(validated_url):
            return await self._probe_media_url(
                validated_url,
                ctx,
                requested_mode=requested_mode,
                fetch_formats=fetch_media_formats,
            )

        http_result = await self._probe_direct_http(validated_url, ctx)

        # A web page is never what somebody wants to have as a file, but it may have a video
        if is_html(http_result.content_type) and not http_result.is_attachment:
            return await self._probe_media_on_page(
                http_result.final_url,
                ctx,
                requested_mode=requested_mode,
            )
        if _is_stream(http_result):
            try:
                return await self._probe_media_on_page(
                    http_result.final_url, ctx, requested_mode=requested_mode
                )
            except WebPageError as exc:
                raise InspectionError(str(exc.__cause__ or exc)) from exc
        return http_result

    async def _probe_direct_http(
        self,
        validated_url: str,
        context: RequestContext,
    ) -> ProbeResult:
        """Probe a direct HTTP/HTTPS resource with manual SSRF-safe redirect checks."""
        current_url = validated_url
        async with AsyncSession(
            impersonate=context.impersonate or self._config.impersonate_profile,
        ) as session:
            fill_cookie_jar(session.cookies.jar, context.cookies)
            probe_headers = _build_request_headers(context, include_range_probe=True)
            status_code, resp_headers, final_url = await self._send_probe_request(
                session,
                current_url,
                probe_headers,
                own_proxy=context.proxy,
            )

            # Retry without Range if server rejects single-byte range probe (416/400/501)
            if status_code in {400, 416, 501}:
                plain_headers = _build_request_headers(context, include_range_probe=False)
                status_code, resp_headers, final_url = await self._send_probe_request(
                    session,
                    final_url,
                    plain_headers,
                    own_proxy=context.proxy,
                )

        lowered = {k.lower(): v for k, v in resp_headers.items()}
        if status_code >= 400:
            raise RefusedError(status_code, lowered.get("retry-after"))

        content_type = lowered.get("content-type")
        content_disposition = lowered.get("content-disposition")
        marks = FileMarks.of_reply(status_code, lowered)
        total_bytes = marks.size
        # Status 200 to a Range probe proves server ignored Range; keep single-threaded
        supports_ranges = status_code == 206 and total_bytes is not None
        checksum_algo, checksum_value = parse_server_checksum(lowered)

        filename = derive_filename(final_url, content_disposition, content_type)
        category = classify_media_category(filename, content_type=content_type)
        # The site of the link itself: after a redirect it is often a nameless storage server
        site_key = derive_site_key(validated_url)
        final_host = urllib.parse.urlsplit(final_url).hostname
        is_strict_host = host_matches_any(final_host, STRICT_SINGLE_THREAD_DOMAINS)

        requires_single = (
            not supports_ranges
            or total_bytes is None
            or total_bytes < self._config.min_split_size_bytes
            or is_strict_host
        )

        logger.info(
            "HTTP probe ok: url=%s size=%s ranges=%s category=%s",
            sanitize_url_for_log(final_url),
            total_bytes,
            supports_ranges,
            category.value,
        )

        return ProbeResult(
            source_url=validated_url,
            final_url=final_url,
            engine=EngineKind.TURBO,
            category=category,
            filename=filename,
            site_key=site_key,
            content_type=content_type,
            total_bytes=total_bytes,
            supports_ranges=supports_ranges,
            etag=marks.etag,
            last_modified=marks.modified,
            server_checksum_algo=checksum_algo,
            server_checksum_value=checksum_value,
            requires_single_thread=requires_single,
            is_attachment=is_attachment(content_disposition),
        )

    async def _send_probe_request(
        self,
        session: AsyncSession,
        start_url: str,
        headers: dict[str, str | None],
        *,
        own_proxy: str | None = None,
    ) -> tuple[int, dict[str, str], str]:
        """Follow redirects manually while validating every hop and streaming zero body."""
        current_url = start_url
        hop_headers = dict(headers)
        for _ in range(self._config.max_redirects + 1):
            proxy = proxy_for(current_url, own_proxy)
            current_url, pins = await run_detached(
                prepare_request_target,
                current_url,
                allow_private_ips=self._config.allow_private_ips,
                via_proxy=proxy is not None,
            )
            apply_resolve_pins(session, pins)
            async with session.stream(
                "GET",
                current_url,
                headers=hop_headers,
                allow_redirects=False,
                timeout=self._config.probe_timeout_sec,
                verify=True,
                proxies=as_curl_proxies(proxy),
            ) as resp:
                status_code = int(resp.status_code)
                resp_headers = {
                    key: value for key, value in resp.headers.items() if value is not None
                }
                if status_code in _REDIRECT_STATUSES:
                    location = resp.headers.get("location")
                    if not location:
                        return status_code, resp_headers, current_url
                    next_url = await run_detached(
                        validate_redirect,
                        current_url,
                        location,
                        allow_private_ips=self._config.allow_private_ips,
                        via_proxy=proxy is not None,
                    )
                    hop_headers = strip_credentials_on_redirect(
                        hop_headers, current_url, next_url
                    )
                    current_url = next_url
                    continue
                return status_code, resp_headers, current_url

        raise InspectionError(tr("core.too_many_redirects"))

    async def _probe_media_url(
        self,
        validated_url: str,
        context: RequestContext,
        *,
        requested_mode: str,
        fetch_formats: bool,
    ) -> ProbeResult:
        """Probe a media platform URL using yt-dlp without downloading files."""
        hostname = urllib.parse.urlsplit(validated_url).hostname
        default_category = (
            MediaCategory.AUDIO
            if requested_mode == "audio" or host_matches_any(hostname, _AUDIO_FIRST_HOSTS)
            else MediaCategory.VIDEO
        )
        site_key = derive_site_key(validated_url)

        if not fetch_formats:
            return ProbeResult(
                source_url=validated_url,
                final_url=validated_url,
                engine=EngineKind.MEDIA,
                category=default_category,
                filename=sanitize_filename(site_key, fallback="media"),
                site_key=site_key,
            )

        try:
            info = await run_detached(self._extract_ytdlp_info_sync, validated_url, context)
        except _NoMediaError:
            info = None  # The download will ask again and tell the reason
        if not info:
            return ProbeResult(
                source_url=validated_url,
                final_url=validated_url,
                engine=EngineKind.MEDIA,
                category=default_category,
                filename=sanitize_filename(site_key, fallback="media"),
                site_key=site_key,
            )

        extractor_key = _media_site_key(info, site_key)
        title = str(info.get("title") or extractor_key).strip()
        is_playlist = info.get("_type") == "playlist" or isinstance(info.get("entries"), list)
        entries = info.get("entries")
        playlist_count = len(entries) if isinstance(entries, list) else None
        formats = _extract_ytdlp_formats(info)

        has_video_formats = any(f.category == MediaCategory.VIDEO for f in formats)
        category = (
            MediaCategory.AUDIO
            if requested_mode == "audio" or (formats and not has_video_formats)
            else MediaCategory.VIDEO
        )
        ext = "mp3" if category == MediaCategory.AUDIO else "mp4"
        filename = sanitize_filename(f"{title}.{ext}", fallback=f"media.{ext}")

        return ProbeResult(
            source_url=validated_url,
            final_url=str(info.get("webpage_url") or validated_url),
            engine=EngineKind.MEDIA,
            category=category,
            filename=filename,
            site_key=extractor_key,
            title=title,
            duration_sec=_duration(info),
            formats=formats,
            is_playlist=is_playlist,
            playlist_count=playlist_count,
        )

    async def _probe_media_on_page(
        self,
        url: str,
        context: RequestContext,
        *,
        requested_mode: str,
    ) -> ProbeResult:
        """Look for a video on a web page; raise WebPageError with the reason without one."""
        try:
            info = await run_detached(self._extract_ytdlp_info_sync, url, context)
        except _NoMediaError as exc:
            if exc.is_ordinary_page:
                raise WebPageError(tr("core.inspect.page_without_video")) from exc
            raise WebPageError(
                tr("core.inspect.page_video_failed", reason=exc), is_ordinary_page=False
            ) from exc

        formats = _extract_ytdlp_formats(info)
        if not formats and not info.get("entries") and not info.get("url"):
            raise WebPageError(tr("core.inspect.page_without_video"))

        title = media_title(info, context) or derive_site_key(url)
        category = (
            MediaCategory.AUDIO if requested_mode == "audio" else MediaCategory.VIDEO
        )
        ext = "mp3" if category == MediaCategory.AUDIO else "mp4"
        return ProbeResult(
            source_url=url,
            final_url=str(info.get("webpage_url") or url),
            engine=EngineKind.MEDIA,
            category=category,
            filename=sanitize_filename(f"{title}.{ext}", fallback=f"media.{ext}"),
            site_key=_media_site_key(info, derive_site_key(url)),
            title=title,
            duration_sec=_duration(info),
            formats=formats,
            is_playlist=info.get("_type") == "playlist",
        )

    def _extract_ytdlp_info_sync(
        self,
        url: str,
        context: RequestContext,
    ) -> dict[str, Any]:
        """Run yt-dlp metadata extraction synchronously inside a worker thread."""
        ydl_opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "extract_flat": "in_playlist",
            "socket_timeout": self._config.probe_timeout_sec,
            "retries": 2,
        }
        if context.proxy:
            ydl_opts["proxy"] = context.proxy
        http_headers = build_ytdlp_http_headers(
            context.headers, context.referer, context.user_agent
        )
        if http_headers:
            ydl_opts["http_headers"] = http_headers

        enforce = not (self._config.allow_private_ips or context.proxy)
        try:
            with open_youtube_dl(ydl_opts, enforce_ssrf=enforce, proxy=context.proxy) as ydl:
                fill_cookie_jar(ydl.cookiejar, context.cookies)
                extracted = ydl.extract_info(url, download=False)
        except (yt_dlp.utils.DownloadError, RequestError) as exc:
            logger.info("yt-dlp probe declined %s: %s", sanitize_url_for_log(url), exc)
            is_ordinary_page = any(
                isinstance(cause, yt_dlp.utils.UnsupportedError) for cause in error_chain(exc)
            )
            raise _NoMediaError(
                describe_media_error(str(exc)), is_ordinary_page=is_ordinary_page
            ) from exc
        except OSError as exc:
            raise InspectionError(
                tr("core.inspect.media_network_error", error=describe_error(exc))
            ) from exc

        if not isinstance(extracted, dict):
            raise _NoMediaError(tr("media.error.unsupported"), is_ordinary_page=True)
        # Defense in depth: also reject extracted format/manifest URLs on private networks
        if enforce:
            validate_media_info_urls(extracted, allow_private_ips=False)
        return extracted

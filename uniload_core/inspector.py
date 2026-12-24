"""Universal URL inspector: engine routing, HTTP probing, checksums, and media formats."""

from __future__ import annotations

import base64
import binascii
import logging
import mimetypes
import re
import urllib.parse
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

import yt_dlp
from curl_cffi.requests import AsyncSession

from uniload_core.config import (
    DEFAULT_ACCEPT_LANGUAGE,
    DEFAULT_CONFIG,
    MEDIA_SITE_DOMAINS,
    STRICT_SINGLE_THREAD_DOMAINS,
    CoreConfig,
)
from uniload_core.engines.cancellation import run_detached
from uniload_core.engines.media_engine import apply_context_cookies, build_ytdlp_http_headers
from uniload_core.error_text import describe_error
from uniload_core.i18n import tr
from uniload_core.models import (
    EngineKind,
    MediaCategory,
    MediaFormat,
    ProbeResult,
    RequestContext,
)
from uniload_core.netpin import apply_resolve_pins, apply_scoped_cookies
from uniload_core.security import (
    SecurityError,
    extract_filename_from_disposition,
    host_matches_any,
    is_content_encoded,
    prepare_request_target,
    sanitize_filename,
    sanitize_folder_name,
    sanitize_url_for_log,
    strip_credentials_on_redirect,
    validate_media_info_urls,
    validate_redirect,
    validate_url,
)
from uniload_core.storage import classify_media_category
from uniload_core.ytdlp_guard import open_youtube_dl

logger = logging.getLogger(__name__)

_REDIRECT_STATUSES: Final[frozenset[int]] = frozenset({301, 302, 303, 307, 308})
_CONTENT_RANGE_RE: Final[re.Pattern[str]] = re.compile(
    r"^bytes\s+(\d+)-(\d+)/(\d+|\*)$",
    re.IGNORECASE,
)
_REPR_DIGEST_RE: Final[re.Pattern[str]] = re.compile(
    r"(sha-?256|sha-?512|md5)\s*=\s*:([A-Za-z0-9+/=]+):",
    re.IGNORECASE,
)
_LEGACY_DIGEST_RE: Final[re.Pattern[str]] = re.compile(
    r"(sha-?256|sha-?512|md5)\s*=\s*([A-Za-z0-9+/=]+)",
    re.IGNORECASE,
)
_HEX_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-fA-F]+$")
# Built-in table only: the Windows registry may name odd extensions for common types
_MIME_TYPES: Final = mimetypes.MimeTypes()
_MIME_EXTENSIONS: Final[dict[str, str]] = {
    "application/gzip": ".gz",
    "application/java-archive": ".jar",
    "application/vnd.android.package-archive": ".apk",
    "application/vnd.microsoft.portable-executable": ".exe",
    "application/vnd.rar": ".rar",
    "application/x-7z-compressed": ".7z",
    "application/x-bittorrent": ".torrent",
    "application/x-gzip": ".gz",
    "application/x-iso9660-image": ".iso",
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
_AUDIO_FIRST_HOSTS: Final[frozenset[str]] = frozenset(
    {"soundcloud.com", "music.youtube.com"}
)


class InspectionError(RuntimeError):
    """Raised when a URL cannot be inspected safely."""


def _decode_digest_to_hex(raw_value: str, expected_hex_len: int) -> str | None:
    """Convert either raw hex or base64 digest into normalized lowercase hex."""
    cleaned = raw_value.strip().strip('"').strip(":")
    if not cleaned:
        return None
    if len(cleaned) == expected_hex_len and _HEX_RE.match(cleaned):
        return cleaned.lower()
    try:
        decoded = base64.b64decode(cleaned, validate=True)
    except (binascii.Error, ValueError):
        return None
    hex_val = decoded.hex().lower()
    return hex_val if len(hex_val) == expected_hex_len else None


def parse_server_checksum(headers: Mapping[str, str]) -> tuple[str | None, str | None]:
    """Extract integrity checksum (algorithm, lowercase_hex) from standard HTTP headers."""
    lowered = {k.lower(): v for k, v in headers.items()}

    # 1. RFC 9530 Repr-Digest (e.g. sha-256=:base64:)
    repr_digest = lowered.get("repr-digest")
    if repr_digest:
        for algo_raw, b64_val in _REPR_DIGEST_RE.findall(repr_digest):
            algo = algo_raw.lower().replace("-", "")
            exp_len = {"sha256": 64, "sha512": 128, "md5": 32}.get(algo, 0)
            hex_val = _decode_digest_to_hex(b64_val, exp_len)
            if hex_val:
                return algo, hex_val

    # 2. Cloud storage explicit SHA-256 headers
    for header_name in ("x-amz-checksum-sha256", "x-checksum-sha256"):
        val = lowered.get(header_name)
        if val:
            hex_val = _decode_digest_to_hex(val, 64)
            if hex_val:
                return "sha256", hex_val

    # 3. Legacy RFC 3230 Digest header
    legacy_digest = lowered.get("digest")
    if legacy_digest:
        for algo_raw, b64_val in _LEGACY_DIGEST_RE.findall(legacy_digest):
            algo = algo_raw.lower().replace("-", "")
            exp_len = {"sha256": 64, "sha512": 128, "md5": 32}.get(algo, 0)
            hex_val = _decode_digest_to_hex(b64_val, exp_len)
            if hex_val:
                return algo, hex_val

    # 4. Legacy RFC 1864 Content-MD5 (non-security transport check)
    content_md5 = lowered.get("content-md5")
    if content_md5:
        hex_val = _decode_digest_to_hex(content_md5, 32)
        if hex_val:
            return "md5", hex_val

    return None, None


def parse_positive_int(raw_value: str | None) -> int | None:
    """Parse a strictly positive integer from a header value."""
    if not raw_value:
        return None
    try:
        parsed = int(raw_value.strip())
    except ValueError:
        return None
    return parsed if parsed > 0 else None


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


def _derive_site_key(url: str) -> str:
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
    if Path(filename).suffix:
        return filename
    extension = _extension_for(content_type)
    return sanitize_filename(f"{filename}{extension}") if extension else filename


def _derive_filename(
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


def _build_request_headers(
    context: RequestContext,
    *,
    include_range_probe: bool = False,
) -> dict[str, str]:
    """Assemble consistent browser headers for a single session identity."""
    headers: dict[str, str] = {
        "Accept": "*/*",
        "Accept-Language": DEFAULT_ACCEPT_LANGUAGE,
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
    """Convert raw yt-dlp format entries into clean MediaFormat options for UI selection."""
    raw_formats = info.get("formats")
    if not isinstance(raw_formats, list):
        return []

    video_best_by_height: dict[int, MediaFormat] = {}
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
            fps_int = int(round(fps)) if isinstance(fps, (int, float)) and fps > 0 else None
            fps_tag = f" {fps_int}fps" if fps_int and fps_int >= 48 else ""
            label = f"{height}p{fps_tag} ({ext.upper()})"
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
            existing = video_best_by_height.get(height)
            if existing is None or (candidate.fps or 0.0) > (existing.fps or 0.0):
                video_best_by_height[height] = candidate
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

    sorted_video = [
        video_best_by_height[h] for h in sorted(video_best_by_height.keys(), reverse=True)
    ]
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
        validated_url = await run_detached(
            validate_url,
            raw_url,
            allow_private_ips=self._config.allow_private_ips,
            resolve_dns=True,
        )

        if self.is_known_media_host(validated_url):
            return await self._probe_media_url(
                validated_url,
                ctx,
                requested_mode=requested_mode,
                fetch_formats=fetch_media_formats,
            )

        http_result = await self._probe_direct_http(validated_url, ctx)

        # If server returned an HTML webpage instead of a direct file, test yt-dlp extractors
        mime = (http_result.content_type or "").split(";", 1)[0].strip().lower()
        is_html_page = mime in {"text/html", "application/xhtml+xml"}
        if is_html_page:
            media_probe = await self._try_probe_media_fallback(
                http_result.final_url,
                ctx,
                requested_mode=requested_mode,
            )
            if media_probe is not None:
                return media_probe

        return http_result

    async def _probe_direct_http(
        self,
        validated_url: str,
        context: RequestContext,
    ) -> ProbeResult:
        """Probe a direct HTTP/HTTPS resource with manual SSRF-safe redirect checks."""
        current_url = validated_url
        proxies: Any = (
            {"http": context.proxy, "https": context.proxy} if context.proxy else None
        )

        async with AsyncSession(
            impersonate=context.impersonate or self._config.impersonate_profile,
            proxies=proxies,
        ) as session:
            apply_scoped_cookies(session, validated_url, context.cookies)
            probe_headers = _build_request_headers(context, include_range_probe=True)
            status_code, resp_headers, final_url = await self._send_probe_request(
                session,
                current_url,
                probe_headers,
                via_proxy=bool(context.proxy),
            )

            # Retry without Range if server rejects single-byte range probe (416/400/501)
            if status_code in {400, 416, 501}:
                plain_headers = _build_request_headers(context, include_range_probe=False)
                status_code, resp_headers, final_url = await self._send_probe_request(
                    session,
                    final_url,
                    plain_headers,
                    via_proxy=bool(context.proxy),
                )

        if status_code >= 400:
            raise InspectionError(tr("core.inspect.http_rejected", status=status_code))

        lowered = {k.lower(): v for k, v in resp_headers.items()}
        content_type = lowered.get("content-type")
        content_disposition = lowered.get("content-disposition")
        etag = lowered.get("etag")
        last_modified = lowered.get("last-modified")
        checksum_algo, checksum_value = parse_server_checksum(lowered)

        supports_ranges = False
        total_bytes: int | None = None

        if status_code == 206:
            content_range = lowered.get("content-range", "")
            range_match = _CONTENT_RANGE_RE.match(content_range.strip())
            if range_match and range_match.group(3) != "*":
                total_bytes = parse_positive_int(range_match.group(3))
                supports_ranges = total_bytes is not None
            else:
                total_bytes = None
                supports_ranges = False
        else:
            # Status 200 to a Range probe proves server ignored Range; keep single-threaded
            total_bytes = parse_positive_int(lowered.get("content-length"))
            supports_ranges = False

        if is_content_encoded(lowered.get("content-encoding")):
            # Compressed anyway: size, ranges and checksums describe the packed bytes
            total_bytes = None
            supports_ranges = False
            checksum_algo = checksum_value = None

        filename = _derive_filename(final_url, content_disposition, content_type)
        category = classify_media_category(filename, content_type=content_type)
        # The site of the link itself: after a redirect it is often a nameless storage server
        site_key = _derive_site_key(validated_url)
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
            etag=etag,
            last_modified=last_modified,
            server_checksum_algo=checksum_algo,
            server_checksum_value=checksum_value,
            requires_single_thread=requires_single,
        )

    async def _send_probe_request(
        self,
        session: AsyncSession,
        start_url: str,
        headers: dict[str, str],
        *,
        via_proxy: bool = False,
    ) -> tuple[int, dict[str, str], str]:
        """Follow redirects manually while validating every hop and streaming zero body."""
        current_url = start_url
        hop_headers = dict(headers)
        for _ in range(self._config.max_redirects + 1):
            current_url, pins = await run_detached(
                prepare_request_target,
                current_url,
                allow_private_ips=self._config.allow_private_ips,
                via_proxy=via_proxy,
            )
            apply_resolve_pins(session, pins)
            async with session.stream(
                "GET",
                current_url,
                headers=hop_headers,
                allow_redirects=False,
                timeout=self._config.probe_timeout_sec,
                verify=True,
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
        site_key = _derive_site_key(validated_url)

        if not fetch_formats:
            return ProbeResult(
                source_url=validated_url,
                final_url=validated_url,
                engine=EngineKind.MEDIA,
                category=default_category,
                filename=sanitize_filename(site_key, fallback="media"),
                site_key=site_key,
            )

        info = await run_detached(
            self._extract_ytdlp_info_sync,
            validated_url,
            context,
        )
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
            formats=formats,
            is_playlist=is_playlist,
            playlist_count=playlist_count,
        )

    async def _try_probe_media_fallback(
        self,
        url: str,
        context: RequestContext,
        *,
        requested_mode: str,
    ) -> ProbeResult | None:
        """Attempt yt-dlp extraction on an unknown HTML page; ignore generic web pages."""
        try:
            info = await run_detached(self._extract_ytdlp_info_sync, url, context)
        except (InspectionError, SecurityError):
            return None

        if not info:
            return None

        extractor_key = str(info.get("extractor_key") or "").lower()
        formats = _extract_ytdlp_formats(info)
        if extractor_key == "generic" and not formats:
            return None

        title = str(info.get("title") or _derive_site_key(url)).strip()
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
            site_key=_media_site_key(info, _derive_site_key(url)),
            title=title,
            formats=formats,
            is_playlist=info.get("_type") == "playlist",
        )

    def _extract_ytdlp_info_sync(
        self,
        url: str,
        context: RequestContext,
    ) -> dict[str, Any] | None:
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
        http_headers = build_ytdlp_http_headers(context.headers, context.referer)
        if http_headers:
            ydl_opts["http_headers"] = http_headers

        enforce = not (self._config.allow_private_ips or context.proxy)
        try:
            with open_youtube_dl(ydl_opts, enforce_ssrf=enforce, proxy=context.proxy) as ydl:
                if context.cookies:
                    apply_context_cookies(ydl.cookiejar, url, context.cookies)
                extracted = ydl.extract_info(url, download=False)
        except yt_dlp.utils.DownloadError as exc:
            logger.info("yt-dlp probe declined %s: %s", sanitize_url_for_log(url), exc)
            return None
        except OSError as exc:
            raise InspectionError(
                tr("core.inspect.media_network_error", error=describe_error(exc))
            ) from exc

        if not isinstance(extracted, dict):
            return None
        # Defense in depth: also reject extracted format/manifest URLs on private networks
        if enforce:
            validate_media_info_urls(extracted, allow_private_ips=False)
        return extracted

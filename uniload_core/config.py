"""Core immutable configuration and domain rules for UniLoad Pro."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

APP_NAME: Final[str] = "UniLoad Pro"
APP_VERSION_NUMBER: Final[str] = "16.0.0"
# "beta.1", "rc.1", or "" for the final release
APP_PRERELEASE: Final[str] = ""
APP_FULL_VERSION: Final[str] = APP_VERSION_NUMBER + (f"-{APP_PRERELEASE}" if APP_PRERELEASE else "")
APP_VERSION: Final[str] = f"UniLoad Pro v{APP_FULL_VERSION} Universal"
APP_DATA_DIR_NAME: Final[str] = "UniLoadPro"
APP_DEVELOPER: Final[str] = "Саурансофт"
APP_COPYRIGHT_YEAR: Final[int] = 2026

# Multi-threaded download and anti-DDoS pacing defaults
DEFAULT_THREADS: Final[int] = 8
MIN_THREADS: Final[int] = 1
# Per-file connection ceiling the user may choose (IDM-class tools stop at 32). Above the
# warning threshold many servers treat the traffic as abuse; the UI says so.
MAX_THREADS: Final[int] = 32
THREADS_WARNING_THRESHOLD: Final[int] = 16
# yt-dlp fragment concurrency stays at or below this: video sites throttle bursts harder
MAX_MEDIA_FRAGMENT_THREADS: Final[int] = 16
# Segment count used by every release before 14.0 (threads were fixed at 8); needed to
# recognise part files left by those versions when a download is resumed.
LEGACY_SEGMENT_THREADS: Final[int] = 8
MIN_SPLIT_SIZE_BYTES: Final[int] = 8 * 1024 * 1024  # 8 MiB threshold before splitting
SEGMENT_STAGGER_DELAY_SEC: Final[float] = 0.20
CHUNK_SIZE_BYTES: Final[int] = 256 * 1024  # 256 KiB for responsive pause/cancel
MAX_RETRIES: Final[int] = 5
BASE_RETRY_DELAY_SEC: Final[float] = 2.0
MAX_RETRY_DELAY_SEC: Final[float] = 30.0

# Network timeouts and redirect limits
CONNECT_TIMEOUT_SEC: Final[float] = 20.0
PROBE_TIMEOUT_SEC: Final[float] = 20.0
SOCK_READ_TIMEOUT_SEC: Final[float] = 60.0
# If the server can continue the file, a new connection costs nothing
STALL_TIMEOUT_SEC: Final[float] = 20.0
# The download goes on after a break, so a silent server need not be waited for long
COMPONENT_DOWNLOAD_TIMEOUT_SEC: Final[float] = 60.0
MAX_REDIRECTS: Final[int] = 10
PROGRESS_THROTTLE_SEC: Final[float] = 0.20  # Max ~5 UI updates/sec for NVDA smoothness

# Storage, logging, and safety limits
MIN_DISK_SPACE_MB: Final[int] = 500
LOG_MAX_BYTES: Final[int] = 5 * 1024 * 1024  # 5 MiB per rotated log file
LOG_BACKUP_COUNT: Final[int] = 3
MAX_IMPORT_FILE_BYTES: Final[int] = 5 * 1024 * 1024
MAX_IMPORT_URLS: Final[int] = 5000
MAX_URL_LENGTH: Final[int] = 8192
MAX_FILENAME_LENGTH: Final[int] = 180
MAX_FFMPEG_ARCHIVE_BYTES: Final[int] = 300 * 1024 * 1024
MAX_FFMPEG_BINARY_BYTES: Final[int] = 250 * 1024 * 1024

# Browser impersonation defaults for curl_cffi
DEFAULT_IMPERSONATE: Final[str] = "chrome"
IMPERSONATE_PROFILES: Final[tuple[str, ...]] = ("chrome", "edge", "safari")
DEFAULT_ACCEPT_LANGUAGE: Final[str] = "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7"

# Quality label meaning "best available". Labels are also parsed for numbers (720, 320) and
# "wav", so this language-neutral value selects the best formats and the default audio codec.
QUALITY_BEST: Final[str] = "best"

# HTTP status classification
PERMANENT_HTTP_ERROR_CODES: Final[frozenset[int]] = frozenset(
    {400, 401, 403, 404, 405, 410, 451}
)
RATE_LIMIT_HTTP_CODES: Final[frozenset[int]] = frozenset({429, 503})

# File extensions for automatic Explorer folder routing in both engines
AUDIO_EXTENSIONS: Final[frozenset[str]] = frozenset(
    {
        ".mp3",
        ".flac",
        ".wav",
        ".m4a",
        ".aac",
        ".ogg",
        ".opus",
        ".wma",
        ".aiff",
        ".alac",
    }
)

VIDEO_EXTENSIONS: Final[frozenset[str]] = frozenset(
    {
        ".mp4",
        ".mkv",
        ".webm",
        ".mov",
        ".avi",
        ".wmv",
        ".flv",
        ".m4v",
        ".ts",
        ".mpg",
        ".mpeg",
    }
)

# Known media platforms used as fast hints before deeper yt-dlp inspection
MEDIA_SITE_DOMAINS: Final[frozenset[str]] = frozenset(
    {
        "youtube.com",
        "youtu.be",
        "music.youtube.com",
        "tiktok.com",
        "instagram.com",
        "vk.com",
        "vkvideo.ru",
        "rutube.ru",
        "vimeo.com",
        "dzen.ru",
        "soundcloud.com",
        "twitch.tv",
        "dailymotion.com",
        "x.com",
        "twitter.com",
        "reddit.com",
        "bilibili.com",
    }
)

# Hosts that aggressively throttle or corrupt multi-connection Range requests
STRICT_SINGLE_THREAD_DOMAINS: Final[frozenset[str]] = frozenset(
    {
        "drive.google.com",
        "docs.google.com",
        "mega.nz",
        "disk.yandex.ru",
        "disk.yandex.com",
        "cloud.mail.ru",
    }
)

# Pinned FFmpeg builds (BtbN month-end release, kept long-term). The SHA-256 values are part
# of the program itself, so a replaced archive on the server is rejected. A future engine
# update channel only has to ship a new FfmpegPin.
@dataclass(frozen=True, slots=True)
class FfmpegPin:
    """One pinned FFmpeg archive: download URL and its expected SHA-256."""

    url: str
    sha256: str


_FFMPEG_RELEASE_BASE: Final[str] = (
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-11-30-12-45"
)
FFMPEG_PINNED_VERSION: Final[str] = "n9.1-7-gb19b76de55"
_FFMPEG_WIN64: Final[FfmpegPin] = FfmpegPin(
    url=f"{_FFMPEG_RELEASE_BASE}/ffmpeg-n9.1-7-gb19b76de55-win64-gpl-9.1.zip",
    sha256="9eed0a1d7afe36f2ecb44c03104a545c62ef87cc017f7d862ea18bffe0204a14",
)
_FFMPEG_WINARM64: Final[FfmpegPin] = FfmpegPin(
    url=f"{_FFMPEG_RELEASE_BASE}/ffmpeg-n9.1-7-gb19b76de55-winarm64-gpl-9.1.zip",
    sha256="aacf1a4bb73a3da118361d0a7e02dc9a3ebbd805b9218994b1a1cfad2579b73f",
)
FFMPEG_PINS_BY_ARCH: Final[dict[str, tuple[FfmpegPin, ...]]] = {
    "amd64": (_FFMPEG_WIN64,),
    # x64 build runs under Windows-on-ARM emulation as a fallback
    "arm64": (_FFMPEG_WINARM64, _FFMPEG_WIN64),
}

# Pinned Deno (JavaScript runtime yt-dlp uses for YouTube). Same rule as FFmpeg: the
# SHA-256 is part of the program; these values match the .sha256sum files Deno publishes.
DENO_PINNED_VERSION: Final[str] = "2.9.10"
_DENO_RELEASE_BASE: Final[str] = "https://github.com/denoland/deno/releases/download/v2.9.10"
DENO_PINS_BY_ARCH: Final[dict[str, tuple[FfmpegPin, ...]]] = {
    "amd64": (
        FfmpegPin(
            url=f"{_DENO_RELEASE_BASE}/deno-x86_64-pc-windows-msvc.zip",
            sha256="a450f28de01bcad49005eb4a1963883e871c19a0a1f642292882e5d079f3482d",
        ),
    ),
    "arm64": (
        FfmpegPin(
            url=f"{_DENO_RELEASE_BASE}/deno-aarch64-pc-windows-msvc.zip",
            sha256="e596785f62cff5b634258f31b09bb13dc4ed5d545e8a6daad387d48821ca009f",
        ),
    ),
}
MAX_DENO_ARCHIVE_BYTES: Final[int] = 150 * 1024 * 1024
MAX_DENO_BINARY_BYTES: Final[int] = 300 * 1024 * 1024

# yt-dlp updates: the release's "yt-dlp" archive (pure Python, includes yt_dlp_ejs), checked
# against SHA2-256SUMS signed with the key in uniload_core/trust_keys.py
YTDLP_LATEST_RELEASE_API: Final[str] = (
    "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"
)
YTDLP_RELEASE_DOWNLOAD_BASE: Final[str] = "https://github.com/yt-dlp/yt-dlp/releases/download"
YTDLP_ARCHIVE_ASSET: Final[str] = "yt-dlp"
MAX_YTDLP_ARCHIVE_BYTES: Final[int] = 60 * 1024 * 1024
MAX_YTDLP_UNPACKED_BYTES: Final[int] = 150 * 1024 * 1024
MAX_YTDLP_SMALL_FILE_BYTES: Final[int] = 1024 * 1024


@dataclass(frozen=True, slots=True)
class CoreConfig:
    """Immutable runtime configuration container for future settings override."""

    threads: int = DEFAULT_THREADS
    min_split_size_bytes: int = MIN_SPLIT_SIZE_BYTES
    segment_stagger_delay_sec: float = SEGMENT_STAGGER_DELAY_SEC
    chunk_size_bytes: int = CHUNK_SIZE_BYTES
    max_retries: int = MAX_RETRIES
    base_retry_delay_sec: float = BASE_RETRY_DELAY_SEC
    max_retry_delay_sec: float = MAX_RETRY_DELAY_SEC
    connect_timeout_sec: float = CONNECT_TIMEOUT_SEC
    probe_timeout_sec: float = PROBE_TIMEOUT_SEC
    sock_read_timeout_sec: float = SOCK_READ_TIMEOUT_SEC
    stall_timeout_sec: float = STALL_TIMEOUT_SEC
    component_download_timeout_sec: float = COMPONENT_DOWNLOAD_TIMEOUT_SEC
    max_redirects: int = MAX_REDIRECTS
    progress_throttle_sec: float = PROGRESS_THROTTLE_SEC
    min_disk_space_mb: int = MIN_DISK_SPACE_MB
    impersonate_profile: str = DEFAULT_IMPERSONATE
    # For the automated tests, which serve files from 127.0.0.1. Nothing in the program turns
    # it on: no setting, no command-line option, no environment variable.
    allow_private_ips: bool = False


DEFAULT_CONFIG: Final[CoreConfig] = CoreConfig()

# Program updates (Sauransoft): every GitHub release carries manifest.json + manifest.json.sig,
# signed with the key in trust_keys.py; "latest" always points at the newest release.
# None hides the "check for updates" command.
UPDATE_SITE_BASE: Final[str | None] = (
    "https://github.com/SauranSoft/uniload-pro/releases/latest/download"
)
MAX_APP_INSTALLER_BYTES: Final[int] = 400 * 1024 * 1024

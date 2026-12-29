"""Typed domain models shared across engines, inspector, storage, database, and UI."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from uuid import uuid4

from uniload_core.config import DEFAULT_IMPERSONATE, QUALITY_BEST


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(UTC).isoformat()


class EngineKind(StrEnum):
    """Supported download engine identifiers."""

    TURBO = "turbo"
    MEDIA = "media"


class MediaCategory(StrEnum):
    """Logical file destination categories matching Windows Explorer folders."""

    VIDEO = "video"
    AUDIO = "audio"
    FILE = "file"


class TaskStatus(StrEnum):
    """Lifecycle states of a download task."""

    PENDING = "pending"
    INSPECTING = "inspecting"
    DOWNLOADING = "downloading"
    PAUSED = "paused"
    ASSEMBLING = "assembling"
    COMPLETED = "completed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"
    FAILED = "failed"


class SavedData(StrEnum):
    """What an unfinished download has left in its temporary folder."""

    NONE = "none"
    PART = "part"  # The server can be asked for the rest
    FINISHED = "finished"  # The whole, checked file: it only has to get to its folder


@dataclass(frozen=True, slots=True)
class SiteCookie:
    """A cookie of the browser. A domain with a dot in front includes the subdomains."""

    name: str
    value: str = field(repr=False)
    domain: str
    path: str = "/"
    secure: bool = False
    expires: int | None = None


@dataclass(slots=True)
class RequestContext:
    """What a server needs to know besides the link itself."""

    cookies: tuple[SiteCookie, ...] = field(default=(), repr=False)
    headers: dict[str, str] = field(default_factory=dict)
    referer: str | None = None
    # Title of the page with the video, for streams that have no name of their own
    title: str | None = None
    # The download comes from the browser: its cookies are read when it starts
    from_browser: bool = False
    user_agent: str | None = None
    impersonate: str = DEFAULT_IMPERSONATE
    proxy: str | None = None


@dataclass(frozen=True, slots=True)
class MediaFormat:
    """Single downloadable format or size variant reported by a server."""

    format_id: str
    label: str
    ext: str
    category: MediaCategory
    height: int | None = None
    width: int | None = None
    fps: float | None = None
    abr_kbps: float | None = None
    vcodec: str | None = None
    acodec: str | None = None
    filesize_bytes: int | None = None
    filesize_approx_bytes: int | None = None
    url: str | None = None


@dataclass(slots=True)
class ProbeResult:
    """Structured inspection report produced before a download starts."""

    source_url: str
    final_url: str
    engine: EngineKind
    category: MediaCategory
    filename: str
    site_key: str
    title: str | None = None
    duration_sec: float | None = None
    content_type: str | None = None
    total_bytes: int | None = None
    supports_ranges: bool = False
    etag: str | None = None
    last_modified: str | None = None
    server_checksum_algo: str | None = None
    server_checksum_value: str | None = None
    formats: list[MediaFormat] = field(default_factory=list)
    is_playlist: bool = False
    playlist_count: int | None = None
    requires_single_thread: bool = False
    is_attachment: bool = False  # The server asks to save the reply, even if it is a page


@dataclass(frozen=True, slots=True)
class ProgressSnapshot:
    """Throttled progress update emitted to UI adapters and logs."""

    task_id: str
    status: TaskStatus
    message: str
    percent: int = 0
    downloaded_bytes: int = 0
    total_bytes: int | None = None
    speed_bps: float = 0.0
    eta_seconds: int | None = None
    active_threads: int = 1
    item_index: int = 1
    item_count: int = 1
    # The download goes on by itself when the computer is online again
    is_offline: bool = False
    # An event the user has to hear about even though the download goes on
    notice: str | None = None


@dataclass(slots=True)
class DownloadTask:
    """Persistent task entity stored in SQLite and processed by engines."""

    url: str
    task_id: str = field(default_factory=lambda: uuid4().hex)
    final_url: str | None = None
    engine: EngineKind = EngineKind.TURBO
    category: MediaCategory = MediaCategory.FILE
    status: TaskStatus = TaskStatus.PENDING
    filename: str = ""
    site_key: str = ""
    target_path: Path | None = None
    staging_dir: Path | None = None
    quality_label: str = QUALITY_BEST
    selected_format_id: str | None = None
    requested_mode: str = "video"
    total_bytes: int | None = None
    downloaded_bytes: int = 0
    etag: str | None = None
    last_modified: str | None = None
    sha256: str | None = None
    error_message: str | None = None
    # Place among the waiting downloads; the smallest one is next
    queue_order: int | None = None
    # Set if the browser has handed the download over: the page, "" if unknown, and its title
    page_url: str | None = None
    page_title: str | None = None
    context: RequestContext = field(default_factory=RequestContext)
    # Not stored: the reason of the failure would stop the next downloads as well
    blocks_queue: bool = False
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)


@dataclass(slots=True)
class BatchSummary:
    """Aggregated outcome counters for a batch of download tasks."""

    success: int = 0
    skipped: int = 0
    failed: int = 0
    # Playlists among them where some of the videos could not be downloaded
    partial: int = 0
    # Files among them whose size the server did not tell
    unverified: int = 0
    cancelled_items: int = 0
    cancelled: bool = False

    @property
    def total(self) -> int:
        """Return total number of processed items."""
        return self.success + self.skipped + self.failed + self.cancelled_items

    def add(self, task: DownloadTask) -> None:
        """Count one more finished download."""
        has_note, is_file = bool(task.error_message), task.engine is EngineKind.TURBO
        if task.status is TaskStatus.COMPLETED:
            self.success += 1
            self.partial += has_note and not is_file
            self.unverified += has_note and is_file
        elif task.status is TaskStatus.SKIPPED:
            self.skipped += 1
            self.partial += has_note
        elif task.status is TaskStatus.CANCELLED:
            self.cancelled_items += 1
        else:
            self.failed += 1

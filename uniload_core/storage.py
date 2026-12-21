"""Storage management: Windows Explorer folders, staging, atomic moves, disk checks, logs."""

from __future__ import annotations

import ctypes
import errno
import logging
import os
import shutil
import sys
import uuid
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Final

from uniload_core.config import (
    APP_DATA_DIR_NAME,
    AUDIO_EXTENSIONS,
    LOG_BACKUP_COUNT,
    LOG_MAX_BYTES,
    MIN_DISK_SPACE_MB,
    VIDEO_EXTENSIONS,
)
from uniload_core.i18n import tr
from uniload_core.models import MediaCategory
from uniload_core.security import (
    ensure_path_within_base,
    redact_urls_multiline,
    sanitize_filename,
    sanitize_folder_name,
    sanitize_log_text,
    write_zone_identifier,
)

logger = logging.getLogger(__name__)

# Official Windows KNOWNFOLDERID GUIDs (Microsoft Learn: Knownfolders.h)
_FOLDERID_DOWNLOADS: Final[str] = "{374DE290-123F-4565-9164-39C4925E467B}"
_FOLDERID_MUSIC: Final[str] = "{4BD8D571-6D19-48D3-BE97-422220080E43}"
_FOLDERID_VIDEOS: Final[str] = "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}"

_WINERROR_NOT_SAME_DEVICE: Final[int] = 17
_MAX_COLLISION_ATTEMPTS: Final[int] = 10_000
_LOG_HANDLER_MARKER: Final[str] = "_uniload_rotating_handler"
# Stay under classic MAX_PATH (260) so files work without the LongPathsEnabled policy
# and remain usable in Explorer; leave room for " (NNNN)" collision suffixes.
_MAX_SAFE_PATH_CHARS: Final[int] = 250
_COLLISION_SUFFIX_RESERVE: Final[int] = 8
_MIN_NAME_CHARS: Final[int] = 40


class StorageError(OSError):
    """Base error for filesystem and storage operations."""


class InsufficientDiskSpaceError(StorageError):
    """Raised when the target volume lacks free space for safe download and assembly."""


@dataclass(frozen=True, slots=True)
class AppPaths:
    """Resolved application runtime directories and Windows Explorer destinations."""

    data_dir: Path
    logs_dir: Path
    staging_dir: Path
    bin_dir: Path
    db_path: Path
    videos_dir: Path
    music_dir: Path
    downloads_dir: Path
    # Root for "other files"; None keeps the classic Downloads\UniLoad location
    files_dir: Path | None = None


def _get_windows_known_folder(folder_guid: str) -> Path | None:
    """Resolve a redirected Windows Explorer folder via SHGetKnownFolderPath."""
    if sys.platform != "win32":
        return None

    guid_bytes = uuid.UUID(folder_guid).bytes_le
    guid_buffer = (ctypes.c_ubyte * 16).from_buffer_copy(guid_bytes)
    path_ptr = ctypes.c_void_p()

    try:
        shell32 = ctypes.windll.shell32
        ole32 = ctypes.windll.ole32
        shell32.SHGetKnownFolderPath.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        shell32.SHGetKnownFolderPath.restype = ctypes.c_long
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        ole32.CoTaskMemFree.restype = None

        hresult = shell32.SHGetKnownFolderPath(
            ctypes.byref(guid_buffer),
            0,
            None,
            ctypes.byref(path_ptr),
        )
        if hresult == 0 and path_ptr.value:
            resolved = ctypes.wstring_at(path_ptr.value)
            if resolved:
                return Path(resolved)
    except (AttributeError, OSError, ValueError) as exc:
        logger.warning("SHGetKnownFolderPath failed for %s: %s", folder_guid, exc)
    finally:
        if path_ptr.value:
            try:
                ctypes.windll.ole32.CoTaskMemFree(path_ptr)
            except (AttributeError, OSError) as exc:
                logger.debug("CoTaskMemFree cleanup warning: %s", exc)

    return None


def get_explorer_folder(category: MediaCategory) -> Path:
    """Return the user's actual Explorer directory for Videos, Music, or Downloads."""
    home = Path.home()
    if category == MediaCategory.VIDEO:
        return _get_windows_known_folder(_FOLDERID_VIDEOS) or (home / "Videos")
    if category == MediaCategory.AUDIO:
        return _get_windows_known_folder(_FOLDERID_MUSIC) or (home / "Music")
    return _get_windows_known_folder(_FOLDERID_DOWNLOADS) or (home / "Downloads")


def get_local_data_dir() -> Path:
    """Return the user-private local application data directory (%LOCALAPPDATA%)."""
    if sys.platform == "win32":
        local_app_data = os.getenv("LOCALAPPDATA")
        if local_app_data:
            base = Path(local_app_data) / APP_DATA_DIR_NAME
        else:
            base = Path.home() / "AppData" / "Local" / APP_DATA_DIR_NAME
    else:
        xdg_data = os.getenv("XDG_DATA_HOME")
        if xdg_data:
            base = Path(xdg_data) / APP_DATA_DIR_NAME
        else:
            base = Path.home() / ".local" / "share" / APP_DATA_DIR_NAME

    base.mkdir(parents=True, exist_ok=True)
    return base


def initialize_app_paths(base_data_dir: Path | None = None) -> AppPaths:
    """Create and return all core directories required by UniLoad Pro."""
    data_dir = (base_data_dir or get_local_data_dir()).resolve()
    logs_dir = data_dir / "logs"
    staging_dir = data_dir / "staging"
    bin_dir = data_dir / "bin"
    db_path = data_dir / "state.db"

    for directory in (data_dir, logs_dir, staging_dir, bin_dir):
        directory.mkdir(parents=True, exist_ok=True)

    return AppPaths(
        data_dir=data_dir,
        logs_dir=logs_dir,
        staging_dir=staging_dir,
        bin_dir=bin_dir,
        db_path=db_path,
        videos_dir=get_explorer_folder(MediaCategory.VIDEO),
        music_dir=get_explorer_folder(MediaCategory.AUDIO),
        downloads_dir=get_explorer_folder(MediaCategory.FILE),
    )


def classify_media_category(
    filename: str,
    *,
    content_type: str | None = None,
) -> MediaCategory:
    """Classify a file into VIDEO, AUDIO, or FILE by extension and MIME type."""
    suffix = Path(filename).suffix.lower()
    if suffix in AUDIO_EXTENSIONS:
        return MediaCategory.AUDIO
    if suffix in VIDEO_EXTENSIONS:
        return MediaCategory.VIDEO

    if content_type:
        mime = content_type.split(";", 1)[0].strip().lower()
        if mime.startswith("audio/"):
            return MediaCategory.AUDIO
        if mime.startswith("video/"):
            return MediaCategory.VIDEO

    return MediaCategory.FILE


def get_category_root_dir(paths: AppPaths, category: MediaCategory) -> Path:
    """Return the root destination directory for a given file category."""
    if category == MediaCategory.VIDEO:
        return paths.videos_dir
    if category == MediaCategory.AUDIO:
        return paths.music_dir
    if paths.files_dir is not None:
        return paths.files_dir
    return paths.downloads_dir / "UniLoad"


def apply_folder_overrides(
    paths: AppPaths,
    *,
    video_dir: Path | None,
    music_dir: Path | None,
    files_dir: Path | None,
) -> AppPaths:
    """Return paths whose download roots follow the user's folders (None = Windows default)."""
    return replace(
        paths,
        videos_dir=video_dir or get_explorer_folder(MediaCategory.VIDEO),
        music_dir=music_dir or get_explorer_folder(MediaCategory.AUDIO),
        files_dir=files_dir,
    )


def ensure_category_root_dir(paths: AppPaths, category: MediaCategory) -> Path:
    """Create the root folder of a category, explaining clearly when it is unreachable."""
    root_dir = get_category_root_dir(paths, category)
    try:
        root_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise StorageError(tr("storage.error.folder_unavailable", path=root_dir)) from exc
    return root_dir


def prepare_target_directory(
    paths: AppPaths,
    category: MediaCategory,
    site_key: str,
) -> Path:
    """Create and validate a category/source destination folder safely."""
    root_dir = ensure_category_root_dir(paths, category)

    safe_site = sanitize_folder_name(site_key, fallback="General")
    target_dir = ensure_path_within_base(root_dir, root_dir / safe_site)
    target_dir.mkdir(parents=True, exist_ok=True)
    return target_dir


def max_name_length_for_dir(target_dir: Path) -> int:
    """Return how many characters a file name may use in target_dir under MAX_PATH."""
    budget = _MAX_SAFE_PATH_CHARS - len(str(target_dir.resolve())) - 1 - _COLLISION_SUFFIX_RESERVE
    return max(_MIN_NAME_CHARS, budget)


def resolve_unique_target_path(
    target_dir: Path,
    raw_filename: str,
    *,
    expected_size: int | None = None,
    verify_existing: Callable[[Path], bool] | None = None,
) -> tuple[Path, bool]:
    """Resolve a safe target path without silently overwriting different files.

    Returns (target_path, already_complete). If a file with the same name and exact
    expected size already exists (and verify_existing, when given, confirms it is the
    same content), already_complete is True so the caller can skip it.
    Otherwise, appends ' (1)', ' (2)', etc. to avoid clobbering existing data.
    The name is shortened when needed so the full path stays under MAX_PATH.
    """
    name_limit = min(180, max_name_length_for_dir(target_dir))
    safe_name = sanitize_filename(raw_filename, max_length=name_limit)
    candidate = ensure_path_within_base(target_dir, target_dir / safe_name)

    if not candidate.exists():
        return candidate, False

    if (
        expected_size is not None
        and expected_size > 0
        and candidate.is_file()
        and candidate.stat().st_size == expected_size
        and (verify_existing is None or verify_existing(candidate))
    ):
        return candidate, True

    stem = candidate.stem
    suffix = candidate.suffix
    for counter in range(1, _MAX_COLLISION_ATTEMPTS + 1):
        numbered_name = sanitize_filename(
            f"{stem} ({counter}){suffix}",
            max_length=name_limit + _COLLISION_SUFFIX_RESERVE,
        )
        numbered_path = ensure_path_within_base(target_dir, target_dir / numbered_name)
        if not numbered_path.exists():
            return numbered_path, False

    raise StorageError(f"Too many filename collisions for {safe_name} in {target_dir}")


def ensure_disk_space(
    directory: Path,
    expected_bytes: int | None = None,
    *,
    multiplier: int = 1,
    min_free_mb: int = MIN_DISK_SPACE_MB,
) -> None:
    """Verify the filesystem hosting directory has enough free space."""
    probe_dir = directory
    while not probe_dir.exists() and probe_dir.parent != probe_dir:
        probe_dir = probe_dir.parent

    usage = shutil.disk_usage(probe_dir)
    min_floor_bytes = max(0, min_free_mb) * 1024 * 1024
    task_bytes = max(0, expected_bytes or 0) * max(1, multiplier)
    required_bytes = max(min_floor_bytes, task_bytes + (64 * 1024 * 1024))

    if usage.free < required_bytes:
        free_mb = usage.free / (1024 * 1024)
        req_mb = required_bytes / (1024 * 1024)
        raise InsufficientDiskSpaceError(
            tr("core.disk.insufficient", free_mb=f"{free_mb:.1f}", required_mb=f"{req_mb:.1f}")
        )


def create_staging_dir(paths: AppPaths, task_id: str) -> Path:
    """Create an isolated staging directory for a single task inside staging_dir."""
    safe_task_id = sanitize_folder_name(task_id, fallback=uuid.uuid4().hex)
    task_staging = ensure_path_within_base(paths.staging_dir, paths.staging_dir / safe_task_id)
    task_staging.mkdir(parents=True, exist_ok=True)
    return task_staging


def cleanup_staging_dir(paths: AppPaths, staging_dir: Path | None) -> None:
    """Safely remove a task staging directory after verifying it stays inside staging_dir."""
    if staging_dir is None:
        return
    try:
        verified = ensure_path_within_base(paths.staging_dir, staging_dir)
    except ValueError as exc:
        logger.error("Refused to delete staging dir outside boundary: %s", exc)
        return

    if verified.exists():
        try:
            shutil.rmtree(verified)
        except OSError as exc:
            logger.warning("Failed to remove staging directory %s: %s", verified.name, exc)


def cleanup_orphaned_staging(paths: AppPaths, active_task_ids: set[str]) -> int:
    """Remove leftover staging folders not linked to any active or paused task."""
    removed_count = 0
    if not paths.staging_dir.exists():
        return 0

    for entry in paths.staging_dir.iterdir():
        if entry.name in active_task_ids:
            continue
        try:
            verified = ensure_path_within_base(paths.staging_dir, entry)
            if verified.is_dir():
                shutil.rmtree(verified)
                removed_count += 1
            elif verified.is_file():
                verified.unlink()
                removed_count += 1
        except (OSError, ValueError) as exc:
            logger.warning("Could not remove orphaned staging item %s: %s", entry.name, exc)

    if removed_count > 0:
        logger.info("Removed %d orphaned staging item(s).", removed_count)
    return removed_count


def promote_staging_file(
    staged_file: Path,
    target_path: Path,
    source_url: str,
    *,
    referrer_url: str | None = None,
) -> Path:
    """Move a completed file from staging to target with Zone.Identifier ADS.

    Never overwrites: if a file appeared at target_path meanwhile (another program or a
    parallel task), the next free " (N)" name is used and returned instead.
    """
    if not staged_file.is_file():
        raise StorageError(f"Staged file does not exist: {staged_file}")

    target_path.parent.mkdir(parents=True, exist_ok=True)
    write_zone_identifier(staged_file, source_url, referrer_url=referrer_url)

    try:
        return _rename_no_clobber(staged_file, target_path)
    except OSError as exc:
        is_cross_device = (
            exc.errno == errno.EXDEV
            or getattr(exc, "winerror", None) == _WINERROR_NOT_SAME_DEVICE
        )
        if not is_cross_device:
            raise StorageError(f"Failed to move file into place: {exc}") from exc

    # Cross-volume safe move: copy to sibling temp file, attach MotW ADS, then rename
    sibling_tmp = target_path.parent / f".uniload_tmp_{uuid.uuid4().hex}"
    try:
        with staged_file.open("rb") as src, sibling_tmp.open("wb") as dst:
            shutil.copyfileobj(src, dst, length=1024 * 1024)
        write_zone_identifier(sibling_tmp, source_url, referrer_url=referrer_url)
        final_path = _rename_no_clobber(sibling_tmp, target_path)
    except OSError as exc:
        if sibling_tmp.exists():
            try:
                sibling_tmp.unlink()
            except OSError as cleanup_exc:
                logger.debug("Temporary sibling cleanup warning: %s", cleanup_exc)
        raise StorageError(f"Cross-volume move failed for {target_path.name}: {exc}") from exc

    try:
        staged_file.unlink()
    except OSError as exc:
        logger.warning("Could not delete staged copy %s after move: %s", staged_file.name, exc)

    return final_path


def _rename_no_clobber(source: Path, target_path: Path) -> Path:
    """Rename source to target_path, picking a free numbered name if target exists."""
    candidate = target_path
    for _ in range(_MAX_COLLISION_ATTEMPTS):
        if candidate.exists():
            candidate, _complete = resolve_unique_target_path(candidate.parent, candidate.name)
        try:
            if sys.platform == "win32":
                os.rename(source, candidate)  # Fails with FileExistsError instead of replacing
            else:
                os.link(source, candidate)  # Atomic create-if-absent on POSIX
                source.unlink()
            return candidate
        except FileExistsError:
            continue
    raise StorageError(f"Too many filename collisions for {target_path.name}")


class _SanitizingLogFilter(logging.Filter):
    """Sanitize log records to prevent log injection and redact URL tokens."""

    _formatter = logging.Formatter()

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            record.msg = sanitize_log_text(rendered)
            record.args = None
        except (TypeError, ValueError):
            record.msg = sanitize_log_text(str(record.msg))
            record.args = None

        # Tracebacks (logger.exception) bypass msg; render and redact them up front
        if record.exc_info:
            if not record.exc_text:
                record.exc_text = self._formatter.formatException(record.exc_info)
            record.exc_info = None
        if record.exc_text:
            record.exc_text = redact_urls_multiline(record.exc_text)
        if record.stack_info:
            record.stack_info = redact_urls_multiline(record.stack_info)
        return True


def close_logging() -> None:
    """Flush, close, and detach UniLoad's rotating file handler to release file locks."""
    root_logger = logging.getLogger()
    for existing in list(root_logger.handlers):
        if getattr(existing, _LOG_HANDLER_MARKER, False):
            root_logger.removeHandler(existing)
            with suppress(OSError):
                existing.flush()
            with suppress(OSError):
                existing.close()


def setup_logging(logs_dir: Path, *, level: int = logging.INFO) -> Path:
    """Configure rotating UTF-8 file logging with automatic URL token redaction."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_file = (logs_dir / "uniload.log").resolve()

    root_logger = logging.getLogger()
    root_logger.setLevel(level)

    for existing in list(root_logger.handlers):
        if getattr(existing, _LOG_HANDLER_MARKER, False):
            existing_path = getattr(existing, "baseFilename", None)
            if existing_path and Path(existing_path).resolve() == log_file:
                return log_file
            root_logger.removeHandler(existing)
            with suppress(OSError):
                existing.flush()
            with suppress(OSError):
                existing.close()

    handler = RotatingFileHandler(
        filename=log_file,
        maxBytes=LOG_MAX_BYTES,
        backupCount=LOG_BACKUP_COUNT,
        encoding="utf-8",
    )
    handler.setLevel(level)
    handler.setFormatter(
        logging.Formatter("%(asctime)s | %(levelname)-8s | %(name)s | %(message)s")
    )
    handler.addFilter(_SanitizingLogFilter())
    setattr(handler, _LOG_HANDLER_MARKER, True)
    root_logger.addHandler(handler)
    return log_file

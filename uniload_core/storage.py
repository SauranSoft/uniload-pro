"""Storage management: Windows Explorer folders, staging, atomic moves, disk checks, logs."""

from __future__ import annotations

import ctypes
import errno
import json
import logging
import os
import shutil
import sys
import time
import uuid
from collections.abc import Callable, Iterable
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
# Access denied, sharing violation, lock violation: usually an antivirus reads a new file
_BUSY_WINERRORS: Final[frozenset[int]] = frozenset({5, 32, 33})
_BUSY_RETRY_SEC: Final[float] = 15.0
_BUSY_CLEANUP_SEC: Final[float] = 3.0
_BUSY_POLL_SEC: Final[float] = 0.5
_COPY_BUFFER_BYTES: Final[int] = 1024 * 1024
# A file on its way to a folder on another disk, and the note about it in the staging folder
_COPY_PREFIX: Final[str] = ".uniload_tmp_"
_COPY_NOTE: Final[str] = "copy.json"
# How long the program hopes that the disk with an unfinished copy is connected again
_COPY_NOTE_MAX_AGE_SEC: Final[float] = 30 * 24 * 3600.0
# Copies being written right now; the cleanup must not take them for unfinished ones
_copies_in_progress: set[Path] = set()
# Left free on the disk on top of what a download of known size needs
_SPACE_RESERVE_BYTES: Final[int] = 64 * 1024 * 1024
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


class FolderUnavailableError(StorageError):
    """Raised when the download folder is missing or does not accept files."""


def is_disk_full(exc: BaseException) -> bool:
    """True if a file could not be written because the disk is full."""
    return isinstance(exc, OSError) and exc.errno in {errno.ENOSPC, errno.EDQUOT}


def _is_busy(exc: OSError) -> bool:
    """True if another program may have the file open."""
    winerror = getattr(exc, "winerror", None)
    if winerror is None:  # open() of Python on Windows tells only "access denied"
        return sys.platform == "win32" and exc.errno == errno.EACCES
    return winerror in _BUSY_WINERRORS


def retry_while_busy[T](
    action: Callable[[], T],
    *,
    seconds: float = _BUSY_RETRY_SEC,
    on_wait: Callable[[], None] | None = None,
    check: Callable[[], None] | None = None,
) -> T:
    """Repeat a file operation for a while if another program keeps the file open.

    `check` is called before every new try and ends the waiting by raising an error.
    """
    deadline = time.monotonic() + seconds
    while True:
        try:
            return action()
        except OSError as exc:
            if not _is_busy(exc) or time.monotonic() >= deadline:
                raise
            logger.info("File is in use, trying again: %s", exc)
        if check is not None:
            check()
        if on_wait is not None:
            on_wait()
            on_wait = None
        time.sleep(_BUSY_POLL_SEC)


def write_atomically(path: Path, text: str, *, wait: bool = True) -> None:
    """Replace a small file so that a power failure leaves the old or the new text whole.

    Without waiting for the disk it can also leave the file damaged.
    """
    temporary = path.with_name(f"{path.name}.tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        if wait:
            os.fsync(handle.fileno())
    retry_while_busy(lambda: os.replace(temporary, path))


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
        raise FolderUnavailableError(
            tr("storage.error.folder_unavailable", path=root_dir)
        ) from exc
    return root_dir


def unreachable_folder(folders: Iterable[Path | None]) -> Path | None:
    """Return the first of the user's folders whose disk is not connected.

    A folder that is only missing on its disk is created with the next download.
    """
    for folder in folders:
        if folder is not None and not folder.exists() and not Path(folder.anchor).exists():
            return folder
    return None


def write_test_file(folder: Path) -> None:
    """Raise OSError if files cannot be created in a folder."""
    path = folder / f".uniload_write_test_{uuid.uuid4().hex}"
    # O_TEMPORARY: Windows deletes the file itself as soon as it is closed
    flags = os.O_CREAT | os.O_EXCL | os.O_RDWR | getattr(os, "O_TEMPORARY", 0)
    os.close(os.open(path, flags, 0o600))
    with suppress(OSError):
        path.unlink()


def ensure_folder_writable(folder: Path) -> None:
    """Find out before a download, not after it, that the folder does not accept files."""
    try:
        write_test_file(folder)
    except OSError as exc:
        if is_disk_full(exc):
            raise InsufficientDiskSpaceError(tr("core.disk.full")) from exc
        logger.warning("No write access to %s: %s", folder, exc)
        raise FolderUnavailableError(tr("storage.error.read_only", path=folder)) from exc


def prepare_target_directory(
    paths: AppPaths,
    category: MediaCategory,
    site_key: str,
) -> Path:
    """Create and validate a category/source destination folder safely."""
    root_dir = ensure_category_root_dir(paths, category)

    safe_site = sanitize_folder_name(site_key, fallback="General")
    target_dir = ensure_path_within_base(root_dir, root_dir / safe_site)
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise FolderUnavailableError(tr("storage.error.read_only", path=root_dir)) from exc
    ensure_folder_writable(target_dir)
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

    raise StorageError(tr("storage.error.name_taken", name=safe_name))


def ensure_disk_space(
    directory: Path,
    expected_bytes: int | None = None,
    *,
    multiplier: int = 1,
    min_free_mb: int = MIN_DISK_SPACE_MB,
) -> None:
    """Verify the filesystem hosting directory has enough free space.

    min_free_mb applies when the size is unknown; otherwise the size and a small reserve do.
    """
    probe_dir = directory
    while not probe_dir.exists() and probe_dir.parent != probe_dir:
        probe_dir = probe_dir.parent

    usage = shutil.disk_usage(probe_dir)
    if expected_bytes is None:
        required_bytes = max(max(0, min_free_mb) * 1024 * 1024, _SPACE_RESERVE_BYTES)
    else:
        required_bytes = max(0, expected_bytes) * max(1, multiplier) + _SPACE_RESERVE_BYTES

    if usage.free < required_bytes:
        free_mb = usage.free / (1024 * 1024)
        req_mb = required_bytes / (1024 * 1024)
        raise InsufficientDiskSpaceError(
            tr("core.disk.insufficient", free_mb=f"{free_mb:.1f}", required_mb=f"{req_mb:.1f}")
        )


def is_same_volume(first: Path, second: Path) -> bool:
    """True if a file can be moved between two folders without copying it."""
    try:
        return first.stat().st_dev == second.stat().st_dev
    except OSError:
        return False


def staging_dir_for(paths: AppPaths, task_id: str) -> Path:
    """Return the staging directory of a task, whether it exists or not."""
    safe_task_id = sanitize_folder_name(task_id, fallback=uuid.uuid4().hex)
    return ensure_path_within_base(paths.staging_dir, paths.staging_dir / safe_task_id)


def create_staging_dir(paths: AppPaths, task_id: str) -> Path:
    """Create an isolated staging directory for a single task inside staging_dir."""
    task_staging = staging_dir_for(paths, task_id)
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
        _remove_unfinished_copy(verified)
        try:
            retry_while_busy(lambda: _empty_staging_dir(verified), seconds=_BUSY_CLEANUP_SEC)
        except OSError as exc:
            logger.warning("Failed to remove staging directory %s: %s", verified.name, exc)


def _empty_staging_dir(folder: Path) -> None:
    """Delete a folder; if it still has a note about an unfinished copy, only the note stays."""
    if not (folder / _COPY_NOTE).exists():
        shutil.rmtree(folder)
        return
    for entry in folder.iterdir():
        if entry.is_dir():
            shutil.rmtree(entry)
        elif entry.name != _COPY_NOTE:
            entry.unlink()


def _remove_unfinished_copy(staging_dir: Path) -> None:
    """Delete the half-written copy that a failed move left in the folder of the user."""
    note = staging_dir / _COPY_NOTE
    try:
        copy = Path(json.loads(note.read_text(encoding="utf-8"))["path"])
    except FileNotFoundError:
        return
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logger.warning("Unreadable note about an unfinished copy: %s", exc)
        note.unlink(missing_ok=True)
        return
    if copy in _copies_in_progress:
        return
    try:
        is_recent = time.time() - note.stat().st_mtime < _COPY_NOTE_MAX_AGE_SEC
        if is_recent and not copy.parent.is_dir():
            return  # The disk is not connected; the note stays for the next time
        # The name proves that the program itself made the file
        if copy.name.startswith(_COPY_PREFIX) and copy.is_file():
            copy.unlink()
            logger.info("Removed an unfinished copy from %s.", copy.parent)
        note.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("Could not remove an unfinished copy: %s", exc)


def folders_with_unfinished_copies(paths: AppPaths) -> list[Path]:
    """Return the staging folders of moves that a crash or a lost disk has interrupted."""
    return [note.parent for note in paths.staging_dir.glob(f"*/{_COPY_NOTE}")]


def remove_unfinished_copies(
    paths: AppPaths, folders: Iterable[Path], active_task_ids: set[str]
) -> None:
    """Delete the half-written copies that a crash left in the folders of the user.

    Meant for a background thread: a disconnected network folder takes long to answer.
    """
    for folder in folders:
        if folder.name in active_task_ids:
            _remove_unfinished_copy(folder)
        else:
            cleanup_staging_dir(paths, folder)


def cleanup_orphaned_staging(paths: AppPaths, active_task_ids: set[str]) -> int:
    """Remove leftover staging folders not linked to any active or paused task.

    Folders with a note about an unfinished copy are left to remove_unfinished_copies.
    """
    removed_count = 0
    if not paths.staging_dir.exists():
        return 0

    for entry in paths.staging_dir.iterdir():
        if entry.name in active_task_ids or (entry / _COPY_NOTE).exists():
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
    note_dir: Path | None = None,
    on_wait: Callable[[], None] | None = None,
    check: Callable[[], None] | None = None,
) -> Path:
    """Move a completed file from staging to target with Zone.Identifier ADS.

    Never overwrites: if a file appeared at target_path meanwhile (another program or a
    parallel task), the next free " (N)" name is used and returned instead. A file kept open
    by another program is tried again for a while (on_wait tells that). `check` is called often
    and stops the move by raising an error. The staged file stays in its place if it fails.
    note_dir is the staging folder of the task if the file is in a folder inside it.
    """
    if not staged_file.is_file():
        raise StorageError(tr("storage.error.part_missing", name=staged_file.name))

    def move(source: Path) -> Path:
        return retry_while_busy(
            lambda: _rename_no_clobber(source, target_path),
            on_wait=on_wait,
            check=check,
        )

    try:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        write_zone_identifier(staged_file, source_url, referrer_url=referrer_url)
        try:
            return move(staged_file)
        except OSError as exc:
            is_cross_device = (
                exc.errno == errno.EXDEV
                or getattr(exc, "winerror", None) == _WINERROR_NOT_SAME_DEVICE
            )
            if not is_cross_device:
                raise

        # Cross-volume safe move: copy to sibling temp file, attach MotW ADS, then rename
        staging_dir = note_dir or staged_file.parent
        _remove_unfinished_copy(staging_dir)
        sibling_tmp = target_path.parent / f"{_COPY_PREFIX}{uuid.uuid4().hex}"
        _copies_in_progress.add(sibling_tmp)
        try:
            write_atomically(staging_dir / _COPY_NOTE, json.dumps({"path": str(sibling_tmp)}))
        except OSError as exc:
            # The system disk may be full, all the more reason to move the file away from it
            logger.warning("Could not note where the file is copied to: %s", exc)
        try:
            _copy_file(staged_file, sibling_tmp, check)
            write_zone_identifier(sibling_tmp, source_url, referrer_url=referrer_url)
            final_path = move(sibling_tmp)
        except BaseException:
            with suppress(OSError):
                sibling_tmp.unlink(missing_ok=True)
            raise
        finally:
            _copies_in_progress.discard(sibling_tmp)
            _remove_unfinished_copy(staging_dir)
    except StorageError:
        raise
    except OSError as exc:
        logger.warning("Finished file could not be moved: %s", exc)
        full = tr("core.disk.full").rstrip(".")
        reason = full if is_disk_full(exc) else exc.strerror or str(exc)
        raise StorageError(
            tr("storage.error.move_failed", folder=target_path.parent, error=reason)
        ) from exc

    try:
        staged_file.unlink()
    except OSError as exc:
        logger.warning("Could not delete staged copy %s after move: %s", staged_file.name, exc)

    return final_path


def _copy_file(source: Path, target: Path, check: Callable[[], None] | None) -> None:
    """Copy to another disk and wait until the bytes are really there."""
    with source.open("rb") as src, target.open("wb") as dst:
        while chunk := src.read(_COPY_BUFFER_BYTES):
            if check is not None:
                check()
            dst.write(chunk)
        dst.flush()
        os.fsync(dst.fileno())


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
    raise StorageError(tr("storage.error.name_taken", name=target_path.name))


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

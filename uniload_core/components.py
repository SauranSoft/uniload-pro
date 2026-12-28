"""Managed external binary verification and installation (FFmpeg, FFprobe, Deno).

Binaries are installed into the program's bin folder from archives whose SHA-256 is pinned
in uniload_core/config.py. Copies in that folder win over copies found elsewhere (PATH,
WinGet, the release folder), so "Reinstall" always gives a known, verified version.
"""

from __future__ import annotations

import json
import logging
import os
import platform
import sys
import uuid
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from curl_cffi.curl import CurlError
from curl_cffi.requests import Session

from uniload_core.config import (
    BASE_RETRY_DELAY_SEC,
    DEFAULT_CONFIG,
    DENO_PINNED_VERSION,
    DENO_PINS_BY_ARCH,
    FFMPEG_PINNED_VERSION,
    FFMPEG_PINS_BY_ARCH,
    MAX_DENO_ARCHIVE_BYTES,
    MAX_DENO_BINARY_BYTES,
    MAX_FFMPEG_ARCHIVE_BYTES,
    MAX_FFMPEG_BINARY_BYTES,
    MAX_RETRIES,
    CoreConfig,
    FfmpegPin,
)
from uniload_core.error_text import describe_error
from uniload_core.file_marks import parse_content_range
from uniload_core.i18n import tr
from uniload_core.netpin import apply_resolve_pins
from uniload_core.security import (
    SecurityError,
    ensure_path_within_base,
    prepare_request_target,
    validate_redirect,
    validate_url,
    verify_file_checksum,
    which_without_cwd,
)
from uniload_core.storage import AppPaths, ensure_disk_space
from uniload_core.system_proxy import as_curl_proxies, system_proxy
from uniload_core.transfer import TransferMonitor

logger = logging.getLogger(__name__)

_MIN_VALID_BINARY_BYTES: Final[int] = 100 * 1024  # 100 KiB sanity floor
_STREAM_CHUNK_BYTES: Final[int] = 256 * 1024
_REDIRECT_STATUSES: Final[frozenset[int]] = frozenset({301, 302, 303, 307, 308})
# Records which pinned versions the program installed into its bin folder
_MANIFEST_NAME: Final[str] = "components.json"

ProgressCallback = Callable[[str], None]


class ComponentError(RuntimeError):
    """Raised when an external runtime component cannot be verified or installed."""


@dataclass(frozen=True, slots=True)
class ComponentStatus:
    """Resolved locations of external binaries required by media processing."""

    ffmpeg_path: Path | None
    ffprobe_path: Path | None
    deno_path: Path | None
    arch: str
    # Version installed by the program into its bin folder; None for copies found elsewhere
    ffmpeg_version: str | None = None
    deno_version: str | None = None

    @property
    def has_ffmpeg_suite(self) -> bool:
        """Return True when both ffmpeg and ffprobe are available."""
        return self.ffmpeg_path is not None and self.ffprobe_path is not None


def detect_windows_arch() -> str:
    """Return normalized Windows CPU architecture key ('arm64' or 'amd64')."""
    machine = platform.machine().strip().lower()
    if machine in {"arm64", "aarch64"}:
        return "arm64"
    return "amd64"


def _is_valid_binary(path: Path) -> bool:
    """Return True if path exists as a regular file above minimum expected size."""
    try:
        return path.is_file() and path.stat().st_size >= _MIN_VALID_BINARY_BYTES
    except OSError:
        return False


def find_deno_binary(bin_dir: Path | None = None) -> Path | None:
    """Locate the Deno JavaScript runtime required by yt-dlp for YouTube.

    The copy installed by the program (bin_dir) wins over any other copy.
    """
    if bin_dir is not None:
        managed = bin_dir / ("deno.exe" if sys.platform == "win32" else "deno")
        if _is_valid_binary(managed):
            return managed
    on_path = which_without_cwd("deno")
    if on_path is not None:
        return on_path

    candidates: list[Path] = [Path.home() / ".deno" / "bin" / "deno.exe"]
    local_app = os.getenv("LOCALAPPDATA")
    if local_app:
        candidates.append(Path(local_app) / "Microsoft" / "WinGet" / "Links" / "deno.exe")

    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def find_ffmpeg_pair(bin_dir: Path) -> tuple[Path, Path] | None:
    """Locate valid ffmpeg and ffprobe executables in bin_dir or system PATH."""
    exe_suffix = ".exe" if sys.platform == "win32" else ""
    local_ffmpeg = bin_dir / f"ffmpeg{exe_suffix}"
    local_ffprobe = bin_dir / f"ffprobe{exe_suffix}"
    if _is_valid_binary(local_ffmpeg) and _is_valid_binary(local_ffprobe):
        return local_ffmpeg, local_ffprobe

    sys_ffmpeg = which_without_cwd("ffmpeg")
    sys_ffprobe = which_without_cwd("ffprobe")
    if (
        sys_ffmpeg is not None
        and sys_ffprobe is not None
        and _is_valid_binary(sys_ffmpeg)
        and _is_valid_binary(sys_ffprobe)
    ):
        return sys_ffmpeg, sys_ffprobe

    return None


class _PausedError(Exception):
    """The connection was closed on purpose; the rest is requested when the user goes on."""


def _stream_download_verified(
    session: Session,
    url: str,
    dest_file: Path,
    *,
    max_bytes: int,
    timeout: float,
    max_redirects: int,
    allow_private_ips: bool,
    monitor: TransferMonitor | None = None,
) -> int:
    """Download a binary artifact with strict redirect validation and size ceiling.

    After a break it goes on from the same place, always from the first address: those of the
    storage servers behind it expire. The callers check the hash or the signature of the
    whole file, so pieces of two versions cannot pass.
    """
    watch = monitor or TransferMonitor()
    dest_file.unlink(missing_ok=True)
    failures = 0
    while True:
        watch.wait_while_paused()
        saved = dest_file.stat().st_size if dest_file.exists() else 0
        try:
            return _receive(
                session,
                url,
                dest_file,
                saved,
                max_bytes=max_bytes,
                timeout=timeout,
                max_redirects=max_redirects,
                allow_private_ips=allow_private_ips,
                monitor=watch,
            )
        except _PausedError:
            continue
        except CurlError as exc:
            size = dest_file.stat().st_size if dest_file.exists() else 0
            # Without any data the address is simply not reachable; the caller tells that
            if not size:
                raise
            failures = 1 if size > saved else failures + 1
            if failures >= MAX_RETRIES:
                raise
            logger.info("The download broke off at %d bytes, going on: %s", size, exc)
            if watch.pause_after(exc, BASE_RETRY_DELAY_SEC * 2 ** (failures - 1)):
                failures = 0


def _receive(
    session: Session,
    url: str,
    dest_file: Path,
    saved: int,
    *,
    max_bytes: int,
    timeout: float,
    max_redirects: int,
    allow_private_ips: bool,
    monitor: TransferMonitor,
) -> int:
    """Request the file, or what is missing of it, once; return the size of the whole file."""
    current_url = validate_url(url, allow_private_ips=allow_private_ips, resolve_dns=False)
    # What is saved is unpacked, so the rest must not come compressed
    headers = {"Range": f"bytes={saved}-", "Accept-Encoding": "identity"} if saved else None

    for _ in range(max_redirects + 1):
        monitor.check()
        proxy = system_proxy(current_url)
        current_url, pins = prepare_request_target(
            current_url, allow_private_ips=allow_private_ips, via_proxy=proxy is not None
        )
        apply_resolve_pins(session, pins)
        with session.stream(
            "GET",
            current_url,
            headers=headers,
            allow_redirects=False,
            timeout=timeout,
            verify=True,
            proxies=as_curl_proxies(proxy),
        ) as resp:
            if resp.status_code in _REDIRECT_STATUSES:
                location = resp.headers.get("location")
                if not location:
                    raise ComponentError(tr("core.component.bad_redirect"))
                current_url = validate_redirect(
                    current_url,
                    location,
                    allow_private_ips=allow_private_ips,
                    via_proxy=proxy is not None,
                )
                continue

            piece = parse_content_range(resp.headers.get("content-range"))
            if saved and resp.status_code == 206 and piece is not None and piece.first == saved:
                written, total = saved, piece.total
            elif resp.status_code == 200:
                written = 0
                length = str(resp.headers.get("content-length") or "")
                total = int(length) if length.isascii() and length.isdigit() else None
            else:
                raise ComponentError(tr("core.component.http_status", status=resp.status_code))

            with dest_file.open("ab" if written else "wb") as out_fh:
                for chunk in resp.iter_content():
                    if not chunk:
                        continue
                    written += len(chunk)
                    if written > max_bytes:
                        raise ComponentError(tr("core.component.archive_too_large"))
                    out_fh.write(chunk)
                    monitor.report(written, total)
                    if monitor.is_paused and total is not None and written < total:
                        # An open connection would go on filling the memory
                        raise _PausedError
            return written

    raise ComponentError(tr("core.component.too_many_redirects"))


def _extract_binary_safely(
    zf: zipfile.ZipFile,
    member: zipfile.ZipInfo,
    dest_path: Path,
    *,
    max_bytes: int,
) -> None:
    """Extract a single binary member atomically with zip-bomb size enforcement."""
    if member.file_size > max_bytes:
        raise ComponentError(tr("core.component.member_too_large", name=member.filename))

    tmp_target = dest_path.parent / f".{dest_path.name}.{uuid.uuid4().hex}.tmp"
    extracted_bytes = 0
    try:
        with zf.open(member, "r") as src, tmp_target.open("wb") as dst:
            while chunk := src.read(_STREAM_CHUNK_BYTES):
                extracted_bytes += len(chunk)
                if extracted_bytes > max_bytes:
                    raise ComponentError(tr("core.component.unpack_overflow"))
                dst.write(chunk)
        if extracted_bytes < _MIN_VALID_BINARY_BYTES:
            raise ComponentError(tr("core.component.extracted_broken", name=dest_path.name))
        os.replace(tmp_target, dest_path)
    finally:
        if tmp_target.exists():
            try:
                tmp_target.unlink()
            except OSError as exc:
                logger.debug("Cleanup warning for %s: %s", tmp_target.name, exc)


class ComponentManager:
    """Inspects, downloads, verifies, and installs FFmpeg/FFprobe and detects Deno."""

    def __init__(
        self,
        paths: AppPaths,
        config: CoreConfig = DEFAULT_CONFIG,
        progress_callback: ProgressCallback | None = None,
        monitor: TransferMonitor | None = None,
    ) -> None:
        self._paths = paths
        self._monitor = monitor
        self._config = config
        self._progress_callback = progress_callback
        self._arch = detect_windows_arch()

    def _emit(self, message: str) -> None:
        if self._progress_callback is not None:
            self._progress_callback(message)

    def _manifest_path(self) -> Path:
        return self._paths.bin_dir / _MANIFEST_NAME

    def installed_versions(self) -> dict[str, str]:
        """Return the versions the program installed into its bin folder."""
        try:
            raw = json.loads(self._manifest_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(raw, dict):
            return {}
        return {str(k): str(v) for k, v in raw.items() if isinstance(v, str)}

    def _record_version(self, name: str, version: str) -> None:
        versions = self.installed_versions()
        versions[name] = version
        manifest = self._manifest_path()
        tmp = manifest.with_name(f".{manifest.name}.{uuid.uuid4().hex}.tmp")
        try:
            tmp.write_text(json.dumps(versions, indent=1), encoding="utf-8")
            os.replace(tmp, manifest)
        finally:
            if tmp.exists():
                tmp.unlink()

    def inspect_status(self) -> ComponentStatus:
        """Inspect currently installed FFmpeg, FFprobe, and Deno binaries without downloading."""
        pair = find_ffmpeg_pair(self._paths.bin_dir)
        ffmpeg_path, ffprobe_path = pair if pair is not None else (None, None)
        deno_path = find_deno_binary(self._paths.bin_dir)
        versions = self.installed_versions()
        bin_dir = self._paths.bin_dir.resolve()

        def _managed(path: Path | None) -> bool:
            return path is not None and path.resolve().parent == bin_dir

        return ComponentStatus(
            ffmpeg_path=ffmpeg_path,
            ffprobe_path=ffprobe_path,
            deno_path=deno_path,
            arch=self._arch,
            ffmpeg_version=versions.get("ffmpeg") if _managed(ffmpeg_path) else None,
            deno_version=versions.get("deno") if _managed(deno_path) else None,
        )

    def ensure_ffmpeg(self, monitor: TransferMonitor | None = None) -> tuple[Path, Path]:
        """Ensure verified ffmpeg.exe and ffprobe.exe exist, downloading them if missing."""
        existing = find_ffmpeg_pair(self._paths.bin_dir)
        if existing is not None:
            return existing
        if monitor is not None:
            return ComponentManager(
                self._paths, self._config, self._progress_callback, monitor
            ).install_ffmpeg()
        return self.install_ffmpeg()

    def install_ffmpeg(self) -> tuple[Path, Path]:
        """Download the pinned FFmpeg build and (re)install ffmpeg.exe and ffprobe.exe.

        Files are replaced only after the archive has passed its SHA-256 check, so a failed
        reinstall leaves the working copy in place.
        """
        pins = FFMPEG_PINS_BY_ARCH.get(self._arch, FFMPEG_PINS_BY_ARCH["amd64"])
        result = self._install_pinned(
            "FFmpeg",
            FFMPEG_PINNED_VERSION,
            pins,
            MAX_FFMPEG_ARCHIVE_BYTES,
            self._extract_ffmpeg_suite,
        )
        self._record_version("ffmpeg", FFMPEG_PINNED_VERSION)
        return result

    def install_deno(self) -> Path:
        """Download the pinned Deno build and (re)install deno.exe into the bin folder."""
        pins = DENO_PINS_BY_ARCH.get(self._arch, DENO_PINS_BY_ARCH["amd64"])
        result = self._install_pinned(
            "Deno", DENO_PINNED_VERSION, pins, MAX_DENO_ARCHIVE_BYTES, self._extract_deno
        )
        self._record_version("deno", DENO_PINNED_VERSION)
        return result

    def _install_pinned[T](
        self,
        name: str,
        version: str,
        pins: tuple[FfmpegPin, ...],
        max_archive_bytes: int,
        extract: Callable[[Path], T],
    ) -> T:
        """Download the first working pinned archive, check its SHA-256, then extract it."""
        self._paths.bin_dir.mkdir(parents=True, exist_ok=True)
        ensure_disk_space(
            self._paths.bin_dir,
            expected_bytes=max_archive_bytes,
            multiplier=2,
            min_free_mb=self._config.min_disk_space_mb,
        )
        last_error: Exception | None = None
        with Session(impersonate=self._config.impersonate_profile) as session:
            for pin in pins:
                zip_path = ensure_path_within_base(
                    self._paths.bin_dir,
                    self._paths.bin_dir / f".{name.lower()}_{uuid.uuid4().hex}.zip",
                )
                try:
                    self._emit(
                        tr(
                            "core.component.downloading",
                            name=name,
                            version=version,
                            arch=self._arch,
                        )
                    )
                    _stream_download_verified(
                        session,
                        pin.url,
                        zip_path,
                        max_bytes=max_archive_bytes,
                        timeout=self._config.component_download_timeout_sec,
                        max_redirects=self._config.max_redirects,
                        allow_private_ips=self._config.allow_private_ips,
                        monitor=self._monitor,
                    )

                    self._emit(tr("core.component.verifying", name=name))
                    if not verify_file_checksum(zip_path, pin.sha256, "sha256"):
                        raise ComponentError(tr("core.component.checksum_mismatch", name=name))

                    if self._monitor is not None:
                        self._monitor.finalize()
                    self._emit(tr("core.component.unpacking", name=name))
                    return extract(zip_path)
                except (ComponentError, SecurityError, zipfile.BadZipFile, OSError) as exc:
                    last_error = exc
                    logger.warning("%s source %s failed: %s", name, pin.url, exc)
                finally:
                    if zip_path.exists():
                        try:
                            zip_path.unlink()
                        except OSError as cleanup_exc:
                            logger.debug("Temp ZIP cleanup warning: %s", cleanup_exc)

        reason = describe_error(last_error) if last_error else tr("main.unknown")
        raise ComponentError(
            tr("core.component.install_failed", name=name, error=reason)
        ) from last_error

    def _extract_deno(self, zip_path: Path) -> Path:
        """Extract deno.exe atomically into bin_dir."""
        exe_name = "deno.exe" if sys.platform == "win32" else "deno"
        dest = ensure_path_within_base(self._paths.bin_dir, self._paths.bin_dir / exe_name)
        with zipfile.ZipFile(zip_path, "r") as zf:
            member = next(
                (
                    info
                    for info in zf.infolist()
                    if info.filename.replace("\\", "/").rsplit("/", 1)[-1].lower() == exe_name
                ),
                None,
            )
            if member is None:
                raise ComponentError(tr("core.component.binary_missing", name=exe_name))
            _extract_binary_safely(zf, member, dest, max_bytes=MAX_DENO_BINARY_BYTES)
        logger.info("Installed verified Deno into %s", self._paths.bin_dir)
        return dest

    def _extract_ffmpeg_suite(self, zip_path: Path) -> tuple[Path, Path]:
        """Extract both ffmpeg.exe and ffprobe.exe atomically into bin_dir."""
        exe_suffix = ".exe" if sys.platform == "win32" else ""
        ffmpeg_dest = ensure_path_within_base(
            self._paths.bin_dir,
            self._paths.bin_dir / f"ffmpeg{exe_suffix}",
        )
        ffprobe_dest = ensure_path_within_base(
            self._paths.bin_dir,
            self._paths.bin_dir / f"ffprobe{exe_suffix}",
        )

        ffmpeg_member: zipfile.ZipInfo | None = None
        ffprobe_member: zipfile.ZipInfo | None = None

        with zipfile.ZipFile(zip_path, "r") as zf:
            for info in zf.infolist():
                normalized = info.filename.replace("\\", "/").lower()
                if normalized.endswith(f"/bin/ffmpeg{exe_suffix}"):
                    ffmpeg_member = info
                elif normalized.endswith(f"/bin/ffprobe{exe_suffix}"):
                    ffprobe_member = info

            if ffmpeg_member is None or ffprobe_member is None:
                raise ComponentError(tr("core.component.binaries_missing"))

            _extract_binary_safely(
                zf,
                ffmpeg_member,
                ffmpeg_dest,
                max_bytes=MAX_FFMPEG_BINARY_BYTES,
            )
            _extract_binary_safely(
                zf,
                ffprobe_member,
                ffprobe_dest,
                max_bytes=MAX_FFMPEG_BINARY_BYTES,
            )

        logger.info("Installed verified FFmpeg suite into %s", self._paths.bin_dir)
        return ffmpeg_dest, ffprobe_dest

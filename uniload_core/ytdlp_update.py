"""Signed yt-dlp updates installed next to the bundled copy, with self-test and rollback.

How an update gets in:

1. The latest release tag is read from GitHub.
2. SHA2-256SUMS and its OpenPGP signature are downloaded and the signature is checked against
   the yt-dlp key built into the program (uniload_core/trust_keys.py).
3. The release's "yt-dlp" archive is downloaded and must match its line in the signed sums.
4. Only the yt_dlp and yt_dlp_ejs packages are unpacked (path and size checked) into a staging
   folder and compiled.
5. A separate UniLoad Pro process imports that copy and runs the network guard self-test.
   Only if it passes does the copy become active (components/yt-dlp/active.json).

The active copy is loaded at the next start, before anything imports yt-dlp, by putting a
finder in front of the bundled one. If it fails to import, the program switches back to the
bundled yt-dlp by itself. "Return to the built-in version" removes active.json.

This module must not import yt-dlp, or anything that does, at module level.
"""

from __future__ import annotations

import compileall
import importlib.abc
import importlib.machinery
import importlib.metadata
import json
import logging
import os
import re
import shutil

# Runs this program's own self-test with fixed arguments and no shell
import subprocess  # nosec B404
import sys
import uuid
import zipfile
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.machinery import ModuleSpec
from pathlib import Path, PurePosixPath
from types import ModuleType
from typing import Final

from uniload_core.config import (
    DEFAULT_CONFIG,
    MAX_YTDLP_ARCHIVE_BYTES,
    MAX_YTDLP_SMALL_FILE_BYTES,
    MAX_YTDLP_UNPACKED_BYTES,
    YTDLP_ARCHIVE_ASSET,
    YTDLP_LATEST_RELEASE_API,
    YTDLP_RELEASE_DOWNLOAD_BASE,
    CoreConfig,
)
from uniload_core.error_text import describe_error
from uniload_core.i18n import tr
from uniload_core.openpgp import OpenPGPError, load_public_keys, verify_detached
from uniload_core.security import compute_file_sha256
from uniload_core.storage import get_local_data_dir
from uniload_core.transfer import TransferCancelledError, TransferMonitor
from uniload_core.trust_keys import YTDLP_SIGNING_FINGERPRINT, YTDLP_SIGNING_KEY

logger = logging.getLogger(__name__)

PACKAGES: Final[tuple[str, ...]] = ("yt_dlp", "yt_dlp_ejs")
SELF_TEST_FLAG: Final[str] = "--ytdlp-selftest"
_ACTIVE_FILE: Final[str] = "active.json"
_FAILED_FILE: Final[str] = "active.failed.json"
_VERSION_RE: Final[re.Pattern[str]] = re.compile(r"^\d{4}\.\d{2}\.\d{2}(?:\.\d{1,6})?$")
_MAX_ARCHIVE_MEMBERS: Final[int] = 6000
_SELF_TEST_TIMEOUT_SEC: Final[float] = 180.0
_KEEP_VERSIONS: Final[int] = 2  # the active copy and the one before it

ProgressCallback = Callable[[str], None]

# Version of the update loaded into this process (None: the bundled yt-dlp is in use)
_loaded_update: str | None = None
# Version that failed to load at this start and was switched off (reported in the window)
_failed_update: str | None = None


class YtDlpUpdateError(RuntimeError):
    """An update step failed; the message is shown to the user as is."""


@dataclass(frozen=True, slots=True)
class UpdateResult:
    """Outcome of an update check or install."""

    current: str
    latest: str
    installed: bool


def parse_version(text: str) -> tuple[int, ...] | None:
    """Return a comparable yt-dlp version (2026.12.06 -> (2026, 12, 6)), or None if invalid."""
    cleaned = text.strip()
    if not _VERSION_RE.fullmatch(cleaned):
        return None
    return tuple(int(part) for part in cleaned.split("."))


def bundled_version() -> tuple[int, ...] | None:
    """Return the version of the yt-dlp shipped with the program, without importing it."""
    try:
        text = importlib.metadata.version("yt-dlp")
    except importlib.metadata.PackageNotFoundError:
        return None
    # Package metadata drops leading zeros (2026.12.6), so parse_version does not fit here
    if not re.fullmatch(r"\d+(?:\.\d+){2,3}", text):
        return None
    return tuple(int(part) for part in text.split("."))


def updates_dir(data_dir: Path | None = None) -> Path:
    """Return the folder that holds downloaded yt-dlp versions."""
    return (data_dir or get_local_data_dir()) / "components" / "yt-dlp"


def failed_update_version() -> str | None:
    """Return the update version that failed to load at this start, if any."""
    return _failed_update


def loaded_update_version() -> str | None:
    """Return the version of the installed update in use, or None for the bundled copy."""
    return _loaded_update


def active_update_version(data_dir: Path | None = None) -> str | None:
    """Return the version marked active on disk (used from the next start)."""
    return _read_record(updates_dir(data_dir) / _ACTIVE_FILE)


def _read_record(path: Path) -> str | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    version = raw.get("version") if isinstance(raw, dict) else None
    return version if isinstance(version, str) and parse_version(version) else None


def _write_record(path: Path, version: str) -> None:
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(
            json.dumps({"version": version, "installed_at": datetime.now(UTC).isoformat()}),
            encoding="utf-8",
        )
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


# --- Loading an installed copy ------------------------------------------------------------


class _OverrideFinder(importlib.abc.MetaPathFinder):
    """Find yt_dlp / yt_dlp_ejs modules in one folder, ahead of the bundled copy."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def find_spec(
        self,
        fullname: str,
        path: Sequence[str] | None,
        target: ModuleType | None = None,
    ) -> ModuleSpec | None:
        del target
        if fullname.partition(".")[0] not in PACKAGES:
            return None
        search = [str(self.root)] if "." not in fullname else path
        if search is None:
            return None
        return importlib.machinery.PathFinder.find_spec(fullname, list(search))


def _purge_modules() -> None:
    for name in list(sys.modules):
        if name.partition(".")[0] in PACKAGES:
            del sys.modules[name]


def _remove_finders() -> None:
    sys.meta_path[:] = [f for f in sys.meta_path if not isinstance(f, _OverrideFinder)]


def _has_packages(root: Path) -> bool:
    return all((root / package / "__init__.py").is_file() for package in PACKAGES)


def load_copy(root: Path, expected_version: str) -> None:
    """Import yt-dlp from root in this process; raise YtDlpUpdateError if it is not usable."""
    if not _has_packages(root):
        raise YtDlpUpdateError(tr("core.ytdlp.broken_copy"))
    _remove_finders()
    _purge_modules()
    finder = _OverrideFinder(root)
    sys.meta_path.insert(0, finder)
    try:
        import yt_dlp  # noqa: PLC0415 - must be imported after the finder is in place
        import yt_dlp.version  # noqa: PLC0415
        import yt_dlp_ejs  # type: ignore[import-untyped]  # noqa: PLC0415

        for module in (yt_dlp, yt_dlp_ejs):
            origin = Path(module.__file__ or "").resolve()
            if not origin.is_relative_to(root.resolve()):
                raise YtDlpUpdateError(tr("core.ytdlp.broken_copy"))
        if yt_dlp.version.__version__ != expected_version:
            raise YtDlpUpdateError(tr("core.ytdlp.broken_copy"))
    except Exception:
        _remove_finders()
        _purge_modules()
        raise


def activate_installed_update(data_dir: Path | None = None) -> str | None:
    """Load the active update at startup; use the bundled yt-dlp if it is newer or this breaks.

    Must run before anything imports yt-dlp. Returns the loaded version, or None.
    """
    global _loaded_update, _failed_update
    folder = updates_dir(data_dir)
    version = _read_record(folder / _ACTIVE_FILE)
    if version is None:
        return None
    if "yt_dlp" in sys.modules:
        logger.warning("yt-dlp was imported before the update could be activated.")
        return None
    bundled = bundled_version()
    if bundled is not None and (parse_version(version) or ()) <= bundled:
        # The program itself was updated and now ships this version or a newer one
        logger.info("The bundled yt-dlp is not older than the update %s; using it.", version)
        with suppress(OSError):
            (folder / _ACTIVE_FILE).unlink()
        return None
    try:
        load_copy(folder / version, version)
    except Exception as exc:  # Any failure: keep the program working on the bundled copy
        # Logging is not set up yet this early: the window reports it via failed_update_version
        logger.error("yt-dlp %s failed to load (%s); using the bundled version.", version, exc)
        _failed_update = version
        try:
            os.replace(folder / _ACTIVE_FILE, folder / _FAILED_FILE)
        except OSError as move_exc:
            logger.error("Could not disable the broken yt-dlp update: %s", move_exc)
        return None
    _loaded_update = version
    logger.info("Using updated yt-dlp %s from %s", version, folder / version)
    return version


# --- Self-test in a separate process ------------------------------------------------------


def run_self_test(root: Path, expected_version: str, result_file: Path) -> int:
    """Import a staged copy and check the network guard; used by the --ytdlp-selftest mode."""
    try:
        load_copy(root, expected_version)
        from uniload_core import ytdlp_guard  # noqa: PLC0415 - imports the copy under test

        ytdlp_guard.install_guard()
        if not ytdlp_guard.guard_is_available():
            raise YtDlpUpdateError(tr("core.guard.unavailable"))
        with ytdlp_guard.open_youtube_dl({"quiet": True}, enforce_ssrf=True):
            pass
        import yt_dlp.extractor  # noqa: PLC0415

        if len(list(yt_dlp.extractor.gen_extractor_classes())) < 100:
            raise YtDlpUpdateError(tr("core.ytdlp.broken_copy"))
    except Exception as exc:
        result_file.write_text(f"{type(exc).__name__}: {exc}", encoding="utf-8")
        return 1
    result_file.write_text("OK", encoding="utf-8")
    return 0


def _self_test_command(root: Path, version: str, result_file: Path) -> list[str]:
    arguments = [SELF_TEST_FLAG, str(root), version, str(result_file)]
    if getattr(sys, "frozen", False):
        return [sys.executable, *arguments]
    launcher = Path(__file__).resolve().parent.parent / "uniload.py"
    return [sys.executable, str(launcher), *arguments]


def _run_self_test_process(root: Path, version: str) -> None:
    result_file = root.parent / f".selftest_{uuid.uuid4().hex}.txt"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        # This program itself, fixed arguments, no shell
        completed = subprocess.run(  # nosec B603
            _self_test_command(root, version, result_file),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=_SELF_TEST_TIMEOUT_SEC,
            creationflags=flags,
            check=False,
        )
        detail = result_file.read_text(encoding="utf-8") if result_file.is_file() else ""
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise YtDlpUpdateError(tr("core.ytdlp.self_test_failed", reason=exc)) from exc
    finally:
        result_file.unlink(missing_ok=True)
    if completed.returncode != 0 or detail != "OK":
        raise YtDlpUpdateError(
            tr("core.ytdlp.self_test_failed", reason=detail or completed.returncode)
        )


# --- Download, verification and install ----------------------------------------------------


def _safe_member_path(name: str) -> PurePosixPath | None:
    """Return the relative path of an archive member to unpack, or None to skip it."""
    path = PurePosixPath(name.replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise YtDlpUpdateError(tr("core.ytdlp.bad_archive"))
    if path.parts[0] not in PACKAGES:
        return None
    if any(":" in part for part in path.parts):
        raise YtDlpUpdateError(tr("core.ytdlp.bad_archive"))
    return path


def unpack_archive(archive: Path, destination: Path) -> None:
    """Unpack only yt_dlp/ and yt_dlp_ejs/ from the release archive, with size limits."""
    try:
        with zipfile.ZipFile(archive) as zf:
            members = zf.infolist()
            if len(members) > _MAX_ARCHIVE_MEMBERS:
                raise YtDlpUpdateError(tr("core.ytdlp.bad_archive"))
            if sum(m.file_size for m in members) > MAX_YTDLP_UNPACKED_BYTES:
                raise YtDlpUpdateError(tr("core.ytdlp.bad_archive"))
            for member in members:
                relative = _safe_member_path(member.filename)
                if relative is None or member.is_dir():
                    continue
                target = destination.joinpath(*relative.parts)
                if not target.resolve().is_relative_to(destination.resolve()):
                    raise YtDlpUpdateError(tr("core.ytdlp.bad_archive"))
                target.parent.mkdir(parents=True, exist_ok=True)
                written = 0
                with zf.open(member) as src, target.open("wb") as dst:
                    while chunk := src.read(256 * 1024):
                        written += len(chunk)
                        if written > member.file_size:
                            raise YtDlpUpdateError(tr("core.ytdlp.bad_archive"))
                        dst.write(chunk)
    except (zipfile.BadZipFile, OSError) as exc:
        raise YtDlpUpdateError(tr("core.ytdlp.bad_archive")) from exc
    if not _has_packages(destination):
        raise YtDlpUpdateError(tr("core.ytdlp.bad_archive"))


def expected_archive_hash(signed_sums: bytes, asset: str = YTDLP_ARCHIVE_ASSET) -> str:
    """Return the SHA-256 the signed sums file lists for the archive."""
    for line in signed_sums.decode("utf-8", errors="strict").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == asset and re.fullmatch(
            r"[0-9a-fA-F]{64}", parts[0]
        ):
            return parts[0].lower()
    raise YtDlpUpdateError(tr("core.ytdlp.signature_failed"))


def verify_signed_sums(sums: bytes, signature: bytes) -> None:
    """Check SHA2-256SUMS against the yt-dlp key built into the program."""
    try:
        keys = load_public_keys(YTDLP_SIGNING_KEY)
        if keys[0].fingerprint.hex().upper() != YTDLP_SIGNING_FINGERPRINT:
            raise OpenPGPError("Unexpected built-in key.")
        info = verify_detached(sums, signature, keys)
    except OpenPGPError as exc:
        logger.warning("yt-dlp signature check failed: %s", exc)
        raise YtDlpUpdateError(tr("core.ytdlp.signature_failed")) from exc
    logger.info("yt-dlp sums signed by %s (%s)", info.signer_fingerprint, info.hash_name)


class YtDlpUpdater:
    """Checks for, installs and removes yt-dlp updates."""

    def __init__(
        self,
        *,
        data_dir: Path | None = None,
        config: CoreConfig = DEFAULT_CONFIG,
        progress_callback: ProgressCallback | None = None,
        current_version: str,
        monitor: TransferMonitor | None = None,
    ) -> None:
        self._monitor = monitor
        self._data_dir = data_dir
        self._folder = updates_dir(data_dir)
        self._config = config
        self._progress = progress_callback
        self._current = current_version

    def _emit(self, message: str) -> None:
        if self._progress is not None:
            self._progress(message)

    def _download(self, url: str, dest: Path, max_bytes: int) -> None:
        # Imported here: components pulls in curl_cffi, which the startup path must not need
        from curl_cffi.requests import Session  # noqa: PLC0415

        from uniload_core.components import (  # noqa: PLC0415
            ComponentError,
            _stream_download_verified,
        )
        from uniload_core.security import SecurityError  # noqa: PLC0415

        try:
            with Session(impersonate=self._config.impersonate_profile) as session:
                _stream_download_verified(
                    session,
                    url,
                    dest,
                    max_bytes=max_bytes,
                    timeout=self._config.component_download_timeout_sec,
                    max_redirects=self._config.max_redirects,
                    allow_private_ips=False,
                    monitor=self._monitor,
                )
        except TransferCancelledError:
            raise
        except (ComponentError, SecurityError, OSError) as exc:
            raise YtDlpUpdateError(
                tr("core.ytdlp.download_failed", error=describe_error(exc))
            ) from exc
        except Exception as exc:  # curl_cffi network errors
            raise YtDlpUpdateError(
                tr("core.ytdlp.download_failed", error=describe_error(exc))
            ) from exc

    def latest_version(self) -> str:
        """Return the tag of the latest yt-dlp release."""
        self._folder.mkdir(parents=True, exist_ok=True)
        self._emit(tr("core.ytdlp.checking"))
        tmp = self._folder / f".latest_{uuid.uuid4().hex}.json"
        try:
            self._download(YTDLP_LATEST_RELEASE_API, tmp, MAX_YTDLP_SMALL_FILE_BYTES)
            data = json.loads(tmp.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise YtDlpUpdateError(
                tr("core.ytdlp.download_failed", error=describe_error(exc))
            ) from exc
        finally:
            tmp.unlink(missing_ok=True)
        tag = data.get("tag_name") if isinstance(data, dict) else None
        if not isinstance(tag, str) or parse_version(tag) is None:
            raise YtDlpUpdateError(tr("core.ytdlp.download_failed", error=tag))
        return tag

    def update(self) -> UpdateResult:
        """Install the latest release if it is newer than the version in use."""
        latest = self.latest_version()
        current_key = parse_version(self._current) or ()
        latest_key = parse_version(latest) or ()
        installed_key = parse_version(active_update_version(self._data_dir) or "")
        if latest_key <= current_key or (installed_key is not None and latest_key <= installed_key):
            return UpdateResult(current=self._current, latest=latest, installed=False)
        self.install(latest)
        return UpdateResult(current=self._current, latest=latest, installed=True)

    def install(self, version: str) -> None:
        """Download, verify, unpack, self-test and activate one release."""
        if parse_version(version) is None:
            raise YtDlpUpdateError(tr("core.ytdlp.download_failed", error=version))
        self._folder.mkdir(parents=True, exist_ok=True)
        work = self._folder / f".work_{uuid.uuid4().hex}"
        work.mkdir()
        try:
            base = f"{YTDLP_RELEASE_DOWNLOAD_BASE}/{version}"
            self._emit(tr("core.ytdlp.downloading", version=version))
            self._download(
                f"{base}/SHA2-256SUMS", work / "SHA2-256SUMS", MAX_YTDLP_SMALL_FILE_BYTES
            )
            self._download(
                f"{base}/SHA2-256SUMS.sig", work / "SHA2-256SUMS.sig", MAX_YTDLP_SMALL_FILE_BYTES
            )
            self._emit(tr("core.ytdlp.verifying"))
            sums = (work / "SHA2-256SUMS").read_bytes()
            verify_signed_sums(sums, (work / "SHA2-256SUMS.sig").read_bytes())
            expected = expected_archive_hash(sums)

            archive = work / "yt-dlp.zip"
            self._download(f"{base}/{YTDLP_ARCHIVE_ASSET}", archive, MAX_YTDLP_ARCHIVE_BYTES)
            if compute_file_sha256(archive).lower() != expected:
                raise YtDlpUpdateError(tr("core.ytdlp.signature_failed"))

            if self._monitor is not None:
                self._monitor.check()
            self._emit(tr("core.ytdlp.unpacking"))
            staged = work / "copy"
            staged.mkdir()
            unpack_archive(archive, staged)
            compileall.compile_dir(staged, quiet=1, workers=1)

            self._emit(tr("core.ytdlp.self_testing"))
            _run_self_test_process(staged, version)

            if self._monitor is not None:
                self._monitor.finalize()
            final = self._folder / version
            if final.exists():
                shutil.rmtree(final)
            os.replace(staged, final)
            _write_record(self._folder / _ACTIVE_FILE, version)
            (self._folder / _FAILED_FILE).unlink(missing_ok=True)
            logger.info("yt-dlp %s installed and activated for the next start.", version)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        self._prune(keep=version)

    def _prune(self, *, keep: str) -> None:
        """Delete old downloaded versions, keeping the active one and the one before it."""
        versions = sorted(
            (p for p in self._folder.iterdir() if p.is_dir() and parse_version(p.name)),
            key=lambda p: parse_version(p.name) or (),
            reverse=True,
        )
        kept = 0
        for folder in versions:
            if folder.name == keep or kept < _KEEP_VERSIONS:
                kept += 1
                continue
            shutil.rmtree(folder, ignore_errors=True)

    def reset_to_bundled(self) -> bool:
        """Use the yt-dlp built into the program from the next start. True if something changed."""
        record = self._folder / _ACTIVE_FILE
        if not record.exists():
            return False
        record.unlink()
        logger.info("yt-dlp update deactivated; the bundled version is used from the next start.")
        return True

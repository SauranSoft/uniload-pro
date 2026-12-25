"""Program updates: a manifest signed by Sauransoft names the new installer and its SHA-256.

Trust chain:
1. manifest.json and manifest.json.sig are downloaded from the update site (UPDATE_SITE_BASE).
2. The Ed25519 signature is checked with the Sauransoft key built into the program
   (uniload_core/trust_keys.py). A manifest that is not signed with it is rejected.
3. Only a newer version for this product and platform is offered.
4. The installer is downloaded and must match the size and SHA-256 in the signed manifest.
5. The installer runs; the program closes so its files can be replaced.

Updates are available only once the update site address is set in config.py.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import re
import sqlite3

# Starts the verified installer with fixed arguments and no shell
import subprocess  # nosec B404
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlsplit

from Cryptodome.Signature import eddsa

from uniload_core.config import (
    APP_FULL_VERSION,
    APP_NAME,
    DEFAULT_CONFIG,
    MAX_APP_INSTALLER_BYTES,
    UPDATE_SITE_BASE,
    CoreConfig,
)
from uniload_core.database import TaskDatabase
from uniload_core.error_text import describe_error
from uniload_core.i18n import tr
from uniload_core.security import InvalidURLError, compute_file_sha256
from uniload_core.storage import get_local_data_dir
from uniload_core.transfer import TransferCancelledError, TransferMonitor
from uniload_core.trust_keys import SAURANSOFT_UPDATE_KEY

logger = logging.getLogger(__name__)

MANIFEST_NAME: Final[str] = "manifest.json"
SIGNATURE_NAME: Final[str] = "manifest.json.sig"
MANIFEST_SCHEMA: Final[int] = 1
PLATFORM: Final[str] = "win_amd64"
_MAX_MANIFEST_BYTES: Final[int] = 64 * 1024
_MAX_SIGNATURE_BYTES: Final[int] = 1024
_VERSION_RE: Final[re.Pattern[str]] = re.compile(r"^\d{1,3}\.\d{1,3}\.\d{1,4}$")
_SHA256_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{64}$")
_NOTE_LANGUAGES: Final[tuple[str, ...]] = ("ru", "kk", "en")
_MAX_NOTE_CHARS: Final[int] = 4000
# The manifest is a few kilobytes: a site that is silent for this long is not reachable
_CHECK_TIMEOUT_SEC: Final[float] = 20.0
_INSTALLER_PATTERN: Final[str] = "UniLoadPro_v*_Setup.exe"
# How long the installer that has just started this version may still be running
_DELETE_PATIENCE_SEC: Final[float] = 60.0
_DELETE_POLL_SEC: Final[float] = 2.0
_START_CHECK_INTERVAL: Final[timedelta] = timedelta(days=1)

ProgressCallback = Callable[[str], None]


_KEY_LAST_CHECK: Final[str] = "update_last_check"
_KEY_KNOWN_VERSION: Final[str] = "update_known_version"


def start_check_due(db: TaskDatabase, now: datetime) -> bool:
    """True if the last answer from the update site is a day old (or from the future)."""
    try:
        last = datetime.fromisoformat(db.get_setting(_KEY_LAST_CHECK) or "")
        return not timedelta(0) <= now - last < _START_CHECK_INTERVAL
    except (ValueError, TypeError):
        return True


def remember_check(db: TaskDatabase, version: str | None, now: datetime) -> None:
    """Store the answer, so the next start can report a known version without the network."""
    try:
        db.set_settings({_KEY_LAST_CHECK: now.isoformat(), _KEY_KNOWN_VERSION: version or ""})
    except sqlite3.Error as exc:
        logger.warning("The answer of the update site was not stored: %s", exc)


def known_newer_version(db: TaskDatabase) -> str | None:
    """Return the version found by an earlier check if it is still newer than this program."""
    version = db.get_setting(_KEY_KNOWN_VERSION) or ""
    return version if is_newer(version) else None


class AppUpdateError(RuntimeError):
    """An update step failed; the message is shown to the user as is."""


@dataclass(frozen=True, slots=True)
class AppUpdateInfo:
    """A verified update offer."""

    version: str
    published: str
    notes: dict[str, str]
    installer_url: str
    installer_sha256: str
    installer_size: int

    def notes_for(self, language: str) -> str:
        return self.notes.get(language) or self.notes.get("en") or ""


def parse_version(text: str) -> tuple[int, int, int] | None:
    """Return (major, minor, patch) for "15.0.1", or None if invalid."""
    if not _VERSION_RE.fullmatch(text):
        return None
    major, minor, patch = (int(part) for part in text.split("."))
    return major, minor, patch


def is_newer(candidate: str, current: str | None = None) -> bool:
    """True if candidate is a valid final version above the current (running) one.

    A beta comes before the final release of the same number: 15.2.0 is newer than
    15.2.0-beta.1, so testers are offered it like everyone else.
    """
    number, _, prerelease = (current or APP_FULL_VERSION).partition("-")
    new, old = parse_version(candidate), parse_version(number)
    if new is None or old is None:
        return False
    return new > old or (new == old and bool(prerelease))


def updates_available() -> bool:
    """Program updates work only once the update site address is known."""
    return bool(UPDATE_SITE_BASE)


def build_manifest(
    *,
    version: str,
    installer_url: str,
    installer_sha256: str,
    installer_size: int,
    notes: dict[str, str],
    published: str,
) -> bytes:
    """Return the manifest bytes that are signed (used by scripts/sign_update.py)."""
    data = {
        "schema": MANIFEST_SCHEMA,
        "product": APP_NAME,
        "platform": PLATFORM,
        "version": version,
        "published": published,
        "notes": {code: notes[code] for code in _NOTE_LANGUAGES if code in notes},
        "installer": {"url": installer_url, "sha256": installer_sha256, "size": installer_size},
    }
    manifest = (json.dumps(data, ensure_ascii=False, sort_keys=True, indent=1) + "\n").encode()
    _validate(json.loads(manifest))  # The tool must never sign something the program rejects
    return manifest


def verify_signature(manifest: bytes, signature_b64: bytes, public_key: bytes) -> None:
    """Check the Ed25519 signature; raise AppUpdateError if it does not match."""
    try:
        signature = base64.b64decode(signature_b64.strip(), validate=True)
        key = eddsa.import_public_key(public_key)
        eddsa.new(key, "rfc8032").verify(manifest, signature)
    except (ValueError, binascii.Error) as exc:
        raise AppUpdateError(tr("core.app_update.signature_failed")) from exc


def _validate(data: Any) -> AppUpdateInfo:
    """Check the manifest's fields; raise AppUpdateError if any is missing or wrong."""
    try:
        installer = data["installer"]
        info = AppUpdateInfo(
            version=str(data["version"]),
            published=str(data.get("published", "")),
            notes={
                str(k): str(v)[:_MAX_NOTE_CHARS]
                for k, v in dict(data.get("notes", {})).items()
                if k in _NOTE_LANGUAGES
            },
            installer_url=str(installer["url"]),
            installer_sha256=str(installer["sha256"]).lower(),
            installer_size=int(installer["size"]),
        )
        valid = (
            data["schema"] == MANIFEST_SCHEMA
            and data["product"] == APP_NAME
            and data["platform"] == PLATFORM
            and parse_version(info.version) is not None
            and urlsplit(info.installer_url).scheme == "https"
            and bool(urlsplit(info.installer_url).hostname)
            and _SHA256_RE.fullmatch(info.installer_sha256) is not None
            and 0 < info.installer_size <= MAX_APP_INSTALLER_BYTES
        )
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise AppUpdateError(tr("core.app_update.bad_manifest")) from exc
    if not valid:
        raise AppUpdateError(tr("core.app_update.bad_manifest"))
    return info


def parse_signed_manifest(
    manifest: bytes, signature_b64: bytes, public_key: bytes = SAURANSOFT_UPDATE_KEY
) -> AppUpdateInfo:
    """Verify the signature first, then read the manifest."""
    verify_signature(manifest, signature_b64, public_key)
    try:
        data = json.loads(manifest.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise AppUpdateError(tr("core.app_update.bad_manifest")) from exc
    return _validate(data)


class AppUpdater:
    """Checks the update site, downloads and verifies the installer, and starts it."""

    def __init__(
        self,
        *,
        site_base: str | None = UPDATE_SITE_BASE,
        data_dir: Path | None = None,
        config: CoreConfig = DEFAULT_CONFIG,
        progress_callback: ProgressCallback | None = None,
        public_key: bytes = SAURANSOFT_UPDATE_KEY,
        monitor: TransferMonitor | None = None,
        check_timeout_sec: float = _CHECK_TIMEOUT_SEC,
    ) -> None:
        self._check_timeout_sec = check_timeout_sec
        if not site_base:
            raise AppUpdateError(tr("core.app_update.not_configured"))
        self._base = site_base.rstrip("/")
        self._folder = (data_dir or get_local_data_dir()) / "updates"
        self._config = config
        self._progress = progress_callback
        self._public_key = public_key
        self._monitor = monitor

    def _emit(self, message: str) -> None:
        if self._progress is not None:
            self._progress(message)

    def _download(
        self, url: str, dest: Path, max_bytes: int, *, timeout: float | None = None
    ) -> None:
        # Imported here so that importing this module stays light
        from curl_cffi.requests import Session  # noqa: PLC0415
        from curl_cffi.requests.exceptions import RequestException  # noqa: PLC0415

        from uniload_core.components import _stream_download_verified  # noqa: PLC0415

        try:
            with Session(impersonate=self._config.impersonate_profile) as session:
                _stream_download_verified(
                    session,
                    url,
                    dest,
                    max_bytes=max_bytes,
                    timeout=timeout or self._config.component_download_timeout_sec,
                    max_redirects=self._config.max_redirects,
                    allow_private_ips=False,
                    monitor=self._monitor,
                )
        except TransferCancelledError:
            raise
        except (RequestException, InvalidURLError) as exc:
            # No connection, no answer in time, or the site name could not be resolved
            logger.warning("Update site not reached: %s", exc)
            raise AppUpdateError(tr("core.app_update.no_connection")) from exc
        except Exception as exc:  # HTTP status, size limit or address policy: all reported alike
            raise AppUpdateError(
                tr("core.app_update.download_failed", error=describe_error(exc))
            ) from exc

    def check(self) -> AppUpdateInfo | None:
        """Return the verified offer if it is newer than this program, else None."""
        self._folder.mkdir(parents=True, exist_ok=True)
        self._emit(tr("core.app_update.checking"))
        stem = self._folder / f".check_{uuid.uuid4().hex}"
        manifest_file, signature_file = stem.with_suffix(".json"), stem.with_suffix(".sig")
        try:
            self._download(
                f"{self._base}/{MANIFEST_NAME}",
                manifest_file,
                _MAX_MANIFEST_BYTES,
                timeout=self._check_timeout_sec,
            )
            self._download(
                f"{self._base}/{SIGNATURE_NAME}",
                signature_file,
                _MAX_SIGNATURE_BYTES,
                timeout=self._check_timeout_sec,
            )
            info = parse_signed_manifest(
                manifest_file.read_bytes(), signature_file.read_bytes(), self._public_key
            )
        finally:
            manifest_file.unlink(missing_ok=True)
            signature_file.unlink(missing_ok=True)
        return info if is_newer(info.version) else None

    def download(self, info: AppUpdateInfo) -> Path:
        """Download the installer and check it against the signed manifest."""
        self._folder.mkdir(parents=True, exist_ok=True)
        target = self._folder / f"UniLoadPro_v{info.version}_Setup.exe"
        partial = target.with_name(f".{target.name}.{uuid.uuid4().hex}.part")
        self._emit(tr("core.app_update.downloading", version=info.version))
        try:
            self._download(info.installer_url, partial, info.installer_size)
            self._emit(tr("core.app_update.verifying"))
            if (
                partial.stat().st_size != info.installer_size
                or compute_file_sha256(partial).lower() != info.installer_sha256
            ):
                raise AppUpdateError(tr("core.app_update.checksum_failed"))
            if self._monitor is not None:
                self._monitor.finalize()
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)
        self._prune(keep=target)
        logger.info("Program update %s downloaded and verified: %s", info.version, target)
        return target

    def _prune(self, *, keep: Path) -> None:
        for old in self._folder.glob(_INSTALLER_PATTERN):
            if old != keep:
                old.unlink(missing_ok=True)


def remove_old_installers(data_dir: Path | None = None) -> None:
    """Delete the installers of earlier updates; every update downloads its own.

    After an update the installer starts the new version and is itself still running for a
    moment, so this waits. What cannot be deleted now is deleted at the next start.
    """
    folder = (data_dir or get_local_data_dir()) / "updates"
    # Listed once: an update that the user starts meanwhile is not touched
    left = [*folder.glob(_INSTALLER_PATTERN), *folder.glob(f".{_INSTALLER_PATTERN}.*.part")]
    deadline = time.monotonic() + _DELETE_PATIENCE_SEC
    while True:
        left = [path for path in left if not _delete(path)]
        if not left or time.monotonic() >= deadline:
            return
        time.sleep(_DELETE_POLL_SEC)


def _delete(path: Path) -> bool:
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        logger.debug("Old installer is still in use: %s", exc)
        return False
    logger.info("Old installer deleted: %s", path.name)
    return True


def installer_command(installer: Path, language: str) -> list[str]:
    """Arguments for an update install: progress only; the installer closes and restarts us."""
    return [
        str(installer),
        "/SILENT",
        "/NORESTART",
        "/CLOSEAPPLICATIONS",
        f"/LANG={language}",
    ]


def start_installer(installer: Path, language: str) -> None:
    """Start the verified installer; the caller then closes the program."""
    if sys.platform != "win32":
        raise AppUpdateError(tr("core.app_update.windows_only"))
    try:
        # Our verified installer, fixed arguments, no shell
        subprocess.Popen(  # nosec B603
            installer_command(installer, language), close_fds=True
        )
    except OSError as exc:
        raise AppUpdateError(tr("core.app_update.start_failed", error=exc)) from exc

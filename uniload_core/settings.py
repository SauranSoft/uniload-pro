"""Typed user settings: defaults, validation, and persistence in the settings table.

Every value read from the database is checked and clamped here, so a damaged or hand-edited
state.db can never push the engines outside their safe limits. Interface code reads and
writes settings only through this module.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from uniload_core.config import DEFAULT_THREADS, MAX_THREADS, MIN_THREADS
from uniload_core.database import TaskDatabase
from uniload_core.i18n import normalize_language, tr
from uniload_core.models import MediaCategory
from uniload_core.storage import write_test_file
from uniload_core.web_address import (
    DEFAULT_SEARCH_ENGINE,
    normalize_home_page,
    normalize_search_engine,
    start_page,
)

logger = logging.getLogger(__name__)

SETTINGS_SCHEMA_VERSION: Final[int] = 1

KEY_SCHEMA: Final[str] = "settings_schema"
KEY_THREADS: Final[str] = "download_threads"
KEY_FOLDER_VIDEO: Final[str] = "folder_video"
KEY_FOLDER_MUSIC: Final[str] = "folder_music"
KEY_FOLDER_FILES: Final[str] = "folder_files"
KEY_LANGUAGE: Final[str] = "ui_language"
KEY_THEME: Final[str] = "ui_theme"
KEY_CHECK_UPDATES: Final[str] = "check_updates_at_start"
KEY_HOME_PAGE: Final[str] = "browser_home_page"
KEY_SEARCH_ENGINE: Final[str] = "browser_search_engine"
KEY_SHARES_LOGIN: Final[str] = "browser_shares_login"
KEY_SAVES_PASSWORDS: Final[str] = "browser_saves_passwords"
# Local network switch of 12.0-15.0. Removed in 15.1: addresses are always checked, and a
# stored "on" is deleted so that it can never come back to life.
_REMOVED_KEYS: Final[tuple[str, ...]] = ("allow_private_ips",)

_FOLDER_KEYS: Final[dict[MediaCategory, str]] = {
    MediaCategory.VIDEO: KEY_FOLDER_VIDEO,
    MediaCategory.AUDIO: KEY_FOLDER_MUSIC,
    MediaCategory.FILE: KEY_FOLDER_FILES,
}

# Windows locations a download folder must never point into
_PROTECTED_ENV_DIRS: Final[tuple[str, ...]] = (
    "SystemRoot",
    "windir",
    "ProgramFiles",
    "ProgramFiles(x86)",
    "ProgramW6432",
    "ProgramData",
)


# Interface theme modes; "system" follows the Windows dark/light app mode
THEME_SYSTEM: Final[str] = "system"
THEME_DARK: Final[str] = "dark"
THEME_LIGHT: Final[str] = "light"
THEME_MODES: Final[tuple[str, ...]] = (THEME_SYSTEM, THEME_DARK, THEME_LIGHT)


def normalize_theme(mode: str | None) -> str:
    """Return a known theme mode; anything else means "as in Windows"."""
    cleaned = (mode or "").strip().lower()
    return cleaned if cleaned in THEME_MODES else THEME_SYSTEM


class SettingsError(ValueError):
    """A setting value was rejected; the message is shown to the user as is."""


@dataclass(frozen=True, slots=True)
class AppSettings:
    """User-adjustable settings. A folder of None means the Windows default folder."""

    threads: int = DEFAULT_THREADS
    video_dir: Path | None = None
    music_dir: Path | None = None
    files_dir: Path | None = None
    check_updates: bool = True
    # None until the first launch stores the Windows display language
    language: str | None = None
    theme: str = THEME_SYSTEM
    # Browser. An empty home page means the first page of the search engine
    home_page: str = ""
    search_engine: str = DEFAULT_SEARCH_ENGINE
    shares_login: bool = True  # Downloads get the login of the site
    saves_passwords: bool = False

    @property
    def start_address(self) -> str:
        """The page that a new tab of the browser opens."""
        return self.home_page or start_page(self.search_engine)

    def folder_for(self, category: MediaCategory) -> Path | None:
        """Return the custom root folder for a category, or None for the default."""
        if category == MediaCategory.VIDEO:
            return self.video_dir
        if category == MediaCategory.AUDIO:
            return self.music_dir
        return self.files_dir


def clamp_threads(value: int) -> int:
    """Keep a thread count inside the supported range."""
    return max(MIN_THREADS, min(MAX_THREADS, value))


def _parse_threads(raw: str | None, default: int) -> int:
    if raw is None:
        return clamp_threads(default)
    try:
        parsed = int(raw.strip())
    except ValueError:
        logger.warning("Ignoring invalid stored thread count %r.", raw)
        return clamp_threads(default)
    clamped = clamp_threads(parsed)
    if clamped != parsed:
        logger.warning("Stored thread count %d is out of range; using %d.", parsed, clamped)
    return clamped


def _parse_switch(raw: str | None, default: bool) -> bool:
    return default if raw is None else raw != "0"


def _parse_folder(raw: str | None) -> Path | None:
    if raw is None or not raw.strip():
        return None
    candidate = Path(raw.strip())
    if not candidate.is_absolute():
        logger.warning("Ignoring stored download folder that is not absolute.")
        return None
    return candidate


def load_settings(db: TaskDatabase, defaults: AppSettings | None = None) -> AppSettings:
    """Read settings from the database; missing or invalid values fall back to defaults."""
    base = defaults or AppSettings()
    for key in _REMOVED_KEYS:
        db.delete_setting(key)
    return AppSettings(
        threads=_parse_threads(db.get_setting(KEY_THREADS), base.threads),
        video_dir=_parse_folder(db.get_setting(KEY_FOLDER_VIDEO)),
        music_dir=_parse_folder(db.get_setting(KEY_FOLDER_MUSIC)),
        files_dir=_parse_folder(db.get_setting(KEY_FOLDER_FILES)),
        check_updates=_parse_switch(db.get_setting(KEY_CHECK_UPDATES), base.check_updates),
        language=normalize_language(db.get_setting(KEY_LANGUAGE)) or base.language,
        theme=normalize_theme(db.get_setting(KEY_THEME) or base.theme),
        home_page=normalize_home_page(db.get_setting(KEY_HOME_PAGE)) or base.home_page,
        search_engine=normalize_search_engine(
            db.get_setting(KEY_SEARCH_ENGINE) or base.search_engine
        ),
        shares_login=_parse_switch(db.get_setting(KEY_SHARES_LOGIN), base.shares_login),
        saves_passwords=_parse_switch(db.get_setting(KEY_SAVES_PASSWORDS), base.saves_passwords),
    )


def save_settings(db: TaskDatabase, settings: AppSettings) -> None:
    """Persist all settings in one transaction."""
    values: dict[str, str] = {
        KEY_SCHEMA: str(SETTINGS_SCHEMA_VERSION),
        KEY_THREADS: str(clamp_threads(settings.threads)),
        KEY_CHECK_UPDATES: "1" if settings.check_updates else "0",
        KEY_LANGUAGE: normalize_language(settings.language) or "",
        KEY_THEME: normalize_theme(settings.theme),
        KEY_HOME_PAGE: normalize_home_page(settings.home_page) or "",
        KEY_SEARCH_ENGINE: normalize_search_engine(settings.search_engine),
        KEY_SHARES_LOGIN: "1" if settings.shares_login else "0",
        KEY_SAVES_PASSWORDS: "1" if settings.saves_passwords else "0",
    }
    for category, key in _FOLDER_KEYS.items():
        folder = settings.folder_for(category)
        values[key] = str(folder) if folder is not None else ""
    db.set_settings(values)


def _protected_dirs() -> list[Path]:
    found: list[Path] = []
    for env_name in _PROTECTED_ENV_DIRS:
        value = os.environ.get(env_name)
        if value:
            found.append(Path(value))
    return found


def _is_within(path: Path, base: Path) -> bool:
    try:
        resolved_base = base.resolve()
    except OSError:
        return False
    return path == resolved_base or path.is_relative_to(resolved_base)


def validate_download_folder(raw_path: Path, *, data_dir: Path) -> Path:
    """Check that a folder can safely receive downloads and return its resolved path.

    The folder is created if missing and must accept a test file. System folders and the
    program's own data folder (history, temporary parts, engines) are refused.
    """
    if not raw_path.is_absolute():
        raise SettingsError(tr("settings.folder.error.not_absolute"))
    try:
        resolved = raw_path.resolve()
    except OSError as exc:
        raise SettingsError(tr("settings.folder.error.unavailable", path=raw_path)) from exc

    for protected in _protected_dirs():
        if _is_within(resolved, protected):
            raise SettingsError(tr("settings.folder.error.system", path=resolved))
    if _is_within(resolved, data_dir):
        raise SettingsError(tr("settings.folder.error.app_data", path=resolved))

    try:
        resolved.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise SettingsError(tr("settings.folder.error.unavailable", path=resolved)) from exc
    if not resolved.is_dir():
        raise SettingsError(tr("settings.folder.error.not_dir", path=resolved))

    try:
        write_test_file(resolved)
    except OSError as exc:
        raise SettingsError(tr("settings.folder.error.read_only", path=resolved)) from exc
    return resolved

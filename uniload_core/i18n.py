"""Interface text catalog lookup and interface language selection.

Text is looked up by key in the active language's catalog (uniload_core/locales). The
Russian catalog is the reference: tests require the Kazakh and English catalogs to have
exactly the same keys and placeholders. Text must be looked up when it is shown (never
stored in module-level constants), so the language chosen at startup applies everywhere.
"""

from __future__ import annotations

import ctypes
import logging
import sys
from collections.abc import Mapping
from typing import Final

from uniload_core.locales import en, kk, ru

logger = logging.getLogger(__name__)

REFERENCE_LANGUAGE: Final[str] = "ru"
# Used when Windows runs in a language the program does not have
FALLBACK_LANGUAGE: Final[str] = "en"

_CATALOGS: Final[dict[str, Mapping[str, str]]] = {
    "kk": kk.MESSAGES,
    "ru": ru.MESSAGES,
    "en": en.MESSAGES,
}

# Each language is named in itself, so a user can find theirs in any interface language
LANGUAGE_NATIVE_NAMES: Final[dict[str, str]] = {
    "kk": "Қазақша",
    "ru": "Русский",
    "en": "English",
}

# Windows primary language identifiers (low 10 bits of a LANGID)
_WINDOWS_PRIMARY_LANGS: Final[dict[int, str]] = {0x3F: "kk", 0x19: "ru", 0x09: "en"}

_active_language: str = REFERENCE_LANGUAGE
_reported_missing: set[str] = set()


def supported_languages() -> tuple[str, ...]:
    """Return the language codes that have a catalog, in menu order."""
    return tuple(_CATALOGS)


def normalize_language(code: str | None) -> str | None:
    """Return a supported language code for input like 'kk', 'ru-RU' or 'EN', else None."""
    if not code:
        return None
    primary = code.strip().replace("_", "-").split("-", 1)[0].lower()
    return primary if primary in _CATALOGS else None


def language_from_windows_langid(langid: int) -> str:
    """Map a Windows LANGID to a supported language (unknown languages -> English)."""
    return _WINDOWS_PRIMARY_LANGS.get(langid & 0x3FF, FALLBACK_LANGUAGE)


def detect_windows_language() -> str:
    """Return the supported language matching the Windows display language."""
    if sys.platform == "win32":
        try:
            langid = int(ctypes.windll.kernel32.GetUserDefaultUILanguage())
            return language_from_windows_langid(langid)
        except (AttributeError, OSError, ValueError) as exc:
            logger.warning("Could not read the Windows display language: %s", exc)
    return FALLBACK_LANGUAGE


# Written by the installer (installer/UniLoadPro.iss): the language chosen during setup
INSTALLER_REGISTRY_KEY: Final[str] = r"Software\Sauransoft\UniLoad Pro"
INSTALLER_LANGUAGE_VALUE: Final[str] = "InstallLanguage"


def installer_language() -> str | None:
    """Return the language picked in the installer, or None if not installed that way."""
    if sys.platform != "win32":
        return None
    import winreg  # noqa: PLC0415 - Windows only

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, INSTALLER_REGISTRY_KEY) as key:
            value, kind = winreg.QueryValueEx(key, INSTALLER_LANGUAGE_VALUE)
    except OSError:
        return None
    return normalize_language(value) if kind == winreg.REG_SZ else None


def active_language() -> str:
    """Return the language code used for lookups."""
    return _active_language


def set_language(code: str | None) -> str:
    """Switch the interface language; unsupported codes fall back to English."""
    global _active_language
    _active_language = normalize_language(code) or FALLBACK_LANGUAGE
    return _active_language


def catalog(code: str) -> Mapping[str, str]:
    """Return the full catalog of one language (for tests and tooling)."""
    return _CATALOGS[code]


def tr(key: str, /, **values: object) -> str:
    """Return the text for key in the active language, with {placeholders} filled in."""
    text = _CATALOGS[_active_language].get(key)
    if text is None:
        text = _CATALOGS[REFERENCE_LANGUAGE].get(key)
    if text is None:
        if key not in _reported_missing:
            _reported_missing.add(key)
            logger.error("Missing interface text for key %r.", key)
        return key
    return text.format(**values) if values else text

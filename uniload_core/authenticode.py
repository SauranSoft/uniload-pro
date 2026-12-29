"""Checks who has signed a Windows program, with the means of Windows itself."""

from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes
from pathlib import Path
from typing import Any, Final

logger = logging.getLogger(__name__)

_NO_WINDOW: Final[int] = -1
_NO_UI: Final[int] = 2
_CHECK_WHOLE_CHAIN: Final[int] = 1
_CHOICE_FILE: Final[int] = 1
_STATE_VERIFY, _STATE_CLOSE = 1, 2
_NAME_ORGANIZATION: Final[int] = 3  # CERT_NAME_ATTR_TYPE
_OID_ORGANIZATION: Final[bytes] = b"2.5.4.10"


class _Guid(ctypes.Structure):
    _fields_ = [
        ("data1", wintypes.DWORD),
        ("data2", wintypes.WORD),
        ("data3", wintypes.WORD),
        ("data4", ctypes.c_ubyte * 8),
    ]


# WINTRUST_ACTION_GENERIC_VERIFY_V2
_GENERIC_VERIFY: Final[_Guid] = _Guid(
    0x00AAC56B, 0xCD44, 0x11D0, (ctypes.c_ubyte * 8)(0x8C, 0xC2, 0, 0xC0, 0x4F, 0xC2, 0x95, 0xEE)
)


class _FileInfo(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("path", wintypes.LPCWSTR),
        ("handle", wintypes.HANDLE),
        ("known_subject", ctypes.c_void_p),
    ]


class _TrustData(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("policy_data", ctypes.c_void_p),
        ("sip_data", ctypes.c_void_p),
        ("ui_choice", wintypes.DWORD),
        ("revocation", wintypes.DWORD),
        ("choice", wintypes.DWORD),
        ("file", ctypes.POINTER(_FileInfo)),
        ("state_action", wintypes.DWORD),
        ("state", wintypes.HANDLE),
        ("url", wintypes.LPCWSTR),
        ("flags", wintypes.DWORD),
        ("ui_context", wintypes.DWORD),
        ("signature_settings", ctypes.c_void_p),
    ]


class _ProviderCertificate(ctypes.Structure):
    """The beginning of CRYPT_PROVIDER_CERT."""

    _fields_ = [("size", wintypes.DWORD), ("certificate", ctypes.c_void_p)]


def signer_of(path: Path) -> str | None:
    """Return the organization whose valid signature a program carries, or None."""
    if sys.platform != "win32":
        return None
    wintrust: Any = ctypes.WinDLL("wintrust")
    wintrust.WinVerifyTrust.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(_Guid),
        ctypes.POINTER(_TrustData),
    ]
    wintrust.WinVerifyTrust.restype = ctypes.c_long
    file = _FileInfo(ctypes.sizeof(_FileInfo), str(path), None, None)
    data = _TrustData(
        size=ctypes.sizeof(_TrustData),
        ui_choice=_NO_UI,
        revocation=_CHECK_WHOLE_CHAIN,
        choice=_CHOICE_FILE,
        file=ctypes.pointer(file),
        state_action=_STATE_VERIFY,
    )
    window = wintypes.HWND(_NO_WINDOW)
    try:
        result = wintrust.WinVerifyTrust(window, ctypes.byref(_GENERIC_VERIFY), ctypes.byref(data))
        if result != 0:
            logger.error("The signature is not valid: 0x%08X.", result & 0xFFFFFFFF)
            return None
        return _organization(wintrust, data.state)
    finally:
        data.state_action = _STATE_CLOSE
        wintrust.WinVerifyTrust(window, ctypes.byref(_GENERIC_VERIFY), ctypes.byref(data))


def _organization(wintrust: Any, state: Any) -> str | None:
    if sys.platform != "win32":
        return None
    wintrust.WTHelperProvDataFromStateData.argtypes = [wintypes.HANDLE]
    wintrust.WTHelperProvDataFromStateData.restype = ctypes.c_void_p
    wintrust.WTHelperGetProvSignerFromChain.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.BOOL,
        wintypes.DWORD,
    ]
    wintrust.WTHelperGetProvSignerFromChain.restype = ctypes.c_void_p
    wintrust.WTHelperGetProvCertFromChain.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    wintrust.WTHelperGetProvCertFromChain.restype = ctypes.POINTER(_ProviderCertificate)
    provider = wintrust.WTHelperProvDataFromStateData(state)
    signer = provider and wintrust.WTHelperGetProvSignerFromChain(provider, 0, False, 0)
    chain = signer and wintrust.WTHelperGetProvCertFromChain(signer, 0)
    if not chain:
        return None
    read_name = ctypes.WinDLL("crypt32").CertGetNameStringW
    read_name.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_char_p,
        wintypes.LPWSTR,
        wintypes.DWORD,
    ]
    read_name.restype = wintypes.DWORD
    name = ctypes.create_unicode_buffer(256)
    read_name(chain.contents.certificate, _NAME_ORGANIZATION, 0, _OID_ORGANIZATION, name, len(name))
    return name.value or None

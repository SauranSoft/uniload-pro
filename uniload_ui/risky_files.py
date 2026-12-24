"""File types that can run code or change settings of Windows when they are opened."""

from __future__ import annotations

from pathlib import Path
from typing import Final

# "Blocked attachments in Outlook" of Microsoft Support, as updated on 26 November 2026
_BLOCKED_BY_OUTLOOK: Final[str] = """
    ade adp apk app appcontent-ms application appref-ms appx asp aspx asx bas bat bgi cab cdxml
    cer chm cmd cnt com cpl crt csh der diagcab exe fxp gadget grp hlp hpj hta htc img inf ins
    iso isp its jar jnlp js jse ksh library-ms lnk mad maf mag mam maq mar mas mat mau mav maw
    mcf mda mdb mde mdt mdw mdz mht mhtml msc msh msh1 msh1xml msh2 msh2xml mshxml msi msp mst
    msu ops osd pcd pif pl plg prf prg printerexport ps1 ps1xml ps2 ps2xml psc1 psc2 psd1 psdm1
    pssc pst py pyc pyo pyw pyz pyzw reg scf scr sct search-ms settingcontent-ms shb shs theme
    tmp udl url vb vbe vbp vbs vhd vhdx vsmacros vsw webpnp website ws wsb wsc wsf wsh xbap xll
    xnk
"""
# Program files and packages, scripts, remote desktops, themes, documents with macros
_OTHERS: Final[str] = """
    appinstaller appxbundle dll msix msixbundle ocx sys vsto
    ahk au3 psm1 rb searchconnector-ms sh
    rdp deskthemepack themepack
    docm dotm potm ppam ppsm pptm sldm xla xlam xlsm xltm
"""
_EXTENSIONS: Final[frozenset[str]] = frozenset(
    f".{name}" for name in (_BLOCKED_BY_OUTLOOK + _OTHERS).split()
)


def can_run_code(path: Path) -> bool:
    """Tell if opening a file may do more than show what is in it."""
    return path.suffix.lower() in _EXTENSIONS

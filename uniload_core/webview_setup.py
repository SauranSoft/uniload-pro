"""Installs the browser engine of Microsoft on a computer that does not have it."""

from __future__ import annotations

import logging

# Runs the installer after its signature has been checked
import subprocess  # nosec B404
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Final

from uniload_core.authenticode import signer_of
from uniload_core.config import DEFAULT_CONFIG, CoreConfig
from uniload_core.error_text import describe_error
from uniload_core.i18n import tr
from uniload_core.transfer import TransferCancelledError, TransferMonitor

logger = logging.getLogger(__name__)

# The permanent link of Microsoft to its small installer, which gets the engine itself
WEBVIEW_SETUP_URL: Final[str] = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"
_PUBLISHER: Final[str] = "Microsoft Corporation"
_MAX_BYTES: Final[int] = 20 * 1024 * 1024
_INSTALL_SEC: Final[float] = 30 * 60.0


class WebViewSetupError(RuntimeError):
    """The engine was not installed; the message is shown to the user as is."""


def install_webview(
    data_dir: Path,
    progress: Callable[[str], None],
    monitor: TransferMonitor,
    config: CoreConfig = DEFAULT_CONFIG,
) -> None:
    """Download the installer, check that Microsoft has signed it, and run it.

    There is no checksum to compare with: Microsoft renews the file behind its link.
    """
    data_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="webview2-", dir=data_dir, ignore_cleanup_errors=True
    ) as folder:
        installer = Path(folder) / "MicrosoftEdgeWebview2Setup.exe"
        progress(tr("browser.setup.downloading"))
        _download(installer, monitor, config)
        progress(tr("browser.setup.verifying"))
        signer = signer_of(installer)
        if signer != _PUBLISHER:
            logger.error("The installer of WebView2 is signed by %r.", signer)
            raise WebViewSetupError(tr("browser.setup.bad_signature"))
        monitor.finalize()
        progress(tr("browser.setup.installing"))
        _run(installer)


def _download(target: Path, monitor: TransferMonitor, config: CoreConfig) -> None:
    from curl_cffi.requests import Session  # noqa: PLC0415 - keeps this module light

    from uniload_core.components import _stream_download_verified  # noqa: PLC0415

    try:
        with Session(impersonate=config.impersonate_profile) as session:
            _stream_download_verified(
                session,
                WEBVIEW_SETUP_URL,
                target,
                max_bytes=_MAX_BYTES,
                timeout=config.component_download_timeout_sec,
                max_redirects=config.max_redirects,
                allow_private_ips=False,
                monitor=monitor,
            )
    except TransferCancelledError:
        raise
    except Exception as exc:  # Connection, HTTP status, size limit: all reported alike
        raise WebViewSetupError(
            tr("browser.setup.download_failed", error=describe_error(exc))
        ) from exc


def _run(installer: Path) -> None:
    try:
        # The checked installer, fixed arguments, no shell
        code = subprocess.run(  # nosec B603
            [str(installer), "/silent", "/install"], timeout=_INSTALL_SEC, check=False
        ).returncode
    except (OSError, subprocess.SubprocessError) as exc:
        raise WebViewSetupError(tr("browser.setup.failed", error=exc)) from exc
    if code != 0:
        raise WebViewSetupError(tr("browser.setup.failed", error=f"0x{code & 0xFFFFFFFF:08X}"))

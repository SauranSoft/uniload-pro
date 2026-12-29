"""Installing the browser engine: only a program signed by Microsoft may run."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from uniload_core import webview_setup
from uniload_core.authenticode import signer_of
from uniload_core.transfer import TransferCancelledError, TransferMonitor
from uniload_core.webview_setup import WebViewSetupError, install_webview

_LOADER = (
    Path(__file__).resolve().parents[1]
    / "uniload_ui"
    / "assets"
    / "webview2"
    / "WebView2Loader.dll"
)


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    commands: list[list[str]] = []

    def run(command: list[str], **_options: object) -> subprocess.CompletedProcess[bytes]:
        assert Path(command[0]).read_bytes() == b"MZ"
        commands.append(command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(webview_setup.subprocess, "run", run)
    monkeypatch.setattr(
        webview_setup, "_download", lambda target, _monitor, _config: target.write_bytes(b"MZ")
    )
    monkeypatch.setattr(webview_setup, "signer_of", lambda _path: "Microsoft Corporation")
    return commands


def test_signed_installer_runs_silently_and_is_deleted(
    tmp_path: Path, started: list[list[str]]
) -> None:
    texts: list[str] = []
    install_webview(tmp_path, texts.append, TransferMonitor())
    assert started[0][1:] == ["/silent", "/install"]
    assert len(texts) == 3
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("signer", [None, "Somebody Corporation", "Microsoft Corporation Ltd"])
def test_program_of_somebody_else_never_runs(
    tmp_path: Path,
    started: list[list[str]],
    monkeypatch: pytest.MonkeyPatch,
    signer: str | None,
) -> None:
    monkeypatch.setattr(webview_setup, "signer_of", lambda _path: signer)
    with pytest.raises(WebViewSetupError):
        install_webview(tmp_path, lambda _text: None, TransferMonitor())
    assert started == []
    assert list(tmp_path.iterdir()) == []


def test_cancel_before_the_installation_runs_nothing(
    tmp_path: Path, started: list[list[str]]
) -> None:
    monitor = TransferMonitor()
    monitor.cancel()
    with pytest.raises(TransferCancelledError):
        install_webview(tmp_path, lambda _text: None, monitor)
    assert started == []


def test_failed_installer_is_reported(
    tmp_path: Path, started: list[list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        webview_setup.subprocess,
        "run",
        lambda command, **_options: subprocess.CompletedProcess(command, -2147219416),
    )
    with pytest.raises(WebViewSetupError, match="0x80040828"):
        install_webview(tmp_path, lambda _text: None, TransferMonitor())


@pytest.mark.skipif(sys.platform != "win32", reason="Windows checks the signature")
def test_windows_names_the_signer(tmp_path: Path) -> None:
    assert signer_of(_LOADER) == "Microsoft Corporation"
    changed = tmp_path / "changed.dll"
    data = bytearray(_LOADER.read_bytes())
    data[len(data) // 2] ^= 1
    changed.write_bytes(data)
    assert signer_of(changed) is None
    unsigned = tmp_path / "unsigned.exe"
    unsigned.write_bytes(b"MZ")
    assert signer_of(unsigned) is None

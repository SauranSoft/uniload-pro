"""14.3: signed yt-dlp updates, pinned FFmpeg/Deno reinstall, and the Components window."""

from __future__ import annotations

import base64
import hashlib
import subprocess  # nosec B404 - runs the test interpreter only
import sys
import textwrap
import zipfile
from pathlib import Path
from typing import Self

import pytest
from PySide6.QtWidgets import QApplication

from uniload_core import components as components_module
from uniload_core import ytdlp_guard, ytdlp_update
from uniload_core.components import ComponentError, ComponentManager, find_deno_binary
from uniload_core.config import FfmpegPin
from uniload_core.manager import DownloadManager
from uniload_core.openpgp import OpenPGPError, load_public_keys, verify_detached
from uniload_core.storage import initialize_app_paths
from uniload_core.trust_keys import YTDLP_SIGNING_FINGERPRINT, YTDLP_SIGNING_KEY
from uniload_core.ytdlp_update import (
    UpdateResult,
    YtDlpUpdateError,
    YtDlpUpdater,
    expected_archive_hash,
    parse_version,
    unpack_archive,
    verify_signed_sums,
)
from uniload_ui.components_dialog import ComponentsDialog

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ytdlp_release"
# Hash of the "yt-dlp" archive of release 2026.12.12, as listed in its signed SHA2-256SUMS
RELEASE_ARCHIVE_SHA256 = "64dc23fcd1838b1c085d20b4e60c63add7d8847f93348f58f28dc91ddf9a07cf"


@pytest.fixture
def qapp() -> QApplication:
    app = QApplication.instance()
    return app if isinstance(app, QApplication) else QApplication([])


def _sums() -> bytes:
    return (FIXTURES / "SHA2-256SUMS").read_bytes()


def _sig() -> bytes:
    return (FIXTURES / "SHA2-256SUMS.sig").read_bytes()


# --- OpenPGP ----------------------------------------------------------------------------


def test_built_in_key_is_the_pinned_yt_dlp_key() -> None:
    keys = load_public_keys(YTDLP_SIGNING_KEY)
    assert keys[0].fingerprint.hex().upper() == YTDLP_SIGNING_FINGERPRINT
    assert keys[0].n.bit_length() >= 4096


def test_real_release_signature_verifies() -> None:
    info = verify_detached(_sums(), _sig(), load_public_keys(YTDLP_SIGNING_KEY))
    assert info.signer_fingerprint == YTDLP_SIGNING_FINGERPRINT
    verify_signed_sums(_sums(), _sig())


def test_armored_signature_verifies() -> None:
    body = base64.b64encode(_sig()).decode()
    armored = (
        "-----BEGIN PGP SIGNATURE-----\n\n"
        + "\n".join(body[i : i + 64] for i in range(0, len(body), 64))
        + "\n=AAAA\n-----END PGP SIGNATURE-----\n"
    ).encode()
    verify_detached(_sums(), armored, load_public_keys(YTDLP_SIGNING_KEY))


def test_changed_sums_are_rejected() -> None:
    forged = _sums().replace(RELEASE_ARCHIVE_SHA256.encode(), b"0" * 64)
    with pytest.raises(OpenPGPError):
        verify_detached(forged, _sig(), load_public_keys(YTDLP_SIGNING_KEY))
    with pytest.raises(YtDlpUpdateError):
        verify_signed_sums(forged, _sig())


def test_changed_signature_is_rejected() -> None:
    broken = bytearray(_sig())
    broken[-5] ^= 0x01  # Inside the RSA value
    with pytest.raises(OpenPGPError):
        verify_detached(_sums(), bytes(broken), load_public_keys(YTDLP_SIGNING_KEY))


@pytest.mark.parametrize(
    "garbage",
    [
        b"",
        b"\x00\x01\x02",
        b"\xff" * 40,
        b"\xc2\xff\x00",  # Four-byte length cut short
        b"-----BEGIN PGP SIGNATURE-----\n\n\xd0\xb6\n",
    ],
)
def test_garbage_signature_is_rejected(garbage: bytes) -> None:
    with pytest.raises(OpenPGPError):
        verify_detached(_sums(), garbage, load_public_keys(YTDLP_SIGNING_KEY))


def test_cut_signature_is_always_rejected_cleanly() -> None:
    keys = load_public_keys(YTDLP_SIGNING_KEY)
    for size in range(len(_sig())):
        with pytest.raises(OpenPGPError):
            verify_detached(_sums(), _sig()[:size], keys)


def test_archive_hash_comes_from_signed_sums() -> None:
    assert expected_archive_hash(_sums()) == RELEASE_ARCHIVE_SHA256
    with pytest.raises(YtDlpUpdateError):
        expected_archive_hash(b"deadbeef  something-else\n")


# --- Versions ---------------------------------------------------------------------------


def test_parse_version_orders_releases() -> None:
    assert parse_version("2026.12.06") == (2026, 12, 6)
    assert parse_version("2026.12.12") > parse_version("2026.12.06")  # type: ignore[operator]
    assert parse_version("2026.12.06.1") > parse_version("2026.12.06")  # type: ignore[operator]
    for bad in ("", "latest", "2026.12", "../2026.12.06", "2026.12.06; rm"):
        assert parse_version(bad) is None


def test_update_skips_when_not_newer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    updater = YtDlpUpdater(data_dir=tmp_path, current_version="2026.12.12")
    monkeypatch.setattr(updater, "latest_version", lambda: "2026.12.06")
    monkeypatch.setattr(updater, "install", lambda version: pytest.fail("must not install"))
    assert updater.update() == UpdateResult("2026.12.12", "2026.12.06", installed=False)


def test_update_installs_newer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    updater = YtDlpUpdater(data_dir=tmp_path, current_version="2026.12.06")
    installed: list[str] = []
    monkeypatch.setattr(updater, "latest_version", lambda: "2026.12.12")
    monkeypatch.setattr(updater, "install", installed.append)
    assert updater.update().installed
    assert installed == ["2026.12.12"]


# --- Unpacking --------------------------------------------------------------------------


def _release_zip(path: Path, extra: dict[str, str] | None = None) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("__main__.py", "print('not unpacked')")
        zf.writestr("yt_dlp/__init__.py", "")
        zf.writestr("yt_dlp/version.py", "__version__ = '2099.01.01'\n")
        zf.writestr("yt_dlp_ejs/__init__.py", "")
        for name, content in (extra or {}).items():
            zf.writestr(name, content)
    # The real release archive starts with a "#!/usr/bin/env python3" line
    data = path.read_bytes()
    path.write_bytes(b"#!/usr/bin/env python3\n" + data)
    return path


def test_unpack_keeps_only_the_two_packages(tmp_path: Path) -> None:
    archive = _release_zip(tmp_path / "yt-dlp")
    dest = tmp_path / "copy"
    dest.mkdir()
    unpack_archive(archive, dest)
    assert (dest / "yt_dlp" / "version.py").is_file()
    assert (dest / "yt_dlp_ejs" / "__init__.py").is_file()
    assert not (dest / "__main__.py").exists()


@pytest.mark.parametrize(
    "evil", ["../evil.py", "yt_dlp/../../evil.py", "/abs/evil.py", "yt_dlp/C:evil.py"]
)
def test_unpack_rejects_paths_outside(tmp_path: Path, evil: str) -> None:
    archive = _release_zip(tmp_path / "yt-dlp", {evil: "x"})
    dest = tmp_path / "copy"
    dest.mkdir()
    with pytest.raises(YtDlpUpdateError):
        unpack_archive(archive, dest)
    assert not (tmp_path / "evil.py").exists()


def test_unpack_rejects_non_zip(tmp_path: Path) -> None:
    bogus = tmp_path / "yt-dlp"
    bogus.write_bytes(b"not a zip")
    with pytest.raises(YtDlpUpdateError):
        unpack_archive(bogus, tmp_path)


def test_unpack_rejects_archive_without_packages(tmp_path: Path) -> None:
    archive = tmp_path / "yt-dlp"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("yt_dlp/__init__.py", "")
    dest = tmp_path / "copy"
    dest.mkdir()
    with pytest.raises(YtDlpUpdateError):
        unpack_archive(archive, dest)


# --- Loading at startup (in a separate interpreter, so this one keeps the real yt-dlp) ----


def _fake_copy(root: Path, version: str, *, broken: bool = False) -> None:
    (root / "yt_dlp").mkdir(parents=True)
    (root / "yt_dlp_ejs").mkdir()
    (root / "yt_dlp" / "__init__.py").write_text(
        "raise ImportError('simulated')\n" if broken else "", encoding="utf-8"
    )
    (root / "yt_dlp" / "version.py").write_text(f"__version__ = {version!r}\n", encoding="utf-8")
    (root / "yt_dlp_ejs" / "__init__.py").write_text("", encoding="utf-8")


def _run_activation(data_dir: Path) -> str:
    script = textwrap.dedent(
        """
        import sys
        from pathlib import Path
        sys.path.insert(0, sys.argv[2])
        from uniload_core import ytdlp_update
        loaded = ytdlp_update.activate_installed_update(Path(sys.argv[1]))
        import yt_dlp.version
        print(loaded, ytdlp_update.failed_update_version(), yt_dlp.version.__version__)
        """
    )
    completed = subprocess.run(  # nosec B603
        [sys.executable, "-c", script, str(data_dir), str(PROJECT_ROOT)],
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    return completed.stdout.strip()


def test_active_update_is_loaded_at_startup(tmp_path: Path) -> None:
    folder = ytdlp_update.updates_dir(tmp_path)
    _fake_copy(folder / "2099.01.01", "2099.01.01")
    (folder / "active.json").write_text('{"version": "2099.01.01"}', encoding="utf-8")
    assert _run_activation(tmp_path) == "2099.01.01 None 2099.01.01"


def test_broken_update_falls_back_to_bundled(tmp_path: Path) -> None:
    folder = ytdlp_update.updates_dir(tmp_path)
    _fake_copy(folder / "2099.01.01", "2099.01.01", broken=True)
    (folder / "active.json").write_text('{"version": "2099.01.01"}', encoding="utf-8")
    loaded, failed, version = _run_activation(tmp_path).split()
    assert (loaded, failed) == ("None", "2099.01.01")
    assert version != "2099.01.01"  # The bundled yt-dlp
    assert not (folder / "active.json").exists()
    assert (folder / "active.failed.json").exists()


def test_update_older_than_the_bundled_copy_is_not_used(tmp_path: Path) -> None:
    """After a program update the bundled yt-dlp can be newer than the one downloaded before."""
    folder = ytdlp_update.updates_dir(tmp_path)
    _fake_copy(folder / "2020.01.01", "2020.01.01")
    (folder / "active.json").write_text('{"version": "2020.01.01"}', encoding="utf-8")
    loaded, failed, version = _run_activation(tmp_path).split()
    assert (loaded, failed) == ("None", "None")
    assert version != "2020.01.01"
    assert not (folder / "active.json").exists()


def test_mismatched_version_is_not_loaded(tmp_path: Path) -> None:
    folder = ytdlp_update.updates_dir(tmp_path)
    _fake_copy(folder / "2099.01.01", "2000.01.01")
    (folder / "active.json").write_text('{"version": "2099.01.01"}', encoding="utf-8")
    assert _run_activation(tmp_path).split()[:2] == ["None", "2099.01.01"]


def test_no_update_means_bundled(tmp_path: Path) -> None:
    assert _run_activation(tmp_path).split()[:2] == ["None", "None"]


def test_reset_to_bundled(tmp_path: Path) -> None:
    folder = ytdlp_update.updates_dir(tmp_path)
    folder.mkdir(parents=True)
    (folder / "active.json").write_text('{"version": "2099.01.01"}', encoding="utf-8")
    updater = YtDlpUpdater(data_dir=tmp_path, current_version="")
    assert ytdlp_update.active_update_version(tmp_path) == "2099.01.01"
    assert updater.reset_to_bundled()
    assert ytdlp_update.active_update_version(tmp_path) is None
    assert not updater.reset_to_bundled()


def test_launcher_has_self_test_mode() -> None:
    source = (PROJECT_ROOT / "uniload.py").read_text(encoding="utf-8")
    assert "SELF_TEST_FLAG" in source
    # The update must be chosen before the window (and yt-dlp) is imported
    assert source.index("activate_installed_update") < source.index("import run_v13_ui")


# --- FFmpeg / Deno reinstall --------------------------------------------------------------


def _fake_deno_zip(path: Path, payload: bytes) -> str:
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("deno.exe", payload)
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def offline_download(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Path]:
    """Serve pinned URLs from local files instead of the network."""
    served: dict[str, Path] = {}

    def fake_download(session: object, url: str, dest: Path, **kwargs: object) -> int:
        del session, kwargs
        dest.write_bytes(served[url].read_bytes())
        return dest.stat().st_size

    monkeypatch.setattr(components_module, "_stream_download_verified", fake_download)
    return served


def test_deno_reinstall_installs_pinned_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offline_download: dict[str, Path]
) -> None:
    paths = initialize_app_paths(tmp_path / "data")
    good = tmp_path / "deno.zip"
    digest = _fake_deno_zip(good, b"D" * 300_000)
    offline_download["https://example.com/deno.zip"] = good
    monkeypatch.setattr(
        components_module,
        "DENO_PINS_BY_ARCH",
        {"amd64": (FfmpegPin("https://example.com/deno.zip", digest),),
         "arm64": (FfmpegPin("https://example.com/deno.zip", digest),)},
    )  # fmt: skip
    manager = ComponentManager(paths)
    installed = manager.install_deno()
    assert installed == paths.bin_dir / "deno.exe"
    assert installed.read_bytes() == b"D" * 300_000
    assert find_deno_binary(paths.bin_dir) == installed
    status = manager.inspect_status()
    assert status.deno_path == installed
    assert status.deno_version is not None


def test_bad_checksum_keeps_working_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offline_download: dict[str, Path]
) -> None:
    paths = initialize_app_paths(tmp_path / "data")
    paths.bin_dir.mkdir(parents=True, exist_ok=True)
    working = paths.bin_dir / "deno.exe"
    working.write_bytes(b"W" * 300_000)
    tampered = tmp_path / "deno.zip"
    _fake_deno_zip(tampered, b"EVIL" * 100_000)
    offline_download["https://example.com/deno.zip"] = tampered
    pin = (FfmpegPin("https://example.com/deno.zip", "0" * 64),)
    monkeypatch.setattr(components_module, "DENO_PINS_BY_ARCH", {"amd64": pin, "arm64": pin})
    with pytest.raises(ComponentError):
        ComponentManager(paths).install_deno()
    assert working.read_bytes() == b"W" * 300_000
    assert not list(paths.bin_dir.glob(".*.zip"))


def test_managed_deno_wins_over_others(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    managed = bin_dir / "deno.exe"
    managed.write_bytes(b"x" * 200_000)
    assert find_deno_binary(bin_dir) == managed


def test_yt_dlp_gets_the_chosen_deno(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: list[dict[str, object]] = []

    class _Fake:
        def __init__(self, params: dict[str, object], *, enforce_ssrf: bool) -> None:
            del enforce_ssrf
            seen.append(params)

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    monkeypatch.setattr(ytdlp_guard, "GuardedYoutubeDL", _Fake)
    deno = tmp_path / "deno.exe"
    try:
        ytdlp_guard.configure_js_runtime(deno)
        with ytdlp_guard.open_youtube_dl({"quiet": True}, enforce_ssrf=False):
            pass
        assert seen[-1]["js_runtimes"] == {"deno": {"path": str(deno)}}
        # An explicit choice by the caller is kept
        with ytdlp_guard.open_youtube_dl({"js_runtimes": {"node": {}}}, enforce_ssrf=False):
            pass
        assert seen[-1]["js_runtimes"] == {"node": {}}
    finally:
        ytdlp_guard.configure_js_runtime(None)


# --- Window -----------------------------------------------------------------------------


def test_components_window_shows_every_component(qapp: QApplication, tmp_path: Path) -> None:
    del qapp
    with DownloadManager(base_data_dir=tmp_path / "appdata") as manager:
        dialog = ComponentsDialog(manager)
        try:
            assert dialog.ytdlp_row.status.text()
            assert dialog.ffmpeg_row.status.text()
            assert dialog.deno_row.status.text()
            assert dialog.btn_ytdlp_update.isEnabled()
            assert not dialog.is_busy
        finally:
            dialog.close()


def test_main_window_has_components_menu(qapp: QApplication, tmp_path: Path) -> None:
    del qapp
    from uniload_ui.v13_app import UniLoadV13Window  # noqa: PLC0415

    with DownloadManager(base_data_dir=tmp_path / "appdata") as manager:
        window = UniLoadV13Window(manager, owns_manager=False)
        try:
            assert window.action_components is not None
        finally:
            window.close()

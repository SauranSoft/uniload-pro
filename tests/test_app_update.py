"""15.0: signed program updates, the installer script and the installer language."""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

import pytest
from Cryptodome.PublicKey import ECC
from Cryptodome.Signature import eddsa

from uniload_core import app_update, i18n
from uniload_core.app_update import (
    AppUpdateError,
    AppUpdater,
    build_manifest,
    installer_command,
    is_newer,
    parse_signed_manifest,
    remove_old_installers,
)
from uniload_core.config import APP_DATA_DIR_NAME, APP_VERSION_NUMBER, UPDATE_SITE_BASE
from uniload_core.trust_keys import SAURANSOFT_UPDATE_KEY

PROJECT_ROOT = Path(__file__).resolve().parents[1]
INSTALLER_DIR = PROJECT_ROOT / "installer"


@pytest.fixture(scope="module")
def key() -> ECC.EccKey:
    return ECC.generate(curve="Ed25519")


def _public(key: ECC.EccKey) -> bytes:
    return key.public_key().export_key(format="raw")


def _sign(key: ECC.EccKey, manifest: bytes) -> bytes:
    return base64.b64encode(eddsa.new(key, "rfc8032").sign(manifest))


def _manifest(version: str = "99.0.0", **overrides: object) -> bytes:
    values: dict[str, object] = {
        "version": version,
        "installer_url": "https://updates.example.com/UniLoadPro_Setup.exe",
        "installer_sha256": "a" * 64,
        "installer_size": 1000,
        "notes": {"ru": "Новое", "kk": "Жаңа", "en": "New"},
        "published": "2027-01-01T00:00:00+00:00",
    }
    values.update(overrides)
    return build_manifest(**values)  # type: ignore[arg-type]


def test_built_in_key_is_a_real_ed25519_key() -> None:
    assert len(SAURANSOFT_UPDATE_KEY) == 32
    assert bytes(32) != SAURANSOFT_UPDATE_KEY
    eddsa.import_public_key(SAURANSOFT_UPDATE_KEY)


def test_signed_manifest_is_accepted(key: ECC.EccKey) -> None:
    manifest = _manifest()
    info = parse_signed_manifest(manifest, _sign(key, manifest), _public(key))
    assert info.version == "99.0.0"
    assert info.notes_for("kk") == "Жаңа"
    assert info.notes_for("de") == "New"


def test_changed_manifest_is_rejected(key: ECC.EccKey) -> None:
    manifest = _manifest()
    signature = _sign(key, manifest)
    forged = manifest.replace(b"updates.example.com", b"evil.example.net")
    with pytest.raises(AppUpdateError):
        parse_signed_manifest(forged, signature, _public(key))


def test_other_key_is_rejected(key: ECC.EccKey) -> None:
    manifest = _manifest()
    other = ECC.generate(curve="Ed25519")
    with pytest.raises(AppUpdateError):
        parse_signed_manifest(manifest, _sign(other, manifest), _public(key))
    # And nothing signed by a test key passes the real Sauransoft key
    with pytest.raises(AppUpdateError):
        parse_signed_manifest(manifest, _sign(key, manifest))


@pytest.mark.parametrize("signature", [b"", b"not base64!", base64.b64encode(b"x" * 64)])
def test_garbage_signature_is_rejected(key: ECC.EccKey, signature: bytes) -> None:
    with pytest.raises(AppUpdateError):
        parse_signed_manifest(_manifest(), signature, _public(key))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("product", "Other Program"),
        ("platform", "win_arm64"),
        ("schema", 2),
        ("version", "15.0"),
    ],
)
def test_signed_but_invalid_manifest_is_rejected(
    key: ECC.EccKey, field: str, value: object
) -> None:
    data = json.loads(_manifest())
    data[field] = value
    manifest = json.dumps(data).encode()
    with pytest.raises(AppUpdateError):
        parse_signed_manifest(manifest, _sign(key, manifest), _public(key))


@pytest.mark.parametrize(
    "overrides",
    [
        {"installer_url": "http://updates.example.com/setup.exe"},
        {"installer_url": "file:///C:/setup.exe"},
        {"installer_sha256": "xyz"},
        {"installer_size": 0},
        {"installer_size": 10**12},
    ],
)
def test_signing_tool_refuses_bad_values(overrides: dict[str, object]) -> None:
    with pytest.raises(AppUpdateError):
        _manifest(**overrides)


def test_version_comparison() -> None:
    assert is_newer("15.0.1", "15.0.0")
    assert is_newer("15.10.0", "15.9.9")
    assert not is_newer("15.0.0", "15.0.0")
    assert not is_newer("14.9.9", "15.0.0")
    assert not is_newer("garbage", "15.0.0")


def _serve(monkeypatch: pytest.MonkeyPatch, files: dict[str, bytes]) -> list[str]:
    requested: list[str] = []

    def fake_download(
        self: AppUpdater, url: str, dest: Path, max_bytes: int, *, timeout: float | None = None
    ) -> None:
        del self, timeout
        requested.append(url)
        if url not in files:
            raise AppUpdateError("404")
        if len(files[url]) > max_bytes:
            raise AppUpdateError("too big")
        dest.write_bytes(files[url])

    monkeypatch.setattr(AppUpdater, "_download", fake_download)
    return requested


def test_check_download_and_verify(
    key: ECC.EccKey, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installer = b"MZ" + b"\x00" * 5000
    manifest = _manifest(
        installer_sha256=hashlib.sha256(installer).hexdigest(), installer_size=len(installer)
    )
    base = "https://updates.example.com/uniload"
    _serve(
        monkeypatch,
        {
            f"{base}/manifest.json": manifest,
            f"{base}/manifest.json.sig": _sign(key, manifest),
            "https://updates.example.com/UniLoadPro_Setup.exe": installer,
        },
    )
    updater = AppUpdater(site_base=base + "/", data_dir=tmp_path, public_key=_public(key))
    offer = updater.check()
    assert offer is not None and offer.version == "99.0.0"
    path = updater.download(offer)
    assert path.read_bytes() == installer
    assert path.parent == tmp_path / "updates"
    assert not list((tmp_path / "updates").glob(".*"))


def test_tampered_installer_is_rejected(
    key: ECC.EccKey, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installer = b"MZ" + b"\x00" * 5000
    manifest = _manifest(
        installer_sha256=hashlib.sha256(installer).hexdigest(), installer_size=len(installer)
    )
    tampered = b"MZ" + b"\x01" * 5000
    _serve(monkeypatch, {"https://updates.example.com/UniLoadPro_Setup.exe": tampered})
    updater = AppUpdater(site_base="https://x.example.com", data_dir=tmp_path)
    offer = parse_signed_manifest(manifest, _sign(key, manifest), _public(key))
    with pytest.raises(AppUpdateError):
        updater.download(offer)
    assert not list((tmp_path / "updates").iterdir())


def test_same_version_is_not_offered(
    key: ECC.EccKey, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_update, "APP_FULL_VERSION", APP_VERSION_NUMBER)
    manifest = _manifest(version=APP_VERSION_NUMBER)
    base = "https://updates.example.com"
    _serve(
        monkeypatch,
        {f"{base}/manifest.json": manifest, f"{base}/manifest.json.sig": _sign(key, manifest)},
    )
    updater = AppUpdater(site_base=base, data_dir=tmp_path, public_key=_public(key))
    assert updater.check() is None


def test_no_site_means_no_updates() -> None:
    assert UPDATE_SITE_BASE is None or UPDATE_SITE_BASE.startswith("https://")
    if UPDATE_SITE_BASE is None:
        assert not app_update.updates_available()
        with pytest.raises(AppUpdateError):
            AppUpdater()


def test_installer_runs_silently_in_the_program_language(tmp_path: Path) -> None:
    command = installer_command(tmp_path / "setup.exe", "kk")
    assert command[0].endswith("setup.exe")
    assert "/SILENT" in command and "/LANG=kk" in command and "/CLOSEAPPLICATIONS" in command


def test_signing_tool_round_trip(key: ECC.EccKey, tmp_path: Path) -> None:
    """scripts/sign_update.py signs what the program accepts (with a throwaway key)."""
    import importlib.util  # noqa: PLC0415

    spec = importlib.util.spec_from_file_location(
        "sign_update", PROJECT_ROOT / "scripts" / "sign_update.py"
    )
    assert spec is not None and spec.loader is not None
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    key_file = tmp_path / "key.pem"
    key_file.write_text(key.export_key(format="PEM"), encoding="ascii")
    setup = tmp_path / "UniLoadPro_v99.1.0_Setup_win_amd64.exe"
    setup.write_bytes(b"MZ" + b"\x02" * 100)
    out = tmp_path / "site"
    args = ["sign", "--key", str(key_file), "--installer", str(setup), "--version", "99.1.0"]
    args += ["--url", "https://u.example.com/s.exe", "--out", str(out)]
    assert tool.main(args) == 0
    info = parse_signed_manifest(
        (out / "manifest.json").read_bytes(), (out / "manifest.json.sig").read_bytes(), _public(key)
    )
    assert info.version == "99.1.0"
    assert info.installer_sha256 == hashlib.sha256(setup.read_bytes()).hexdigest()
    assert info.installer_size == setup.stat().st_size
    # An installer of another version is not signed
    wrong = [*args[:6], "99.2.0", *args[7:-1], str(tmp_path / "other")]
    assert wrong[5] == "--version" and tool.main(wrong) == 1
    assert not (tmp_path / "other").exists()
    # It never overwrites an existing key
    assert tool.main(["keygen", "--out", str(tmp_path)]) == 0
    assert tool.main(["keygen", "--out", str(tmp_path)]) == 1


# --- Installer --------------------------------------------------------------------------


def test_installer_script_is_per_user_and_three_languages() -> None:
    script = (INSTALLER_DIR / "UniLoadPro.iss").read_text(encoding="utf-8-sig")
    assert "PrivilegesRequired=lowest" in script
    assert "AppId={{3F04C928-4C11-4048-B5F5-7636B1C7D79F}" in script
    for language in ('Name: "en"', 'Name: "kk"', 'Name: "ru"'):
        assert language in script
    # English first: the fallback for other Windows languages, like the program's own
    assert script.index('Name: "en"') < script.index('Name: "kk"')
    assert i18n.FALLBACK_LANGUAGE == "en"
    assert i18n.INSTALLER_LANGUAGE_VALUE in script
    assert i18n.INSTALLER_REGISTRY_KEY.replace("\\\\", "\\") in script
    assert "Check: WizardSilent" in script


def test_uninstaller_asks_about_the_data_of_the_browser() -> None:
    script = (INSTALLER_DIR / "UniLoadPro.iss").read_text(encoding="utf-8-sig")
    for name in ("EraseBrowser", "EraseBrowserFailed", "KeepUserData"):
        assert all(f"{code}.{name}=" in script for code in ("en", "kk", "ru")), name
    assert f"{{localappdata}}\\{APP_DATA_DIR_NAME}\\browser" in script
    # Enter must not erase anything, and an update never asks
    assert "MB_DEFBUTTON2" in script
    assert "or UninstallSilent()" in script


def test_kazakh_installer_messages() -> None:
    raw = (INSTALLER_DIR / "Kazakh.isl").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), "Inno Setup needs a UTF-8 BOM"
    text = raw.decode("utf-8-sig")
    assert "LanguageID=$043F" in text
    for message in ("ButtonNext=", "ButtonInstall=", "ConfirmUninstall=", "CloseApplications="):
        assert message in text


def test_installer_language_used_on_first_launch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import uniload_ui.v13_app as app_module  # noqa: PLC0415
    from uniload_core.manager import DownloadManager  # noqa: PLC0415

    monkeypatch.setattr(app_module, "installer_language", lambda: "kk")
    monkeypatch.setattr(app_module, "detect_windows_language", lambda: "ru")
    with DownloadManager(base_data_dir=tmp_path / "appdata") as manager:
        assert app_module.resolve_interface_language(manager) == "kk"
        assert manager.settings.language == "kk"
    monkeypatch.setattr(app_module, "installer_language", lambda: None)
    with DownloadManager(base_data_dir=tmp_path / "other") as manager:
        assert app_module.resolve_interface_language(manager) == "ru"
    i18n.set_language("ru")


# --- Program icon -----------------------------------------------------------------------


def test_icon_has_every_windows_size() -> None:
    import struct  # noqa: PLC0415

    from uniload_ui.theme import APP_ICON_PATH  # noqa: PLC0415

    data = APP_ICON_PATH.read_bytes()
    reserved, kind, count = struct.unpack_from("<HHH", data)
    assert (reserved, kind) == (0, 1)
    sizes = {struct.unpack_from("<B", data, 6 + 16 * i)[0] or 256 for i in range(count)}
    assert sizes == {16, 20, 24, 32, 40, 48, 64, 128, 256}


def test_icon_reaches_exe_installer_and_windows() -> None:
    build = (PROJECT_ROOT / "scripts" / "build_exe.py").read_text(encoding="utf-8")
    assert "--icon=" in build and "uniload_ui/assets" in build
    script = (INSTALLER_DIR / "UniLoadPro.iss").read_text(encoding="utf-8-sig")
    assert "SetupIconFile=..\\uniload_ui\\assets\\uniload.ico" in script
    for name in ("wizard_small_55.png", "wizard_image_164.png"):
        assert name in script and (INSTALLER_DIR / name).is_file()


def test_about_box_shows_the_icon() -> None:
    from PySide6.QtWidgets import QApplication  # noqa: PLC0415

    app = QApplication.instance() or QApplication([])
    assert app is not None
    from uniload_ui.about_dialog import AboutDialog  # noqa: PLC0415

    dialog = AboutDialog()
    assert not dialog.logo.pixmap().isNull()


def test_release_build_has_no_zip_by_default() -> None:
    import importlib.util  # noqa: PLC0415

    spec = importlib.util.spec_from_file_location(
        "build_exe", PROJECT_ROOT / "scripts" / "build_exe.py"
    )
    assert spec is not None and spec.loader is not None
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    assert build.parse_args([]).zip is False
    assert build.parse_args(["--zip"]).zip is True


def test_release_ships_the_pinned_deno_and_not_the_one_on_this_computer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib.util  # noqa: PLC0415

    from uniload_core import components  # noqa: PLC0415

    spec = importlib.util.spec_from_file_location(
        "build_exe", PROJECT_ROOT / "scripts" / "build_exe.py"
    )
    assert spec is not None and spec.loader is not None
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    monkeypatch.setattr(build, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(components, "which_without_cwd", lambda _name: tmp_path / "local.exe")

    def fake_download(_session: object, _url: str, dest: Path, **_kwargs: object) -> int:
        dest.write_bytes(b"not the pinned archive")
        return dest.stat().st_size

    monkeypatch.setattr(components, "_stream_download_verified", fake_download)
    with pytest.raises(components.ComponentError):
        build._fetch_pinned_deno()  # noqa: SLF001


def test_a_manifest_that_is_a_list_is_refused(key: ECC.EccKey) -> None:
    with pytest.raises(AppUpdateError):
        parse_signed_manifest(b"[]", _sign(key, b"[]"), _public(key))


def test_old_installers_are_deleted_even_if_one_is_still_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "updates"
    folder.mkdir()
    running = folder / "UniLoadPro_v15.2.2_Setup.exe"
    old = [running, folder / "UniLoadPro_v15.2.1_Setup.exe", folder / f".{running.name}.ab.part"]
    other = folder / "notes.txt"
    for path in [*old, other]:
        path.write_bytes(b"x")
    monkeypatch.setattr(app_update, "_DELETE_POLL_SEC", 0.01)
    refusals = [PermissionError("in use")] * 3
    unlink = Path.unlink

    def refuse_at_first(path: Path, missing_ok: bool = False) -> None:
        if path == running and refusals:
            raise refusals.pop()
        unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", refuse_at_first)
    remove_old_installers(tmp_path)
    assert list(folder.iterdir()) == [other]
    remove_old_installers(tmp_path / "nothing")

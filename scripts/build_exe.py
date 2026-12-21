"""Locked PyInstaller build script for UniLoad Pro v13 (Windows ARM64 / x64).

The build refuses to run unless the active environment matches requirements.txt exactly,
disables UPX (a common antivirus false-positive trigger), embeds a Windows version
resource, and writes SHA256SUMS.txt plus BUILD_INFO.txt describing every bundled component.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import os
import platform
import re
import shutil

# Runs "deno --version" and the Inno Setup compiler
import subprocess  # nosec B404
import sys
import zipfile
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

PROJECT_ROOT: Final[Path] = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from uniload_core.components import detect_windows_arch, find_deno_binary  # noqa: E402
from uniload_core.config import (  # noqa: E402
    APP_COPYRIGHT_YEAR,
    APP_DEVELOPER,
    APP_NAME,
    APP_VERSION_NUMBER,
    FFMPEG_PINNED_VERSION,
)
from uniload_core.security import compute_file_sha256  # noqa: E402

_EXE_NAME: Final[str] = "UniLoadPro"
_LOCK_FILE: Final[Path] = PROJECT_ROOT / "requirements.txt"
# License texts and notices that must ship with every copy (Qt/PySide6 are LGPL-3.0)
_LICENSES_DIR: Final[Path] = PROJECT_ROOT / "licenses"
_INSTALLER_SCRIPT: Final[Path] = PROJECT_ROOT / "installer" / "UniLoadPro.iss"
_REQUIRED_LICENSE_FILES: Final[tuple[str, ...]] = (
    "QT_LGPL_NOTICE.txt",
    "LGPL-3.0.txt",
    "GPL-3.0.txt",
)
_LOCK_LINE_RE: Final[re.Pattern[str]] = re.compile(r"^([A-Za-z0-9_.\-]+)==([^\s;\\]+)")
_MIN_REAL_DENO_BYTES: Final[int] = 5 * 1024 * 1024  # Exclude 0-byte WinGet alias stubs
_EXCLUDED_DEV_MODULES: Final[tuple[str, ...]] = (
    "pytest",
    "mypy",
    "ruff",
    "bandit",
    "pip_audit",
    "tkinter",
)


def _find_python3t_dll() -> Path | None:
    """Locate python3t.dll (abi3t-compat) for Python 3.15 + curl_cffi compatibility."""
    if sys.platform != "win32":
        return None
    base_dir = Path(sys.base_prefix).resolve()
    candidates = (
        base_dir / "abi3t-compat" / "python3t.dll",
        base_dir / "python3t.dll",
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _find_real_deno_binary() -> Path | None:
    """Resolve an actual deno.exe binary (skipping 0-byte Windows App Execution Aliases)."""
    detected = find_deno_binary()
    candidates: list[Path] = []
    if detected is not None:
        candidates.append(detected)
        with suppress(OSError):
            candidates.append(detected.resolve())

    local_app = os.getenv("LOCALAPPDATA")
    if local_app:
        winget_pkgs = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
        if winget_pkgs.is_dir():
            for pkg_dir in winget_pkgs.glob("DenoLand.Deno*"):
                candidates.extend(pkg_dir.rglob("deno.exe"))

    for path_obj in candidates:
        try:
            if path_obj.is_file() and path_obj.stat().st_size >= _MIN_REAL_DENO_BYTES:
                return path_obj.resolve()
        except OSError:
            continue
    return None


def _normalize_dist_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def read_locked_versions(lock_file: Path = _LOCK_FILE) -> dict[str, str]:
    """Parse "name==version" pins from the hash-locked requirements file."""
    pins: dict[str, str] = {}
    for raw_line in lock_file.read_text(encoding="utf-8").splitlines():
        match = _LOCK_LINE_RE.match(raw_line.strip())
        if match:
            pins[_normalize_dist_name(match.group(1))] = match.group(2)
    return pins


def find_lock_mismatches(pins: dict[str, str]) -> list[str]:
    """Return human-readable differences between installed packages and the lock file."""
    problems: list[str] = []
    for name, expected in sorted(pins.items()):
        try:
            installed = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            problems.append(f"{name}: не установлен (нужно {expected})")
            continue
        if installed != expected:
            problems.append(f"{name}: установлен {installed}, в lock-файле {expected}")
    return problems


def _version_tuple() -> tuple[int, int, int, int]:
    parts = [int(p) for p in re.findall(r"\d+", APP_VERSION_NUMBER)[:4]]
    padded = (*parts, 0, 0, 0, 0)[:4]
    return padded[0], padded[1], padded[2], padded[3]


def _write_version_file(target: Path) -> Path:
    """Write a PyInstaller Windows VERSIONINFO resource file."""
    ver = _version_tuple()
    dotted = ".".join(str(v) for v in ver)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={ver}, prodvers={ver}, mask=0x3f, flags=0x0,
                    OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('041904B0', [
      StringStruct('CompanyName', '{APP_DEVELOPER}'),
      StringStruct('LegalCopyright', '© {APP_COPYRIGHT_YEAR} {APP_DEVELOPER}'),
      StringStruct('FileDescription', '{APP_NAME} — загрузчик файлов и медиа'),
      StringStruct('FileVersion', '{dotted}'),
      StringStruct('InternalName', '{_EXE_NAME}'),
      StringStruct('OriginalFilename', '{_EXE_NAME}.exe'),
      StringStruct('ProductName', '{APP_NAME}'),
      StringStruct('ProductVersion', '{APP_VERSION_NUMBER}')])]),
    VarFileInfo([VarStruct('Translation', [0x0419, 1200])])
  ]
)
""",
        encoding="utf-8",
    )
    return target


def _deno_version(deno_bin: Path) -> str:
    try:
        # Fixed argv, no shell
        completed = subprocess.run(  # nosec B603
            [str(deno_bin), "--version"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    first_line = completed.stdout.strip().splitlines()[:1]
    return first_line[0] if first_line else "unknown"


def _write_build_info(
    release_dir: Path,
    *,
    mode: str,
    arch: str,
    pins: dict[str, str],
    deno_bin: Path | None,
) -> Path:
    """Record exactly what went into the release (a lightweight bill of materials)."""
    lines = [
        f"{APP_NAME} {APP_VERSION_NUMBER} ({arch}, {mode})",
        f"Built: {datetime.now(UTC).isoformat(timespec='seconds')}",
        f"Python: {platform.python_version()} ({platform.python_implementation()})",
        f"FFmpeg (downloaded on first use, SHA-256 pinned): {FFMPEG_PINNED_VERSION}",
    ]
    if deno_bin is not None:
        lines.append(
            f"Deno (bundled): {_deno_version(deno_bin)} sha256={compute_file_sha256(deno_bin)}"
        )
    else:
        lines.append("Deno: not bundled")
    lines.append("")
    lines.append("Python packages (requirements.txt, hash-locked):")
    lines.extend(f"  {name}=={version}" for name, version in sorted(pins.items()))
    path = release_dir / "BUILD_INFO.txt"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return path


def _build_pyinstaller_args(
    *,
    mode: str,
    include_deno: bool,
    console: bool,
    dist_dir: Path,
) -> tuple[list[str], Path | None, Path | None]:
    """Assemble verified PyInstaller arguments for PySide6, curl_cffi, and yt-dlp[default]."""
    work_dir = PROJECT_ROOT / "build" / "pyinstaller_work"
    spec_dir = PROJECT_ROOT / "build"

    args: list[str] = [
        str(PROJECT_ROOT / "uniload.py"),
        "--noconfirm",
        "--clean",
        f"--name={_EXE_NAME}",
        f"--distpath={dist_dir}",
        f"--workpath={work_dir}",
        f"--specpath={spec_dir}",
        "--onefile" if mode == "onefile" else "--onedir",
        "--console" if console else "--windowed",
        "--noupx",
        f"--icon={PROJECT_ROOT / 'uniload_ui' / 'assets' / 'uniload.ico'}",
        f"--version-file={_write_version_file(spec_dir / 'version_info.txt')}",
        "--hidden-import=_cffi_backend",
        "--collect-all=curl_cffi",
        "--collect-all=yt_dlp_ejs",
        "--collect-data=certifi",
        "--copy-metadata=yt-dlp",
        "--copy-metadata=curl-cffi",
        "--copy-metadata=yt-dlp-ejs",
        # The user guide in three languages, read by uniload_ui/help_window.py
        f"--add-data={PROJECT_ROOT / 'uniload_ui' / 'help'}{os.pathsep}uniload_ui/help",
        # The program icon for windows and the About box (scripts/make_icon.py builds it)
        f"--add-data={PROJECT_ROOT / 'uniload_ui' / 'assets'}{os.pathsep}uniload_ui/assets",
    ]

    for mod_name in _EXCLUDED_DEV_MODULES:
        args.append(f"--exclude-module={mod_name}")

    python3t_dll = _find_python3t_dll()
    if python3t_dll is not None:
        args.append(f"--add-binary={python3t_dll}{os.pathsep}.")

    deno_bin = _find_real_deno_binary() if include_deno else None
    if deno_bin is not None:
        args.append(f"--add-binary={deno_bin}{os.pathsep}.")

    return args, python3t_dll, deno_bin


def missing_license_files() -> list[str]:
    """Return required license/notice files that are absent from the licenses folder."""
    return [name for name in _REQUIRED_LICENSE_FILES if not (_LICENSES_DIR / name).is_file()]


def _copy_licenses(target_dir: Path) -> Path:
    """Place the licenses folder next to UniLoadPro.exe, where users can find it."""
    destination = target_dir / "licenses"
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(_LICENSES_DIR, destination)
    return destination


def _package_release_zip(target_path: Path, zip_path: Path) -> None:
    """Package built EXE or onedir bundle into a portable ZIP archive."""
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if target_path.is_file():
            zf.write(target_path, arcname=target_path.name)
            for license_file in sorted(_LICENSES_DIR.glob("*")):
                if license_file.is_file():
                    zf.write(license_file, arcname=f"licenses/{license_file.name}")
            return
        base_parent = target_path.parent
        for file_path in sorted(target_path.rglob("*")):
            if file_path.is_file():
                zf.write(file_path, arcname=file_path.relative_to(base_parent).as_posix())


def _write_sha256_manifest(release_dir: Path, artifacts: list[Path]) -> Path:
    """Write SHA256SUMS.txt covering the files published for this release."""
    manifest_path = release_dir / "SHA256SUMS.txt"
    lines: list[str] = []
    for artifact in artifacts:
        if artifact.is_file():
            digest = compute_file_sha256(artifact)
            lines.append(f"{digest}  {artifact.name}")
    manifest_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return manifest_path


def find_inno_compiler() -> Path | None:
    """Locate ISCC.exe of Inno Setup 6 (per-user or machine-wide install)."""
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
        Path(os.environ.get("PROGRAMFILES", "")) / "Inno Setup 6" / "ISCC.exe",
        Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Inno Setup 6" / "ISCC.exe",
    ]
    return next((path for path in candidates if path.is_file()), None)


def build_installer(bundle_dir: Path, release_dir: Path) -> Path:
    """Compile installer/UniLoadPro.iss into release_dir; return the setup EXE."""
    compiler = find_inno_compiler()
    if compiler is None:
        raise RuntimeError("Inno Setup 6 не найден (ISCC.exe). Установите его через winget.")
    command = [
        str(compiler),
        "/Q",
        f"/DAppVersion={APP_VERSION_NUMBER}",
        f"/DSourceDir={bundle_dir}",
        f"/DOutputDir={release_dir}",
        str(_INSTALLER_SCRIPT),
    ]
    # Fixed tool and arguments, no shell
    subprocess.run(command, check=True)  # nosec B603
    setup = release_dir / f"{_EXE_NAME}_v{APP_VERSION_NUMBER}_Setup_win_amd64.exe"
    if not setup.is_file():
        raise RuntimeError(f"Установщик не создан: {setup}")
    return setup


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI build flags."""
    parser = argparse.ArgumentParser(
        description="Сборка переносимого EXE-файла UniLoad Pro через PyInstaller."
    )
    parser.add_argument(
        "--mode",
        choices=("onedir", "onefile"),
        default="onedir",
        help="onedir (быстрый старт, меньше ложных срабатываний) или onefile (один файл).",
    )
    parser.add_argument(
        "--no-deno",
        action="store_true",
        help="Не включать deno.exe внутрь сборки.",
    )
    parser.add_argument(
        "--console",
        action="store_true",
        help="Оставить консольное окно (удобно для первичной диагностики на другом ПК).",
    )
    parser.add_argument(
        "--dist-dir",
        type=Path,
        default=PROJECT_ROOT / "dist",
        help="Папка для собранной программы (по умолчанию dist).",
    )
    parser.add_argument(
        "--installer",
        action="store_true",
        help="Собрать также установщик (Inno Setup 6, только режим onedir).",
    )
    parser.add_argument(
        "--zip",
        action="store_true",
        help="Упаковать программу ещё и в ZIP (по умолчанию нет: пользователям выдаётся "
        "установщик; ZIP-копия не обновляется встроенной проверкой обновлений).",
    )
    parser.add_argument(
        "--allow-unlocked",
        action="store_true",
        help="Собрать, даже если установленные пакеты расходятся с requirements.txt "
        "(только для отладки, не для выпуска).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Execute PyInstaller build, optionally the installer and ZIP, and write SHA-256 sums."""
    opts = parse_args(argv)
    arch = detect_windows_arch()

    try:
        import PyInstaller.__main__ as pyinstaller_main
    except ImportError:
        print(
            "[ОШИБКА] PyInstaller не установлен в .venv. Выполните:\n"
            "  .venv\\Scripts\\python.exe -m pip install pyinstaller"
        )
        return 1

    print(f"=== СБОРКА UNILOAD PRO v{APP_VERSION_NUMBER} ({arch.upper()}, {opts.mode}) ===")

    absent = missing_license_files()
    if absent:
        print(f"[ОШИБКА] В папке licenses нет обязательных файлов: {', '.join(absent)}")
        return 1

    pins = read_locked_versions()
    mismatches = find_lock_mismatches(pins)
    if mismatches:
        print("[ОШИБКА] Окружение не совпадает с requirements.txt:")
        for line in mismatches:
            print(f"  - {line}")
        if not opts.allow_unlocked:
            print(
                "Установите точные версии: "
                ".venv\\Scripts\\python.exe -m pip install --require-hashes -r requirements.txt"
            )
            return 1
        print("[ВНИМАНИЕ] --allow-unlocked: сборка не годится для выпуска.")
    if arch == "arm64":
        print(
            "[ВНИМАНИЕ] Текущий Python имеет архитектуру ARM64. "
            "Собранный EXE запустится только на Windows ARM64. "
            "Для запуска на обычном ПК Intel/AMD (x64) выполните этот же скрипт "
            "в среде x64 Python."
        )

    pyi_args, python3t_dll, deno_bin = _build_pyinstaller_args(
        mode=opts.mode,
        include_deno=not opts.no_deno,
        console=opts.console,
        dist_dir=opts.dist_dir.resolve(),
    )

    print(f"  * Python 3.15 abi3t-compat (python3t.dll): {python3t_dll or 'не требуется'}")
    print(f"  * Встроенный Deno для YouTube: {deno_bin or 'не найден (не включён)'}")

    dist_dir = opts.dist_dir.resolve()
    old_bundle = dist_dir / _EXE_NAME
    if old_bundle.is_dir():
        try:
            shutil.rmtree(old_bundle)
        except OSError as exc:
            print(
                f"[ОШИБКА] Не удалось очистить {old_bundle}: {exc}\n"
                "Закройте запущенный из этой папки UniLoad Pro или укажите --dist-dir."
            )
            return 1

    pyinstaller_main.run(pyi_args)

    exe_path = (
        dist_dir / f"{_EXE_NAME}.exe"
        if opts.mode == "onefile"
        else dist_dir / _EXE_NAME / f"{_EXE_NAME}.exe"
    )
    if not exe_path.is_file():
        print(f"[ОШИБКА] Итоговый файл не найден: {exe_path}")
        return 1

    release_dir = PROJECT_ROOT / "release"
    release_dir.mkdir(parents=True, exist_ok=True)
    bundle_target = exe_path if opts.mode == "onefile" else exe_path.parent
    if opts.mode == "onedir":
        _copy_licenses(exe_path.parent)
    # Only list files that are actually published next to SHA256SUMS.txt
    published: list[Path] = []
    zip_path: Path | None = None
    if opts.zip:
        zip_name = f"{_EXE_NAME}_v{APP_VERSION_NUMBER}_win_{arch}_{opts.mode}.zip"
        zip_path = release_dir / zip_name
        _package_release_zip(bundle_target, zip_path)
        published.append(zip_path)
    setup_path: Path | None = None
    if opts.installer:
        if opts.mode != "onedir" or arch != "amd64":
            print("[ОШИБКА] Установщик собирается только для onedir и amd64.")
            return 1
        try:
            setup_path = build_installer(exe_path.parent, release_dir)
        except (RuntimeError, subprocess.CalledProcessError) as exc:
            print(f"[ОШИБКА] {exc}")
            return 1
        published.insert(0, setup_path)
    if opts.mode == "onefile":
        published_exe = release_dir / exe_path.name
        shutil.copy2(exe_path, published_exe)
        published.insert(0, published_exe)
    manifest_path = _write_sha256_manifest(release_dir, published) if published else None
    info_path = _write_build_info(
        release_dir, mode=opts.mode, arch=arch, pins=pins, deno_bin=deno_bin
    )

    print("--- Сборка завершена успешно ---")
    print(f"  * Исполняемый файл: {exe_path}")
    if zip_path is not None:
        print(f"  * Переносимый архив: {zip_path}")
    if setup_path is not None:
        print(f"  * Установщик: {setup_path}")
    if manifest_path is not None:
        print(f"  * Контрольные суммы: {manifest_path}")
    else:
        print("  * Файлов для выпуска нет: добавьте --installer (или --zip).")
    print(f"  * Состав сборки: {info_path}")
    print("  * Подпись кода: не выполнена (нужен сертификат; см. README.md).")
    return 0


if __name__ == "__main__":
    sys.exit(main())

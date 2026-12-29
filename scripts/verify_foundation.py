"""Automated architecture, isolation, security, and release integrity audit for UniLoad Pro."""

from __future__ import annotations

import ast
import re
import sys
import tempfile
from pathlib import Path
from typing import Final

PROJECT_ROOT: Final[Path] = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

EXPECTED_DIRS: Final[tuple[str, ...]] = (
    ".venv",
    "uniload_core",
    "uniload_core/engines",
    "uniload_core/locales",
    "uniload_ui",
    "tests",
    "scripts",
)

EXPECTED_FILES: Final[tuple[str, ...]] = (
    "pyproject.toml",
    "requirements.txt",
    "requirements-dev.txt",
    "uniload.py",
    "uniload_core/__init__.py",
    "uniload_core/config.py",
    "uniload_core/models.py",
    "uniload_core/security.py",
    "uniload_core/storage.py",
    "uniload_core/database.py",
    "uniload_core/components.py",
    "uniload_core/inspector.py",
    "uniload_core/manager.py",
    "uniload_core/settings.py",
    "uniload_core/i18n.py",
    "uniload_core/locales/__init__.py",
    "uniload_core/locales/ru.py",
    "uniload_core/locales/kk.py",
    "uniload_core/locales/en.py",
    "uniload_core/netpin.py",
    "uniload_core/ytdlp_guard.py",
    "uniload_core/engines/__init__.py",
    "uniload_core/engines/base.py",
    "uniload_core/engines/cancellation.py",
    "uniload_core/engines/staging.py",
    "uniload_core/engines/turbo_engine.py",
    "uniload_core/engines/media_engine.py",
    "uniload_ui/__init__.py",
    "uniload_ui/__main__.py",
    "uniload_ui/theme.py",
    "uniload_ui/components_dialog.py",
    "uniload_ui/help_window.py",
    "uniload_ui/app_update_dialog.py",
    "uniload_ui/new_link_dialog.py",
    "uniload_ui/risky_files.py",
    "uniload_core/app_update.py",
    "uniload_core/error_text.py",
    "uniload_core/file_marks.py",
    "scripts/sign_update.py",
    "installer/UniLoadPro.iss",
    "installer/Kazakh.isl",
    "uniload_ui/help/ru.md",
    "uniload_ui/help/kk.md",
    "uniload_ui/help/en.md",
    "uniload_core/openpgp.py",
    "uniload_core/transfer.py",
    "uniload_core/trust_keys.py",
    "uniload_core/ytdlp_update.py",
    "uniload_ui/widgets.py",
    "uniload_ui/workers.py",
    "uniload_ui/add_dialog.py",
    "uniload_ui/explorer_tree.py",
    "uniload_ui/downloads_table.py",
    "uniload_ui/details_panel.py",
    "uniload_ui/messages.py",
    "uniload_ui/v13_app.py",
    "uniload_ui/settings_dialog.py",
    "uniload_ui/about_dialog.py",
    "tests/__init__.py",
    "tests/conftest.py",
    "tests/file_site.py",
    "tests/test_security.py",
    "tests/test_storage_and_db.py",
    "tests/test_media_and_components.py",
    "tests/test_turbo_engine.py",
    "tests/test_ui_v13.py",
    "tests/test_audit_fixes.py",
    "tests/test_settings.py",
    "tests/test_i18n.py",
    "tests/test_theme.py",
    "tests/test_components_update.py",
    "tests/test_help.py",
    "tests/test_app_update.py",
    "tests/test_browser.py",
    "tests/test_media_find.py",
    "tests/test_core_15_1.py",
    "tests/test_core_15_2.py",
    "tests/test_core_15_2_1.py",
    "tests/test_history_15_2_1.py",
    "tests/test_security_15_2_1.py",
    "tests/test_table_15_2_1.py",
    "tests/test_ui_15_2_1.py",
    "tests/test_ui_15_2.py",
    "tests/test_ui_15_1.py",
    "tests/test_ui_accessibility.py",
    "tests/fixtures/ytdlp_release/SHA2-256SUMS",
    "tests/fixtures/ytdlp_release/SHA2-256SUMS.sig",
    "licenses/QT_LGPL_NOTICE.txt",
    "licenses/LGPL-3.0.txt",
    "licenses/GPL-3.0.txt",
    "licenses/WebView2-LICENSE.txt",
    "licenses/comtypes-LICENSE.txt",
    "uniload_ui/assets/webview2/WebView2.tlb",
    "uniload_ui/assets/webview2/WebView2Loader.dll",
    "tests/test_hardening.py",
    "scripts/build_exe.py",
    "scripts/verify_foundation.py",
)

FORBIDDEN_LEGACY_IMPORTS: Final[frozenset[str]] = frozenset(
    {
        "fake_useragent",
        "aiohttp",
        "distutils",
        "cgi",
        "optparse",
        "asyncore",
        "imp",
    }
)

# GPL/commercial-only Qt bindings: the closed commercial build must use PySide6 (LGPL-3.0)
FORBIDDEN_GPL_QT_BINDINGS: Final[frozenset[str]] = frozenset({"PyQt5", "PyQt6", "sip"})

FORBIDDEN_CORE_UI_IMPORTS: Final[frozenset[str]] = frozenset(
    {
        "PyQt6",
        "PySide6",
        "tkinter",
        "uniload",
        "uniload_ui",
    }
)

FORBIDDEN_DANGEROUS_CALLS: Final[frozenset[str]] = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "os.system",
        "os.popen",
        "pickle.loads",
        "pickle.load",
    }
)


def _collect_imports(tree: ast.AST) -> set[str]:
    """Return all top-level and dotted module names imported in an AST."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name)
                found.add(alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found.add(node.module.split(".", 1)[0])
    return found


def _scan_security_ast(py_file: Path, tree: ast.AST, source_text: str) -> list[str]:
    """Check one Python source file for forbidden insecure or legacy patterns."""
    problems: list[str] = []
    rel = py_file.relative_to(PROJECT_ROOT).as_posix()
    imports = _collect_imports(tree)

    for bad_mod in sorted(FORBIDDEN_LEGACY_IMPORTS & imports):
        problems.append(f"{rel}: найден устаревший модуль '{bad_mod}'")

    # The only module allowed to ask urllib for something: the proxy settings of the system
    is_proxy_reader = rel == "uniload_core/system_proxy.py" and not re.search(
        r"urllib\.request\.(?!getproxies\(|proxy_bypass\()", source_text
    )
    if "urllib.request" in imports and not is_proxy_reader:
        problems.append(f"{rel}: найден разрозненный HTTP-клиент 'urllib.request'")

    if "nocheckcertificate" in source_text:
        problems.append(f"{rel}: обнаружено отключение проверки TLS (nocheckcertificate)")

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            call_name = ""
            if isinstance(func, ast.Name):
                call_name = func.id
            elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                call_name = f"{func.value.id}.{func.attr}"

            if call_name in FORBIDDEN_DANGEROUS_CALLS:
                problems.append(f"{rel}:{node.lineno}: запрещённый вызов '{call_name}'")

            for kw in node.keywords:
                if (
                    kw.arg == "shell"
                    and isinstance(kw.value, ast.Constant)
                    and kw.value.value is True
                ):
                    problems.append(f"{rel}:{node.lineno}: запрещённый параметр shell=True")
                if (
                    kw.arg == "verify"
                    and isinstance(kw.value, ast.Constant)
                    and kw.value.value is False
                ):
                    problems.append(f"{rel}:{node.lineno}: отключена проверка TLS (verify=False)")

    return problems


def check_structure() -> list[str]:
    """Verify every required directory and file from the approved architecture exists."""
    errors: list[str] = []
    for rel_dir in EXPECTED_DIRS:
        if not (PROJECT_ROOT / rel_dir).is_dir():
            errors.append(f"Отсутствует каталог: {rel_dir}")
    for rel_file in EXPECTED_FILES:
        if not (PROJECT_ROOT / rel_file).is_file():
            errors.append(f"Отсутствует файл: {rel_file}")
    return errors


def check_isolation_and_security() -> list[str]:
    """Verify strict UI/Core decoupling, clean v13 launcher, and zero forbidden constructs."""
    errors: list[str] = []
    scan_targets = [
        PROJECT_ROOT / "uniload.py",
        *sorted((PROJECT_ROOT / "uniload_core").rglob("*.py")),
        *sorted((PROJECT_ROOT / "uniload_ui").rglob("*.py")),
    ]
    for py_file in scan_targets:
        if not py_file.is_file():
            continue
        source_text = py_file.read_text(encoding="utf-8")
        try:
            tree = ast.parse(source_text, filename=str(py_file))
        except SyntaxError as exc:
            errors.append(f"{py_file.name}: синтаксическая ошибка ({exc})")
            continue

        errors.extend(_scan_security_ast(py_file, tree, source_text))

        for binding in sorted(FORBIDDEN_GPL_QT_BINDINGS & _collect_imports(tree)):
            rel = py_file.relative_to(PROJECT_ROOT).as_posix()
            errors.append(
                f"{rel}: импорт '{binding}' (GPL/коммерческая лицензия) — используйте PySide6"
            )

        if py_file.is_relative_to(PROJECT_ROOT / "uniload_core"):
            core_imports = _collect_imports(tree)
            leaks = sorted(FORBIDDEN_CORE_UI_IMPORTS & core_imports)
            for leak in leaks:
                rel = py_file.relative_to(PROJECT_ROOT).as_posix()
                errors.append(f"{rel}: нарушение изоляции ядра — импорт UI-модуля '{leak}'")

    # Verify legacy v12.0 UI code has been removed from root launcher
    launcher_text = (PROJECT_ROOT / "uniload.py").read_text(encoding="utf-8")
    if "class MainWindow" in launcher_text or "STYLESHEET" in launcher_text:
        errors.append("uniload.py всё ещё содержит старый интерфейс v12.0.")
    if "run_v13_ui" not in launcher_text:
        errors.append("uniload.py не подключён к точке входа нового интерфейса run_v13_ui.")

    return errors


def check_architecture_contracts() -> tuple[list[str], list[str]]:
    """Run live contract checks across every layer of uniload_core."""
    errors: list[str] = []
    info_lines: list[str] = []

    from uniload_core import config, models, security, settings, storage
    from uniload_core.components import ComponentManager
    from uniload_core.engines import (
        DownloadController,
        MediaEngine,
        TurboEngine,
        build_ytdlp_format_selector,
        quality_limit,
    )
    from uniload_core.inspector import LinkInspector
    from uniload_core.manager import DownloadManager

    if config.APP_VERSION_NUMBER != "15.3.1":
        errors.append(f"Ожидалась версия 15.3.1, найдена {config.APP_VERSION_NUMBER}.")
    if config.DEFAULT_CONFIG.threads != 8 or settings.AppSettings().threads != 8:
        errors.append("Нарушен контракт: число потоков по умолчанию не равно 8.")
    if config.MAX_THREADS != 32 or settings.clamp_threads(1000) != config.MAX_THREADS:
        errors.append("Нарушен контракт: потолок потоков не равен 32 или не соблюдается.")
    if config.MAX_MEDIA_FRAGMENT_THREADS > 16:
        errors.append("Нарушен контракт: медиа-движку разрешено больше 16 фрагментов.")
    if config.DEFAULT_CONFIG.impersonate_profile != "chrome":
        errors.append("Нарушен контракт: профиль браузера curl_cffi не равен 'chrome'.")

    ssrf_blocked = False
    try:
        security.validate_url("http://127.0.0.1/test")
    except security.SSRFBlockedError:
        ssrf_blocked = True
    if not ssrf_blocked:
        errors.append("SSRF-защита не заблокировала 127.0.0.1.")

    if security.sanitize_filename("../../CON.exe") != "_CON.exe":
        errors.append("Нарушена санитизация системных имён Windows.")

    if storage.classify_media_category("track.mp3") != models.MediaCategory.AUDIO:
        errors.append("Аудиофайлы не направляются в категорию AUDIO.")
    if storage.classify_media_category("movie.mp4") != models.MediaCategory.VIDEO:
        errors.append("Видеофайлы не направляются в категорию VIDEO.")
    if storage.classify_media_category("setup.exe") != models.MediaCategory.FILE:
        errors.append("Прочие файлы не направляются в категорию FILE.")

    if quality_limit("720p") != 720 or "bestaudio" not in build_ytdlp_format_selector("video"):
        errors.append("Нарушен селектор качества 720p в MediaEngine.")

    ctx = models.RequestContext(cookies={"sid": "1"}, referer="https://example.com")
    if not ctx.cookies or not ctx.referer:
        errors.append("Нарушен контракт RequestContext для будущего браузера.")

    with tempfile.TemporaryDirectory() as tmp_str:
        tmp_dir = Path(tmp_str)
        with DownloadManager(base_data_dir=tmp_dir) as manager:
            comp_status = manager.inspect_components()
            paths = manager.paths

            _ = LinkInspector(config=manager.config)
            _ = TurboEngine(paths, config=manager.config)
            _ = MediaEngine(paths, ComponentManager(paths), config=manager.config)
            ctrl = DownloadController()
            if not ctrl.toggle_pause() or ctrl.toggle_pause():
                errors.append("Сбой переключения паузы в DownloadController.")

            deno_label = (
                f"найден ({comp_status.deno_path})"
                if comp_status.deno_path
                else "не найден"
            )
            ffmpeg_label = (
                "установлены"
                if comp_status.has_ffmpeg_suite
                else "автозагрузка с SHA-256 при первом медиа-запуске"
            )
            info_lines.append(f"Версия релиза: {config.APP_VERSION}")
            info_lines.append(f"Python: {sys.version.split()[0]} ({comp_status.arch})")
            info_lines.append(f"Папка Видео Проводника: {paths.videos_dir}")
            info_lines.append(f"Папка Музыка Проводника: {paths.music_dir}")
            info_lines.append(f"Папка Загрузки Проводника: {paths.downloads_dir}")
            info_lines.append(f"Deno: {deno_label}")
            info_lines.append(f"FFmpeg+FFprobe: {ffmpeg_label}")

    return errors, info_lines


def main() -> int:
    """Execute all release audit stages and print a screen-reader-friendly report."""
    from uniload_core.config import APP_VERSION_NUMBER

    print(f"=== АУДИТ РЕЛИЗА UNILOAD PRO v{APP_VERSION_NUMBER} ===")

    all_errors: list[str] = []

    struct_errors = check_structure()
    if struct_errors:
        print("[ОШИБКА] 1. Структура каталогов и файлов:")
        for err in struct_errors:
            print(f"  - {err}")
        all_errors.extend(struct_errors)
    else:
        print(
            f"[OK] 1. Структура проекта: все {len(EXPECTED_DIRS)} папок "
            f"и {len(EXPECTED_FILES)} файлов на месте."
        )

    sec_errors = check_isolation_and_security()
    if sec_errors:
        print("[ОШИБКА] 2. Изоляция ядра, чистота стыковки и безопасность:")
        for err in sec_errors:
            print(f"  - {err}")
        all_errors.extend(sec_errors)
    else:
        print(
            "[OK] 2. Изоляция ядра и безопасность: uniload_core отделён от UI, "
            "старый интерфейс v12.0 удалён, uniload.py запущен на v13.0."
        )

    contract_errors, info_lines = check_architecture_contracts()
    if contract_errors:
        print("[ОШИБКА] 3. Проверка контрактов архитектуры:")
        for err in contract_errors:
            print(f"  - {err}")
        all_errors.extend(contract_errors)
    else:
        print("[OK] 3. Базовые контракты архитектуры и движков подтверждены.")

    print("--- Сводка среды ---")
    for line in info_lines:
        print(f"  * {line}")

    if all_errors:
        print(f"ИТОГ: обнаружено проблем: {len(all_errors)}.")
        return 1

    print(
        "ИТОГ: быстрые проверки структуры и контрактов пройдены. "
        "Это не замена тестам: запустите также pytest, ruff и mypy."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

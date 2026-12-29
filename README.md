# UniLoad Pro

Загрузчик файлов и медиа для Windows: многопоточный движок Turbo (curl_cffi) и медиа-движок
(yt-dlp + FFmpeg). Разработчик — Саурансофт.

<p align="center"><img src="brand/logo/uniload_logo_horizontal_on_light.png" alt="UniLoad Pro" width="420"></p>

**Лицензия: все права защищены.** Код открыт для просмотра, но это не open source:
копировать, изменять и распространять программу без письменного разрешения Саурансофт
нельзя (см. [LICENSE](LICENSE)). Сторонние компоненты — под своими лицензиями, см. `licenses/`.

Ветки: `main` — выпущенные версии, `develop` — текущая разработка. Изменения попадают в
`main` только через запрос на слияние (pull request) после зелёных автоматических проверок.

## Структура

| Путь | Назначение |
|---|---|
| `uniload.py` | Точка входа (запуск интерфейса) |
| `uniload_core/` | Ядро без зависимостей от интерфейса: безопасность, хранилище, БД, движки |
| `uniload_core/ytdlp_guard.py` | Защита от обращений во внутреннюю сеть для всех соединений yt-dlp |
| `uniload_core/settings.py` | Настройки пользователя: значения по умолчанию, проверка, хранение в `state.db` |
| `uniload_core/i18n.py`, `uniload_core/locales/` | Тексты интерфейса по ключам (`tr()`): казахский, русский и английский каталоги |
| `uniload_ui/` | Интерфейс на PySide6 (Qt for Python, LGPL-3.0) |
| `uniload_ui/browser_window.py`, `uniload_ui/webview2.py` | Встроенный браузер: окно с вкладками и движок WebView2 через `comtypes` |
| `uniload_ui/assets/webview2/` | `WebView2Loader.dll` и библиотека типов из WebView2 SDK |
| `uniload_core/places.py` | Закладки и история посещений |
| `uniload_ui/help/` | Справка для пользователя: `ru.md` (эталон), `kk.md`, `en.md` |
| `licenses/` | Тексты LGPL/GPL и уведомление о Qt — обязательно идут с каждой копией программы |
| `tests/` | Тесты pytest |
| `scripts/build_exe.py` | Сборка EXE (PyInstaller) и пакета выпуска |
| `scripts/verify_foundation.py` | Проверка архитектуры и запрещённых конструкций |
| `scripts/sign_update.py` | Ключ Саурансофт и подпись манифеста обновления программы |
| `scripts/make_icon.py` | Сборка `uniload.ico` и картинок установщика из `uniload_ui/assets/*.svg` |
| `scripts/make_logo.py` | Логотип «значок + UniLoad Pro» в `brand/logo/` (SVG в кривых и PNG) |
| `docs/` | Результаты проверок и план исправлений, начиная с [аудита 15.2.0](docs/audit-15.2.0.md) |
| `brand/` | Фирменный стиль: логотипы и шрифт Manrope (SIL OFL 1.1, `brand/fonts/OFL-Manrope.txt`); в программу не входит |
| `installer/` | Установщик Inno Setup: `UniLoadPro.iss`, казахские сообщения `Kazakh.isl` |
| `requirements.txt` | Lock-файл: точные версии зависимостей с SHA-256 |
| `requirements-dev.txt` | Lock-файл инструментов разработки и сборки (включает `requirements.txt`) |

## Окружение разработчика

Нужен Python 3.15 (x64 или ARM64, под ту архитектуру, для которой собирается EXE).

```powershell
py -3.15 -m venv .venv
.venv\Scripts\python.exe -m pip install --require-hashes -r requirements-dev.txt
```

`requirements-dev.txt` включает `requirements.txt` и добавляет инструменты разработки и сборки
(pytest, ruff, mypy, bandit, pip-audit, PyInstaller) — тоже с точными версиями и SHA-256.

## Проверки перед выпуском

```powershell
.venv\Scripts\ruff.exe check uniload.py uniload_core uniload_ui scripts tests
.venv\Scripts\mypy.exe uniload.py uniload_core uniload_ui scripts
.venv\Scripts\bandit.exe -q -r uniload.py uniload_core uniload_ui scripts
.venv\Scripts\pip-audit.exe
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe scripts\verify_foundation.py
```

## Сборка

```powershell
.venv\Scripts\python.exe scripts\build_exe.py --mode onedir --installer
```

ZIP-архив больше не собирается по умолчанию: пользователям выдаётся установщик, а ZIP-копия
не обновляется встроенной проверкой обновлений (новый установщик поставил бы вторую копию).
Для внутренних нужд его можно собрать флагом `--zip`.

`--installer` дополнительно собирает `UniLoadPro_v<версия>_Setup_win_amd64.exe` (нужен Inno Setup 6:
`winget install JRSoftware.InnoSetup`). Установщик ставит программу для текущего пользователя
без прав администратора в `%LOCALAPPDATA%\Programs\UniLoad Pro`, на казахском, русском или
английском; выбранный язык программа берёт при первом запуске
(`HKCU\Software\Sauransoft\UniLoad Pro\InstallLanguage`). При удалении данные пользователя остаются,
о данных браузера установщик спрашивает.

## Выпуск обновления программы

Ключ подписи Саурансофт (Ed25519) лежит вне проекта: `%USERPROFILE%\SauransoftKeys\uniload-update-ed25519.pem`.
Открытая часть встроена в `uniload_core/trust_keys.py`. **Храните резервную копию ключа на
отдельном носителе: без него установленным копиям нельзя будет выпустить обновление.**

1. Собрать установщик (`--installer`) и выложить его на сайт.
2. Подписать манифест:
   ```powershell
   .venv\Scripts\python.exe scripts\sign_update.py sign --key %USERPROFILE%\SauransoftKeys\uniload-update-ed25519.pem --installer release\UniLoadPro_v16.0.0_Setup_win_amd64.exe --version 16.0.0 --url https://github.com/SauranSoft/uniload-pro/releases/download/v16.0.0/UniLoadPro_v16.0.0_Setup_win_amd64.exe --notes notes.json --out site\uniload
   ```
3. Создать выпуск `vX.Y.Z` в GitHub Releases и приложить установщик, `SHA256SUMS.txt`,
   `manifest.json` и `manifest.json.sig`. Программа берёт описание по адресу `UPDATE_SITE_BASE`
   (`uniload_core/config.py`) = `…/releases/latest/download`, то есть из последнего выпуска;
   поэтому `--url` установщика указывает на `…/releases/download/vX.Y.Z/<файл>`.

Выпускаются только стабильные версии. До слияния в `main` GitHub собирает установщик
(`.github/workflows/release.yml`), ставит его и запускает программу; сам он ничего не публикует,
ключ подписи туда не передаётся.

Скрипт откажется собирать, если установленные пакеты расходятся с `requirements.txt`.
Результат лежит в `release/`: установщик (с `--installer`), `SHA256SUMS.txt` и `BUILD_INFO.txt` (точный
состав: версии Python и пакетов, версия и хеш встроенного Deno, закреплённая версия FFmpeg).

Подпись кода пока не выполняется. Для коммерческого распространения нужен сертификат
подписи кода (OV/EV или Azure Trusted Signing). Подписывать нужно и `UniLoadPro.exe`, и
установщик, иначе SmartScreen будет предупреждать пользователей.

## Обновление зависимостей

1. Обновить пакеты в `.venv` и прогнать все проверки.
2. Перегенерировать `requirements.txt` (имя==версия + хеши всех Windows-файлов и sdist с PyPI).
   Обычно это делает Dependabot: раз в неделю он открывает запросы на слияние в `develop`
   и сам обновляет хеши в `requirements.txt` и `requirements-dev.txt`. Инструменты разработки
   пересобираются так: `uv pip compile` с `-c requirements.txt --generate-hashes
   --python-version 3.15 --python-platform windows`, затем общие с `requirements.txt` пакеты
   удаляются из результата (они подключаются строкой `-r requirements.txt`).
3. Если yt-dlp обновился, убедиться, что проходит `tests/test_hardening.py::test_guard_installs_on_bundled_ytdlp`.
   Без этого сетевая защита медиа-движка не включится, и загрузка медиа будет остановлена.
4. FFmpeg закреплён в `uniload_core/config.py` (`FFMPEG_PINS_BY_ARCH`): URL месячной сборки
   BtbN и её SHA-256. Чтобы обновить, возьмите новую месячную сборку `autobuild-YYYY-MM-..`
   и значения из её `checksums.sha256`.

## Лицензия Qt (LGPL-3.0) — что соблюдать

Интерфейс использует PySide6 и Qt под LGPL-3.0. Это разрешает закрытую платную программу при
условиях:

- Qt и PySide6 не изменяются и остаются отдельными DLL/модулями (режим сборки `onedir`).
  Пользователь должен иметь возможность заменить их своей версией. Не переходите на `onefile`
  для выпусков и не объединяйте Qt со своим кодом.
- Папка `licenses/` (уведомление и тексты LGPL-3.0/GPL-3.0) кладётся рядом с EXE;
  сборка без неё не запускается.
- Лицензионное соглашение (EULA) и подписка не должны запрещать замену библиотек Qt
  и обратную разработку в объёме, нужном для отладки таких замен (п. 4 LGPL-3.0).
- Окно «О программе» упоминает Qt/PySide6 и LGPL-3.0 и открывает папку `licenses`.

## Данные пользователя

`%LOCALAPPDATA%\UniLoadPro`: `state.db` (история и настройки), `state.backup.db` и
`state.backup-old.db` (последняя и вчерашняя копии), `logs\` (ссылки в журнале маскируются),
`staging\` (недокачанные части хранятся 7 дней, готовые файлы ждут там переноса в свою папку),
`bin\` (FFmpeg), `browser\` (профиль WebView2 и `places.db` с закладками и историей посещений),
`uniload.lock` (защита от второго экземпляра).

Папки загрузки по умолчанию: «Видео» и «Музыка» Windows, `Загрузки\UniLoad`; их можно
сменить в окне «Настройки».

## Запланировано

Обновление идёт этапами. Ошибки, найденные в 15.2.0, и порядок их исправления описаны в
[docs/audit-15.2.0.md](docs/audit-15.2.0.md).

| Версия | Содержание |
|---|---|
| 14.0 ✅ | Основа настроек, потоки 1–32, папки загрузки, меню, «О программе» |
| 14.1 ✅ | Казахский, русский и английский интерфейс; язык Windows при первом запуске |
| 14.2 ✅ | Тёмная, светлая и системная тема |
| 14.3 ✅ | Компоненты: переустановка и обновление yt-dlp, FFmpeg, Deno |
| 14.4 ✅ | Полная справка на трёх языках (F1) |
| 15.0 ✅ | Установщик, обновление программы с подписью Саурансофт |
| 15.1 ✅ | Критические исправления: сжатые файлы, быстрая отмена, списки с клавиатуры, сообщения об обновлениях, крупный текст |
| 15.2 ✅ | Надёжность: плейлисты, повторные попытки, восстановление истории, расширения файлов, перевод ошибок |
| 15.2.1 ✅ | Целость файлов и истории: сверка с сервером при докачке, сохранность готового файла, резервная копия, быстрая таблица |
| 15.2.2 ✅ | Видео и обрывы связи: ожидание интернета, системный прокси и VPN, отмена FFmpeg, прямые эфиры |
| 15.3 ✅ | Удобство: очередь загрузок, полная история и сортировка, размер окна, сигнал на панели задач |
| 15.3.1 ✅ | Качество и имена видео, остановка очереди при отключённом диске, запрет сна во время загрузки, настройки без ожидания |
| 16.0 ✅ | Встроенный браузер: вкладки, поиск видео на странице, загрузки со входом на сайт, закладки, история, настройки |
| 16.x | Почта для обратной связи и сайт (адрес обновлений), проверка казахского текста носителем языка |

Далее:
- Подписка и лицензирование.

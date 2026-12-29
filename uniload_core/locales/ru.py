"""Russian interface text (reference catalog: every key must exist here)."""

from __future__ import annotations

from typing import Final

MESSAGES: Final[dict[str, str]] = {
    # Storage
    "storage.error.folder_unavailable": (
        "Папка сохранения недоступна: {path}. Проверьте, что диск подключён, или выберите "
        "другую папку в окне «Настройки»."
    ),
    # Errors of links, network and sites; playlist report; history recovery
    "storage.error.name_taken": (
        "В папке слишком много файлов с именем {name}. Уберите лишние и повторите загрузку."
    ),
    "storage.error.part_missing": (
        "Временный файл {name} пропал до конца загрузки. Скачайте файл ещё раз."
    ),
    "storage.error.move_failed": (
        "Файл скачан и сохранён, но не перенесён в папку {folder}: {error}. Выберите «Повторить "
        "перенос» или «Сохранить в другую папку»."
    ),
    "storage.error.read_only": (
        "В папку нельзя записывать файлы: {path}. Выберите другую папку в окне «Настройки»."
    ),
    "security.url.empty": "Ссылка пустая.",
    "security.url.too_long": "Ссылка длиннее {limit} знаков.",
    "security.url.control_chars": "В ссылке есть недопустимые управляющие знаки.",
    "security.url.bad_scheme": (
        "Поддерживаются только ссылки, которые начинаются с http:// или https://."
    ),
    "security.url.no_host": "В ссылке нет адреса сайта.",
    "security.url.bad_host": "Недопустимый адрес сайта: {host}.",
    "security.url.bad_port": "В ссылке неверный номер порта.",
    "security.dns_failed": "Сайт {host} не найден. Проверьте адрес и подключение к интернету.",
    "security.internal_address": (
        "Адрес {host} относится к внутренней сети. Загрузка с таких адресов запрещена."
    ),
    "security.internal_resolved": (
        "Сайт {host} ведёт на адрес внутренней сети {ip}. Загрузка с таких адресов запрещена."
    ),
    "security.downgrade": (
        "Сайт перенаправил с защищённого соединения HTTPS на незащищённое HTTP. Загрузка "
        "остановлена."
    ),
    "security.path_outside": "Путь {path} выходит за пределы разрешённой папки.",
    "net.dns": "Сайт не найден. Проверьте адрес и подключение к интернету.",
    "net.connect": "Не удалось подключиться к серверу. Проверьте интернет или повторите позже.",
    "net.timeout": "Сервер не ответил вовремя.",
    "net.tls": (
        "Не удалось проверить защищённое соединение с сайтом. Проверьте дату и время Windows."
    ),
    "net.proxy": "Прокси-сервер не пропустил соединение.",
    "net.dropped": "Соединение с сервером оборвалось.",
    "net.bad_reply": (
        "Сервер прислал ответ с ошибкой, файл скачать нельзя. Повторите позже или возьмите другую "
        "ссылку."
    ),
    "net.other": "Сетевая ошибка (код curl {code}).",
    "media.error.private": "закрытое видео, смотреть его может только владелец и приглашённые",
    "media.error.members": "видео только для платных подписчиков канала",
    "media.error.bot": "сайт просит подтвердить, что вы не робот. Повторите позже",
    "media.error.age": "видео с возрастным ограничением, нужен вход в аккаунт",
    "media.error.geo": "видео недоступно в вашей стране",
    "media.error.removed": "видео удалено",
    "media.error.not_started": "трансляция или премьера ещё не началась",
    "media.error.drm": "видео защищено от копирования (DRM)",
    "media.error.login": "сайт показывает видео только после входа в аккаунт",
    "media.error.live": (
        "это прямой эфир, программа скачивает только готовые записи. Повторите, когда эфир "
        "закончится и сайт сохранит запись"
    ),
    "media.error.transport": "сайт передаёт это видео способом, который программа не поддерживает",
    "media.error.unsupported": "на этой странице не найдено видео, которое можно скачать",
    "media.error.no_format": "сайт не отдал видео в выбранном качестве",
    "media.error.unavailable": "видео недоступно",
    "core.media.playlist_failed": "Не скачано видео из плейлиста: {count}",
    "core.media.playlist_failed_more": "и ещё {count}",
    "core.media.playlist_interrupted": (
        "Плейлист остановлен, нет связи: {reason} Команда «Скачать заново» продолжит его, "
        "готовые файлы повторно не скачиваются."
    ),
    "main.playlist.partial": "Готово, но часть плейлиста не скачана",
    "main.queue.unverified": "Файлов, полноту которых проверить нельзя: {count}",
    "main.queue.partial": "Плейлистов, скачанных не полностью: {count}",
    "main.recovery.title": "История загрузок восстановлена",
    "main.recovery.from_backup": (
        "Файл истории был повреждён. Программа вернула историю и настройки из резервной копии, "
        "последние записи могли пропасть. Скачанные файлы не затронуты.\n\nПовреждённый файл "
        "сохранён: {path}"
    ),
    "main.recovery.lost": (
        "Файл истории пропал или оказался пустым. Программа вернула историю и настройки из "
        "резервной копии, последние записи могли пропасть. Скачанные файлы не затронуты."
    ),
    "main.recovery.empty": (
        "Файл истории был повреждён, а резервной копии нет. История и настройки начаты заново. "
        "Скачанные файлы не затронуты.\n\nПовреждённый файл сохранён: {path}"
    ),
    # Menu bar
    "menu.file": "&Файл",
    "menu.file.new": "Новая загрузка…\tCtrl+N",
    "menu.file.import": "Импорт списка ссылок…\tCtrl+O",
    "menu.file.exit": "Выход",
    "menu.tools": "С&ервис",
    "menu.tools.settings": "Настройки…\tCtrl+,",
    "menu.help": "&Справка",
    "menu.help.about": "О программе",
    "menu.tools.components": "Компоненты…",
    "menu.help.contents": "Справка\tF1",
    "menu.help.check_updates": "Проверить обновления программы…",
    "menu.file.focus_url": "Перейти к строке ссылки\tCtrl+L",
    "menu.download": "&Загрузка",
    "menu.download.pause": "Приостановить",
    "menu.download.resume": "Продолжить",
    "menu.download.cancel": "Отменить загрузку…",
    "menu.download.restart": "Начать заново…",
    "menu.download.cancel_waiting": "Отменить все ожидающие…",
    "menu.download.reveal": "Показать в Проводнике\tCtrl+Shift+O",
    "menu.download.copy_sha": "Скопировать SHA-256",
    "menu.download.copy_url": "Скопировать ссылку",
    "menu.download.clear": "Очистить историю…",
    "menu.view": "&Вид",
    "menu.view.details": "Панель сведений\tCtrl+I",
    "menu.view.refresh": "Обновить список\tF5",
    "menu.view.sort": "Сортировка",
    "menu.view.sort.ascending": "По возрастанию",
    "menu.view.sort.descending": "По убыванию",
    # Settings window
    "settings.title": "Настройки",
    "settings.sections.accessible": "Разделы настроек",
    "settings.section.downloads": "Загрузка",
    "settings.section.folders": "Папки",
    "settings.ok": "ОК",
    "settings.cancel": "Отмена",
    "settings.reset_default": "По умолчанию",
    "settings.not_saved_title": "Настройки не сохранены",
    "settings.saved_status": "Настройки сохранены",
    "settings.saved_for_next": (
        "Настройки сохранены. Папки и число потоков изменятся со следующего файла"
    ),
    "settings.busy_title": "Идёт загрузка",
    "settings.threads.label": "&Потоков на один файл:",
    "settings.threads.accessible": "Число потоков на один файл, от {min} до {max}",
    "settings.threads.hint": (
        "По умолчанию {default}. Больше потоков ускоряет загрузку с быстрых серверов. Файл "
        "делится на части не меньше 8 МБ, поэтому небольшим файлам достаётся меньше "
        "потоков: файл на 20 МБ качается в 2 потока, файл меньше 8 МБ — в один."
    ),
    "settings.threads.reset_accessible": "Вернуть число потоков по умолчанию",
    "settings.threads.warning": (
        "Больше {threshold} потоков: часть серверов примет это за атаку и временно "
        "заблокирует загрузку. Для видеосайтов программа всё равно использует не больше "
        "{media_max} потоков."
    ),
    "settings.threads.single_thread_sites": (
        "Google Диск, Mega, Яндекс Диск и Облако Mail.ru всегда загружаются в один поток: "
        "эти сайты повреждают файлы при многопоточной загрузке."
    ),
    "settings.folders.intro": (
        "Куда сохранять загрузки. Внутри выбранной папки файлы раскладываются по подпапкам "
        "сайтов."
    ),
    "settings.folder.video": "&Видео:",
    "settings.folder.music": "&Музыка:",
    "settings.folder.files": "&Другие файлы:",
    "settings.folder.video.name": "видео",
    "settings.folder.music.name": "музыки",
    "settings.folder.files.name": "других файлов",
    "settings.folder.path_accessible": "Папка для {name}",
    "settings.folder.browse": "Обзор…",
    "settings.folder.browse_accessible": "Выбрать папку для {name}",
    "settings.folder.reset_accessible": "Вернуть папку по умолчанию для {name}",
    "settings.folder.default_hint.video": "По умолчанию: папка «Видео» Windows",
    "settings.folder.default_hint.music": "По умолчанию: папка «Музыка» Windows",
    "settings.folder.default_hint.files": "По умолчанию: «Загрузки\\UniLoad»",
    "settings.folder.custom_hint": "Выбрана своя папка",
    "settings.folder.pick_title": "Папка для {name}",
    "settings.folder.invalid_title": "Эту папку нельзя использовать",
    "settings.folder.error.not_absolute": "Укажите полный путь к папке.",
    "settings.folder.error.unavailable": (
        "Папка недоступна: {path}. Проверьте, что диск подключён."
    ),
    "settings.folder.error.system": (
        "Это системная папка Windows: {path}. Выберите папку для своих файлов."
    ),
    "settings.folder.error.app_data": (
        "В этой папке UniLoad Pro хранит свои служебные данные: {path}. Выберите другую "
        "папку."
    ),
    "settings.folder.error.not_dir": "Это не папка: {path}.",
    "settings.folder.error.read_only": (
        "В папку нельзя записывать файлы: {path}. Выберите другую папку или проверьте "
        "права доступа."
    ),
    "settings.section.language": "Язык",
    "settings.language.label": "&Язык интерфейса:",
    "settings.language.accessible": "Язык интерфейса",
    "settings.language.hint": (
        "Язык меняется после перезапуска программы. При первом запуске UniLoad Pro "
        "выбирает язык Windows."
    ),
    "settings.language.restart_title": "Перезапуск программы",
    "settings.language.restart_text": (
        "Язык интерфейса изменится после перезапуска. Перезапустить UniLoad Pro сейчас?"
    ),
    "settings.section.browser": "Браузер",
    "settings.browser.home": "&Домашняя страница:",
    "settings.browser.home.hint": (
        "Если поле пустое, открывается главная страница выбранной поисковой системы."
    ),
    "settings.browser.home.wrong": "Адрес домашней страницы введён с ошибкой. Пример: example.com",
    "settings.browser.search": "&Поисковая система:",
    "settings.browser.search.accessible": "Поисковая система",
    "settings.browser.search.duckduckgo": "DuckDuckGo",
    "settings.browser.search.google": "Google",
    "settings.browser.search.bing": "Bing",
    "settings.browser.search.yandex": "Яндекс",
    "settings.browser.login": "Передавать загрузкам &вход на сайт",
    "settings.browser.login.hint": (
        "Загрузка из браузера получает cookies своего сайта, поэтому скачивается и то, "
        "что открывается только после входа. Без этого файлы за входом получает сам "
        "браузер, а видео могут не скачаться."
    ),
    "settings.browser.passwords": "Предлагать &сохранять пароли",
    "settings.browser.clear": "&Очистить данные браузера…",
    "settings.section.updates": "Обновления",
    "settings.updates.check_at_start": "&Проверять обновления при запуске",
    "settings.updates.hint": (
        "Не чаще раза в сутки программа обращается к странице выпусков UniLoad Pro на "
        "GitHub. Без вашего согласия ничего не скачивается и не устанавливается."
    ),
    "settings.section.appearance": "Оформление",
    "settings.theme.label": "&Тема:",
    "settings.theme.accessible": "Тема оформления",
    "settings.theme.system": "Как в Windows",
    "settings.theme.dark": "Тёмная",
    "settings.theme.light": "Светлая",
    "settings.theme.hint": (
        "Тема меняется сразу, без перезапуска. «Как в Windows» следует режиму приложений "
        "Windows (Параметры → Персонализация → Цвета) и переключается вместе с ним."
    ),
    # About window
    "about.title": "О программе",
    "about.version": "Версия {version}",
    "about.developer": "Разработчик: {developer}",
    "about.developer_name": "Саурансофт",
    "about.copyright": "© {year} {developer}. Все права защищены.",
    "about.whats_new_heading": "Что нового в версии {version}",
    "about.whats_new_accessible": "Список изменений в этой версии",
    "about.whats_new_body": (
        "16.0.0\n"
        "• Встроенный браузер: кнопка «Браузер» рядом с кнопкой «Проверить и скачать». В "
        "нём есть вкладки, поиск, закладки и история.\n"
        "• Кнопка «Скачать» внизу браузера показывает видео и аудио, которые нашлись на "
        "странице.\n"
        "• Файлы с сайтов идут прямо в очередь программы, в том числе доступные только "
        "после входа.\n"
        "• Поле ссылки само решает: видео и файлы скачиваются, обычная страница "
        "открывается в браузере.\n"
        "• В настройках появился раздел «Браузер»: домашняя страница, поисковая система, "
        "пароли, очистка данных."
    ),
    "about.third_party_heading": "Сторонние компоненты",
    "about.third_party_body": (
        "Интерфейс построен на Qt и PySide6 (Qt for Python) по лицензии LGPL-3.0. Вы "
        "вправе заменить библиотеки Qt в папке программы своей версией. Медиа загружаются "
        "с помощью yt-dlp, FFmpeg и Deno, файлы — с помощью curl_cffi. Тексты лицензий "
        "лежат в папке licenses рядом с программой."
    ),
    "about.open_licenses": "Открыть папку лицензий",
    "about.licenses_missing_title": "Папка не найдена",
    "about.licenses_missing": (
        "Папка лицензий не найдена: {path}. Переустановите программу из исходного архива."
    ),
    "about.close": "Закрыть",
    # Download core and engines
    "core.component.bad_redirect": "Некорректное перенаправление без заголовка Location.",
    "core.component.http_status": "Сервер вернул код HTTP {status}.",
    "core.component.archive_too_large": "Размер архива превышает безопасный лимит загрузки.",
    "core.component.too_many_redirects": (
        "Превышен лимит перенаправлений при скачивании компонента."
    ),
    "core.component.member_too_large": "Размер файла {name} превышает безопасный лимит.",
    "core.component.unpack_overflow": "Обнаружено превышение размера при распаковке архива.",
    "core.component.extracted_broken": "Извлечённый файл {name} повреждён или пуст.",
    "core.component.checksum_mismatch": (
        "Контрольная сумма SHA-256 архива {name} не совпала с закреплённой в программе: "
        "архив отклонён."
    ),
    "core.component.install_failed": "Не удалось установить {name}: {error}",
    "core.component.binaries_missing": "В архиве FFmpeg не найдены ffmpeg.exe и ffprobe.exe.",
    "core.db.disk_full": (
        "На диске с данными программы закончилось место. Освободите место и повторите."
    ),
    "core.db.locked": (
        "Файл истории и настроек занят другой программой. Закройте её и повторите."
    ),
    "core.db.unavailable": "Файл истории и настроек недоступен: {reason}.",
    "core.db.move_interrupted": (
        "Файл скачан, но программа закрылась раньше, чем он попал в папку. Выберите «Повторить "
        "перенос» или «Сохранить в другую папку»."
    ),
    "core.db.interrupted": (
        "Загрузка прервана: программа была закрыта или аварийно завершена. Выберите "
        "«Скачать заново», чтобы продолжить с места остановки."
    ),
    "core.inspect.audio_format": "Аудио {bitrate} ({ext})",
    "core.inspect.http_rejected": "Сервер отклонил запрос проверки (HTTP {status}).",
    "core.too_many_redirects": "Превышено максимальное количество перенаправлений.",
    "core.inspect.page_without_video": (
        "По ссылке открывается веб-страница, и видео на ней не найдено. Нужна прямая ссылка на "
        "файл."
    ),
    "core.inspect.page_video_failed": (
        "По ссылке открывается веб-страница, видео с неё получить не удалось: {reason}"
    ),
    "core.inspect.media_network_error": "Сетевая ошибка при анализе медиа-ссылки: {error}",
    "core.import.not_found": "Файл не найден: {path}",
    "core.import.too_large": "Файл списка слишком большой (максимум {max_mb} МБ).",
    "core.cancelled_by_user": "Загрузка отменена пользователем.",
    "core.progress.offline": "Жду интернет. Загрузка продолжится сама, когда он появится.",
    "core.progress.inspecting": "[{index}/{count}] Проверка ссылки...",
    "core.operation_cancelled": "Операция отменена пользователем.",
    "core.internal_error": "Внутренняя ошибка: {error_type}: {error}",
    "core.progress.error": "Ошибка: {reason}",
    "core.part_kept": (
        "Скачанная часть хранится 7 дней. Продолжить можно командой «Скачать заново», а если "
        "ссылка больше не действует, командой «Указать новую ссылку»."
    ),
    "core.disk.full": "На диске закончилось место.",
    "core.disk.insufficient": (
        "Недостаточно места на диске: доступно {free_mb} МБ, требуется {required_mb} МБ."
    ),
    "core.guard.internal_blocked": (
        "Заблокировано подключение к внутреннему адресу {ip} (узел {host}). Загрузка с "
        "таких адресов запрещена."
    ),
    "core.guard.resolve_failed": "Не удалось определить адрес узла {host}.",
    "core.guard.connect_failed": "Не удалось подключиться к {host}:{port}.",
    "core.guard.request_blocked": "Запрос заблокирован политикой безопасности: {error}",
    "core.guard.redirect_blocked": "Перенаправление заблокировано: {error}",
    "core.guard.unavailable": (
        "Сетевая защита yt-dlp недоступна (несовместимая версия yt-dlp). Загрузка медиа "
        "остановлена из соображений безопасности."
    ),
    "core.eta.hours": "{hours} ч {minutes:02d} мин",
    "core.eta.minutes": "{minutes} мин {seconds:02d} с",
    "core.eta.seconds": "{seconds} с",
    "core.media.installing_components": "Установка проверенных компонентов FFmpeg/FFprobe...",
    "core.media.internal_blocked": "Заблокирован запрос во внутреннюю сеть: {error}",
    "core.media.already_exists": "Файл уже существует (пропуск)...",
    "core.media.untitled": "Медиа",
    "core.media.postprocessing": "Обработка и склейка (FFmpeg)...",
    "core.media.preparing": "[{index}/{count}] Подготовка медиа-потока...",
    "core.media.nothing_downloaded": (
        "Ничего не скачано: источник не вернул ни одного доступного файла (пустой "
        "плейлист, все элементы отфильтрованы или недоступны)."
    ),
    "core.downloaded": "Загружено: {name}",
    "core.media.processing_done": "Обработка завершена",
    "core.turbo.assembly_cancelled": "Склейка отменена пользователем.",
    "core.turbo.size_mismatch": (
        "Нарушена целостность файла: получено {actual} байт вместо {expected}."
    ),
    "core.turbo.short_file": (
        "Сервер обещал {expected} байт, но дважды отдал только {actual}. Файл на сервере "
        "неполный."
    ),
    "core.turbo.size_unknown": (
        "Сервер не назвал размер файла, поэтому программа не может проверить, скачан ли он "
        "целиком."
    ),
    "core.turbo.checksum_mismatch": "Контрольная сумма сервера ({algo}) не совпала.",
    "core.turbo.already_exists": "Файл уже существует (пропуск): {name}",
    "core.turbo.mode_multi": "Турбо, потоков: {threads}",
    "core.turbo.mode_single": "Безопасный однопоточный режим",
    "core.turbo.verifying": "Проверка целостности: {name}",
    "core.turbo.assembling": "Склейка фрагментов: {name}",
    "core.turbo.bad_redirect": "Некорректное перенаправление без заголовка Location.",
    "core.turbo.http_error": "Сервер вернул ошибку HTTP {status}.",
    "core.turbo.page_instead": (
        "Сервер прислал веб-страницу вместо файла. Возможно, сеть просит войти: откройте этот "
        "сайт в браузере, затем повторите загрузку."
    ),
    "core.turbo.file_changed": "Файл на сервере изменился, загрузка начата заново.",
    "core.turbo.moving": "Перенос в папку: {name}",
    "core.turbo.browser_failed": (
        "Файл не получен до конца: браузеру пришлось прервать загрузку. Откройте страницу в "
        "браузере и скачайте файл ещё раз."
    ),
    "core.turbo.file_busy": "Файл {name} занят другой программой, перенос повторяется.",
    "core.turbo.other_file": (
        "Новая ссылка ведёт к другому файлу. Прежняя ссылка осталась без изменений."
    ),
    "core.turbo.link_cannot_resume": (
        "Сервер по новой ссылке не умеет продолжать загрузку с места остановки. Прежняя ссылка "
        "осталась без изменений."
    ),
    "core.turbo.range_ignored": "Сервер проигнорировал Range (вернул 200 OK).",
    "core.turbo.range_overflow": "Сервер прислал больше байт, чем запрошенный диапазон.",
    "core.turbo.unexpected_status": "Неожиданный код ответа HTTP {status}.",
    "core.turbo.oversized": (
        "Сервер прислал больше данных, чем заявил ({total} байт); загрузка остановлена."
    ),
    "core.turbo.requests_limited": "Сервер ограничил запросы (HTTP {status}).",
    "core.turbo.download_error": "Ошибка загрузки файла: {error}",
    "core.component.downloading": "Загрузка {name} {version} ({arch})...",
    "core.component.verifying": "Проверка контрольной суммы SHA-256 архива {name}...",
    "core.component.unpacking": "Распаковка {name}...",
    "core.component.binary_missing": "В архиве не найден файл {name}.",
    "core.ytdlp.broken_copy": "Загруженная копия yt-dlp повреждена или неполна.",
    "core.ytdlp.bad_archive": "Архив yt-dlp имеет недопустимую структуру и отклонён.",
    "core.ytdlp.signature_failed": (
        "Цифровая подпись yt-dlp не прошла проверку: файлы отклонены."
    ),
    "core.ytdlp.download_failed": "Не удалось скачать обновление yt-dlp: {error}",
    "core.ytdlp.self_test_failed": (
        "Новая версия yt-dlp не прошла самопроверку и не установлена: {reason}"
    ),
    "core.ytdlp.checking": "Поиск последней версии yt-dlp...",
    "core.ytdlp.downloading": "Загрузка yt-dlp {version}...",
    "core.ytdlp.verifying": "Проверка цифровой подписи yt-dlp...",
    "core.ytdlp.unpacking": "Распаковка yt-dlp...",
    "core.ytdlp.self_testing": "Самопроверка новой версии yt-dlp...",
    "core.app_update.signature_failed": (
        "Подпись обновления не прошла проверку ключом Саурансофт: обновление отклонено."
    ),
    "core.app_update.bad_manifest": (
        "Описание обновления повреждено или предназначено для другой программы."
    ),
    "core.app_update.not_configured": "Сервер обновлений программы пока не подключён.",
    "core.app_update.no_connection": (
        "Нет связи с сервером обновлений. Проверьте подключение к интернету и повторите."
    ),
    "core.app_update.download_failed": "Не удалось скачать обновление: {error}",
    "core.app_update.checking": "Проверка новой версии UniLoad Pro...",
    "core.app_update.downloading": "Загрузка UniLoad Pro {version}...",
    "core.app_update.verifying": "Проверка контрольной суммы установщика...",
    "core.app_update.checksum_failed": (
        "Установщик не совпал с подписанным описанием обновления: файл отклонён."
    ),
    "core.app_update.windows_only": "Обновление устанавливается только в Windows.",
    "core.app_update.start_failed": "Не удалось запустить установщик: {error}",
    # Main window
    "main.url.placeholder": "Вставьте ссылку на файл, видео или музыку и нажмите Enter...",
    "main.url.accessible": "Быстрый ввод ссылки для загрузки",
    "main.url.description": (
        "Вставьте ссылку и нажмите Enter. Видео или файл можно будет скачать, обычная страница "
        "откроется в браузере."
    ),
    "main.add": "Проверить и скачать",
    "main.add.accessible": "Проверить ссылку и начать загрузку",
    "main.add.tooltip": "Открыть окно проверки ссылки (Ctrl+N)",
    "main.browser": "Браузер",
    "main.browser.accessible": "Открыть встроенный браузер. Если в поле есть ссылка, откроется она",
    "main.import": "Импорт (.txt)",
    "main.import.accessible": "Импортировать список ссылок из текстового файла",
    "main.import.tooltip": "Импорт списка ссылок (Ctrl+O)",
    "main.pause": "Пауза",
    "main.resume": "Продолжить",
    "main.pause.accessible": "Приостановить или продолжить активную загрузку",
    "main.pause.tooltip": "Пауза / Продолжить (Пробел в таблице)",
    "main.cancel": "Отменить",
    "main.cancel.accessible": "Отменить текущую загрузку и удалить временные файлы",
    "main.restart": "Начать заново",
    "main.restart.accessible": "Перезапустить текущую загрузку с начала",
    "main.clear": "Очистить",
    "main.clear.accessible": "Очистить завершённые и ошибочные записи из истории",
    "main.update.available": "Доступна новая версия UniLoad Pro: {version}.",
    "main.update.now": "Обновить…",
    "main.update.later": "Позже",
    "main.status.ready": "Готово к работе",
    "main.status.disk_free": "Свободно: {free}  |  ",
    "main.busy_title": "Загрузка активна",
    "main.link.checking": "Проверка ссылки...",
    "main.starting": "Запуск загрузки...",
    "main.moving": "Перенос готового файла...",
    "main.save_elsewhere_title": "Куда сохранить файл {name}",
    "main.import.pick_title": "Выберите файл со списком ссылок",
    "main.import.filter": "Текстовые файлы (*.txt)",
    "main.import.error_title": "Ошибка импорта",
    "main.import.empty_title": "Пустой список",
    "main.import.empty_text": "В выбранном файле не найдено ссылок.",
    "main.import.repeated": "Повторов пропущено: {count}",
    "main.import.ignored": "Строк без ссылки: {count}",
    "main.import.nothing_new_title": "Новых ссылок нет",
    "main.import.cut_title": "Добавлены не все ссылки",
    "main.import.cut_text": (
        "Программа берёт из файла первые {limit} ссылок. Не добавлено: {count}. Сохраните "
        "остальные ссылки в другой файл и добавьте его отдельно."
    ),
    "main.queue.added": "Добавлено в очередь. Ждут загрузки: {count}",
    "main.queue.starting": "Запуск очереди, ссылок: {count}...",
    "main.sorted": "Сортировка: {order}",
    "main.continue.title": "Незаконченные загрузки",
    "main.continue.text": "Продолжить загрузку, ссылок: {count}?",
    "main.continue.later": "Ждут загрузки, ссылок: {count}. Чтобы начать, нажмите «Продолжить».",
    "main.cancel_waiting.title": "Отменить все ожидающие?",
    "main.cancel_waiting.text": (
        "Ожидающие загрузки не начнутся, ссылок: {count}. Они останутся в списке "
        "с пометкой «Отменено». Текущая загрузка продолжится."
    ),
    "main.cancel_waiting.yes": "Отменить ожидающие",
    "main.cancel_waiting.keep": "Оставить в очереди",
    "main.cancel_waiting.done": "Отменено ожидающих загрузок: {count}",
    "main.paused_snapshot": "Загрузка приостановлена",
    "main.resuming_snapshot": "Возобновление загрузки...",
    "main.paused": "Загрузка на паузе",
    "main.resumed": "Загрузка возобновлена",
    "main.cancelling": "Остановка и очистка временных файлов...",
    "main.restarting": "Перезапуск загрузки с начала...",
    "main.done": "Готово: {name}",
    "main.cancelled": "Загрузка отменена",
    "main.failed": "Ошибка загрузки: {reason}",
    "main.unknown": "неизвестно",
    "main.queue.report": (
        "Всего ссылок: {total}\nСкачано: {success}\nПропущено: {skipped}\nОшибок: {failed}"
    ),
    "main.queue.cancelled": "Отменено: {count}",
    "main.queue.with_errors": "Очередь завершена с замечаниями",
    "main.queue.done": "Очередь завершена",
    "main.queue.held": "Очередь остановлена",
    "main.worker_failed_title": "Загрузка не удалась",
    "main.folder_opened": "Открыта папка: {path}",
    "main.folder_missing_title": "Папка не найдена",
    "main.folder_missing_text": "Папка перемещена, удалена или её диск не подключён:\n{path}",
    "main.file_missing_title": "Файл не найден",
    "main.file_missing_text": "Файл перемещён или удалён с диска:\n{path}",
    "main.no_file": "Открыть нечего: файл этой записи не скачан",
    "main.risky_title": "Открыть этот файл?",
    "main.risky_text": (
        "Файл «{name}» скачан из интернета ({source}). Файлы такого типа могут запускать "
        "программы и менять настройки Windows.\n\nОткрывайте его, только если доверяете источнику."
    ),
    "main.unknown_source": "неизвестный источник",
    "main.file_opened": "Открыт файл: {name}",
    "main.sha_copied": "Контрольная сумма SHA-256 скопирована в буфер обмена.",
    "main.url_copied": "Ссылка скопирована в буфер обмена.",
    "main.delete_title": "Удалить из списка",
    "main.delete_text": (
        "Удалить запись «{name}» из истории?\nСкачанный файл на диске останется."
    ),
    "main.deleted": "Запись удалена из истории (файл на диске сохранён).",
    "main.delete_text_saved": (
        "Удалить запись «{name}» из истории?\nВместе с ней будет удалено скачанное: {size}. "
        "Продолжить эту загрузку будет нельзя."
    ),
    "main.deleted_saved": "Запись и скачанные данные удалены.",
    "main.clear_title": "Очистить историю",
    "main.clear_text": (
        "Удалить завершённые и ошибочные записи из списка?\nСкачанные файлы в папках "
        "Проводника останутся на месте."
    ),
    "main.clear_text_saved": (
        "Удалить завершённые и ошибочные записи из списка?\nСкачанные файлы в папках останутся "
        "на месте. Незаконченные загрузки удалятся вместе со скачанными частями: {size}."
    ),
    "main.cleared": "Очищено записей истории: {count}",
    "main.close_busy_yes": "Остановить и выйти",
    "main.close_busy_text": (
        "Файл ещё скачивается. Если выйти, скачанная часть и очередь сохранятся. При следующем "
        "запуске программа спросит, продолжить ли загрузку."
    ),
    "main.closing": "Завершение активной загрузки...",
    "main.start_failed": (
        "Программа не может открыть историю и настройки, поэтому не запустилась.\n\n{reason}"
    ),
    "main.data_folder_failed": "Нет доступа к папке данных программы: {path}",
    "main.history_failed_title": "История не изменена",
    "main.crash_title": "Непредвиденная ошибка",
    "main.crash_text": (
        "{error}\n\nПодробности записаны в журнал программы. Если ошибка повторяется, "
        "перезапустите UniLoad Pro."
    ),
    "main.already_running": (
        "UniLoad Pro уже запущен. Переключитесь на открытое окно программы."
    ),
    "main.status.tools": "FFmpeg: {ffmpeg} · Deno: {deno} ({arch})",
    "main.status.tool_ready": "есть",
    "main.status.tool_missing": "нет",
    "main.status.tool_on_demand": "скачается при первой загрузке медиа",
    "main.cancel_confirm_title": "Отменить загрузку?",
    "main.cancel_confirm_text": (
        "Уже скачано {size}. После отмены скачанная часть будет удалена, и продолжить "
        "загрузку будет нельзя."
    ),
    "main.cancel_confirm_yes": "Отменить и удалить",
    "main.restart_confirm_title": "Начать загрузку заново?",
    "main.restart_confirm_text": (
        "Уже скачано {size}. Скачанная часть будет удалена, и загрузка начнётся с нуля."
    ),
    "main.restart_confirm_yes": "Начать заново",
    "main.confirm_keep": "Продолжить загрузку",
    # Units
    "unit.speed.mb": "{value} МБ/с",
    "unit.speed.kb": "{value} КБ/с",
    "unit.speed.b": "{value} Б/с",
    "unit.unknown": "Неизвестно",
    "unit.b": "{value} Б",
    "unit.kb": "{value} КБ",
    "unit.mb": "{value} МБ",
    "unit.gb": "{value} ГБ",
    # Task statuses
    "status.pending": "Ожидание",
    "status.inspecting": "Проверка",
    "status.downloading": "Загрузка",
    "status.paused": "Пауза",
    "status.assembling": "Сборка",
    "status.completed": "Готово",
    "status.skipped": "Пропущено",
    "status.cancelled": "Отменено",
    "status.failed": "Ошибка",
    # Navigation tree
    "tree.all": "Все загрузки",
    "tree.active": "Активные",
    "tree.completed": "Завершённые",
    "tree.errors": "С ошибками",
    "tree.video": "Видео",
    "tree.audio": "Музыка",
    "tree.files": "Файлы и архивы",
    "tree.accessible": "Навигация по категориям и папкам загрузки",
    "tree.description": (
        "Выберите категорию загрузок или папку сохранения. Двойной щелчок по папке "
        "открывает её в Проводнике."
    ),
    "tree.overview": "Обзор",
    "tree.folders": "Папки загрузки",
    "tree.folder_tooltip": "Папка сохранения: {path}",
    "tree.open_folder": "Открыть папку в Проводнике",
    # Background workers
    "worker.inspect_failed": "Ошибка проверки ссылки: {error}",
    "worker.download_failed": "Сбой загрузки: {error}",
    # Downloads table
    "table.col.name": "Имя файла",
    "table.col.status": "Статус",
    "table.col.progress": "Прогресс",
    "table.col.size": "Размер",
    "table.col.speed": "Скорость / Осталось",
    "table.col.source": "Источник",
    "table.sort.added": "по порядку добавления, сначала новые",
    "table.sort.ascending": "по возрастанию",
    "table.sort.descending": "по убыванию",
    "table.accessible": "Список загрузок",
    "table.description": (
        "Таблица активных и завершённых файлов. Enter — открыть файл, Пробел — пауза, "
        "Shift+F10 — контекстное меню."
    ),
    "table.threads_short": " ({threads} пот.)",
    "table.offline": "Жду интернет",
    "table.paused": "Пауза",
    "table.assembling": "Сборка / SHA-256",
    "table.empty.all": (
        "Здесь появятся ваши загрузки. Вставьте ссылку в поле вверху и нажмите "
        "Enter."
    ),
    "table.empty.filter": "В этом разделе загрузок нет.",
    "table.menu.open": "Открыть файл",
    "table.menu.reveal": "Показать в Проводнике",
    "table.menu.retry": "Скачать заново",
    "table.menu.move_again": "Повторить перенос",
    "table.menu.save_elsewhere": "Сохранить в другую папку…",
    "table.menu.new_link": "Указать новую ссылку…",
    "table.menu.copy_sha": "Скопировать SHA-256",
    "table.menu.copy_url": "Скопировать ссылку",
    "table.menu.delete": "Удалить из списка",
    # Details panel
    "details.progress.accessible": "Прогресс текущей или выбранной загрузки",
    "details.ready_paste": "Система готова — вставьте ссылку выше для загрузки",
    "details.more": "Подробнее",
    "details.less": "Скрыть детали",
    "details.toggle.accessible": "Показать или скрыть подробные сведения о загрузке",
    "details.engine": "Движок и статус:",
    "details.size_source": "Размер и источник:",
    "details.path": "Путь на диске:",
    "details.open_folder": "Открыть папку",
    "details.copy_sha": "Копировать SHA-256",
    "details.url_event": "Ссылка / Событие:",
    "details.ready_select": "Система готова — выберите задачу или вставьте ссылку",
    "details.engine.turbo": "Турбо (curl_cffi)",
    "details.engine.media": "Медиа (yt-dlp)",
    "details.path_pending": "В процессе / не задан",
    "details.sha_later": "Будет вычислен после завершения",
    "details.threads": " | {threads} пот.",
    "details.verifying": "Проверка целостности...",
    "details.preparing": "Подготовка файла...",
    "details.sha_computing": "Вычисляется после завершения",
    # New link for an unfinished download
    "new_link.title": "Новая ссылка",
    "new_link.file": "Файл: {name}",
    "new_link.text": (
        "Скачано {downloaded} из {total}. Вставьте новую ссылку на этот же файл. Программа "
        "проверит её и продолжит с места остановки."
    ),
    "new_link.label": "&Новая ссылка:",
    "new_link.continue": "Продолжить загрузку",
    # New download window
    "add.quality.best": "Максимальное",
    "add.window_title": "Новая загрузка — UniLoad Pro",
    "add.title": "Новая загрузка",
    "add.subtitle": (
        "Вставьте ссылку на файл или видео. Программа проверит сервер, определит папку "
        "сохранения и покажет доступные варианты качества."
    ),
    "add.url_label": "Ссылка для загрузки:",
    "add.url_accessible": "Ссылка для загрузки",
    "add.inspect": "Проверить",
    "add.inspect_accessible": "Проверить ссылку на сервере",
    "add.badge_ready": "Готово к проверке",
    "add.press_inspect": "Нажмите «Проверить» или Enter, чтобы проверить сервер.",
    "add.name": "Имя: {name}",
    "add.size": "Размер: {size}",
    "add.folder": "Папка: {folder}",
    "add.mode_pending": "Режим: определится после проверки",
    "add.type": "Тип загрузки:",
    "add.video": "Видео",
    "add.audio": "Аудио",
    "add.quality": "Качество с сервера:",
    "add.quality_accessible": "Выбор качества видео или аудио",
    "add.start": "Начать загрузку",
    "add.enter_url": "Введите ссылку для проверки.",
    "add.badge_inspecting": "Проверка",
    "add.contacting": "Связь с сервером и анализ форматов...",
    "add.playlist": "{name} (плейлист: {count})",
    "add.badge_media": "Медиа-движок",
    "add.media_recognized": "Медиаресурс распознан. Выберите формат и качество.",
    "add.size_depends": "зависит от качества",
    "add.media_engine_note": (
        "Движок: yt-dlp + FFmpeg (проверка TLS включена, файлы раскладываются по папкам "
        "«Видео» и «Музыка»)."
    ),
    "add.badge_single": "1 поток",
    "add.mode_single": (
        "Безопасный однопоточный режим (небольшой файл, ограничение сайта или сервер без "
        "поддержки Range)."
    ),
    "add.badge_turbo": "Турбо, потоков: {threads}",
    "add.mode_turbo": "Турбо-режим, потоков: {threads}, с адаптивной защитой от блокировок.",
    "add.server_hash": " | Хеш сервера: {algo}",
    "add.auto_sha": " | Автоподсчёт SHA-256",
    "add.file_ready": "Файл проверен и готов к безопасной загрузке.",
    "add.badge_failed": "Ошибка проверки",
    "add.best_auto": "Максимальное (автовыбор)",
    # Components window
    "components.title": "Компоненты",
    "components.intro": (
        "Компоненты, с помощью которых программа скачивает и обрабатывает видео и музыку. "
        "Каждая загрузка проверяется: yt-dlp — по цифровой подписи его разработчиков, "
        "FFmpeg и Deno — по контрольной сумме, встроенной в программу. Изменения вступают "
        "в силу сразу, обновление yt-dlp — после перезапуска."
    ),
    "components.ytdlp.name": "yt-dlp — скачивание с видеосайтов",
    "components.ffmpeg.name": "FFmpeg — склейка и перекодирование",
    "components.deno.name": "Deno — проверки YouTube",
    "components.version_bundled": "Версия {version} (встроена в программу)",
    "components.version_updated": "Версия {version} (обновление)",
    "components.pending_restart": (
        "Версия {version} установлена и заработает после перезапуска."
    ),
    "components.pending_bundled": "После перезапуска будет использоваться встроенная версия.",
    "components.managed": "Установлен программой, версия {version}",
    "components.found": "Найден: {path}",
    "components.missing.ffmpeg": (
        "Не установлен — скачается автоматически при первой загрузке видео."
    ),
    "components.missing.deno": "Не найден — часть видео с YouTube может не скачиваться.",
    "components.check_update": "Проверить обновления",
    "components.reset": "Вернуть встроенную версию",
    "components.reinstall": "Переустановить",
    "components.install": "Установить",
    "components.progress_accessible": "Ход выполнения",
    "task.cancelling": "Отмена…",
    "task.cancelled": "Отменено. Ничего не установлено, прежняя версия осталась на месте.",
    "components.working": "Подождите…",
    "components.busy_text": (
        "Компоненты можно обновить, когда закончится текущая загрузка или после её отмены."
    ),
    "components.up_to_date": "Установлена последняя версия yt-dlp ({version}).",
    "components.updated": "yt-dlp {version} проверен и установлен.",
    "components.updated_restart_text": (
        "yt-dlp {version} проверен и установлен. Он заработает после перезапуска. "
        "Перезапустить UniLoad Pro сейчас?"
    ),
    "components.reset_restart_text": (
        "Встроенная версия yt-dlp будет использоваться после перезапуска. Перезапустить "
        "UniLoad Pro сейчас?"
    ),
    "components.reinstalled": (
        "{name} переустановлен: версия {version}, контрольная сумма проверена."
    ),
    "components.error_title": "Не удалось выполнить",
    "components.failed_update_title": "Обновление yt-dlp отключено",
    "components.failed_update_text": (
        "Обновление yt-dlp {version} не запустилось, поэтому программа вернулась к "
        "встроенной версии. Обновить ещё раз можно в окне «Сервис → Компоненты»."
    ),
    # Help window
    "help.title": "Справка — UniLoad Pro",
    "help.search.label": "&Поиск по справке:",
    "help.search.placeholder": "Например: потоки, плейлист, папка",
    "help.search.accessible": "Поиск по справке",
    "help.topics.accessible": "Разделы справки",
    "help.content.accessible": "Текст раздела справки",
    "help.no_results": "Ничего не найдено. Попробуйте другое слово.",
    "help.missing": "Файлы справки не найдены. Переустановите UniLoad Pro.",
    # Program update window
    "app_update.title": "Обновление UniLoad Pro",
    "app_update.current": "Установлена версия {version}",
    "app_update.intro": (
        "Программа проверяет, что обновление подписано Саурансофт, а установщик совпадает "
        "с подписанным описанием. Только после этого он запускается."
    ),
    "app_update.check": "Проверить обновления",
    "app_update.install": "Скачать и установить",
    "app_update.notes_accessible": "Что нового в доступной версии",
    "app_update.up_to_date": "У вас последняя версия ({version}).",
    "app_update.available": "Доступна версия {version} ({size} МБ).",
    "app_update.confirm": (
        "Установщик UniLoad Pro {version} проверен. Чтобы установить его, программа "
        "закроется и после установки откроется снова. Установить сейчас?"
    ),
    "app_update.ready_later": (
        "Установщик скачан и проверен. Установить его можно позже из этого окна."
    ),
    "app_update.busy_text": (
        "Обновить программу можно, когда закончится текущая загрузка или после её отмены."
    ),
    # Browser
    "browser.name": "Браузер",
    "browser.back": "Назад",
    "browser.forward": "Вперёд",
    "browser.reload": "Обновить",
    "browser.stop": "Остановить",
    "browser.home": "Домой",
    "browser.address": "Адрес или поиск",
    "browser.address.description": "Введите адрес сайта или слова для поиска и нажмите Enter",
    "browser.tabs": "Вкладки",
    "browser.new_tab": "Новая вкладка",
    "browser.page": "Страница",
    "browser.loading": "Страница загружается",
    "browser.load_failed": "Страница не открылась: {host}",
    "browser.certificate": "Сайт {host} заблокирован: его сертификат неверный",
    "browser.popup_refused": "Сайт хотел сам открыть новое окно, браузер его не открыл",
    "browser.zoom": "Масштаб {percent} %",
    "browser.find": "Найти на странице",
    "browser.find.next": "Следующее",
    "browser.find.previous": "Предыдущее",
    "browser.find.close": "Закрыть поиск",
    "browser.find.result": "Совпадение {number} из {count}",
    "browser.find.nothing": "Ничего не найдено",
    "browser.permission": "Сайт {host} просит доступ: {device}. Разрешить?",
    "browser.device.microphone": "микрофон",
    "browser.device.camera": "камера",
    "browser.device.location": "местоположение",
    "browser.device.clipboard": "чтение буфера обмена",
    "browser.device.downloads": "скачивание нескольких файлов",
    "browser.page_crashed": "Страница перестала работать. Открыть её заново?",
    "browser.engine_crashed": (
        "Браузер перестал работать, его окно закрыто. Откройте браузер ещё раз."
    ),
    "browser.no_engine": (
        "Браузер не запустился. Проверьте, установлен ли компонент Windows «Microsoft "
        "Edge WebView2»."
    ),
    "browser.download": "Скачать",
    "browser.download.found": "Скачать, найдено: {count}",
    "browser.download.accessible": "Показать видео и аудио, которые нашлись на странице",
    "browser.download.added": "Передано в загрузки",
    "browser.menu": "Меню",
    "browser.bookmark.add": "Добавить закладку",
    "browser.bookmark.remove": "Удалить закладку",
    "browser.bookmark.added": "Закладка добавлена",
    "browser.bookmark.removed": "Закладка удалена",
    "browser.bookmark.failed": "Закладки не изменились: файл недоступен",
    "browser.bookmarks": "Закладки",
    "browser.history": "История",
    "browser.settings": "Настройки браузера",
    "browser.help": "Справка",
    "browser.places.search": "Поиск по названию и адресу",
    "browser.places.empty": "Ничего не найдено",
    "browser.places.open": "Открыть",
    "browser.places.delete": "Удалить",
    "browser.places.deleted": "Удалено",
    "browser.places.delete_all": "Удалить всё",
    "browser.places.delete_all.question": "Удалить всю историю посещений? Закладки останутся.",
    "browser.places.not_deleted": "Удалить не удалось: файл недоступен. Попробуйте ещё раз.",
    "browser.clear.title": "Очистка данных браузера",
    "browser.clear.label": "Что удалить:",
    "browser.clear.history": "&История посещений",
    "browser.clear.sites": "&Cookies и данные сайтов, в том числе вход",
    "browser.clear.passwords": "&Сохранённые пароли и данные форм",
    "browser.clear.cache": "&Временные файлы страниц",
    "browser.clear.hint": (
        "Без cookies придётся заново войти на сайты, а загрузки в очереди потеряют вход. "
        "Закладки и скачанные файлы не удаляются."
    ),
    "browser.clear.button": "Удалить",
    "browser.clear.working": "Данные удаляются",
    "browser.clear.done": "Данные браузера удалены.",
    "browser.clear.failed": (
        "Удалить все данные не удалось. Закройте браузер и попробуйте ещё раз."
    ),
    "browser.account_warning": (
        "Вы входите в аккаунт Google. После входа видео с YouTube будут скачиваться от "
        "имени этого аккаунта, и YouTube может его ограничить или заблокировать. "
        "Открытые видео скачиваются и без входа. Передачу входа загрузкам можно "
        "отключить в настройках браузера."
    ),
    "browser.setup.title": "Компонент для браузера",
    "browser.setup.text": (
        "Браузеру нужен компонент Windows «Microsoft Edge WebView2», на этом компьютере "
        "его нет. Программа скачает установщик с сайта Microsoft (около 2 МБ) и проверит "
        "его подпись. Сам компонент установщик скачает отдельно."
    ),
    "browser.setup.install": "Скачать и установить",
    "browser.setup.downloading": "Скачивается установщик Microsoft",
    "browser.setup.verifying": "Проверяется подпись Microsoft",
    "browser.setup.installing": "Компонент устанавливается, это может занять несколько минут",
    "browser.setup.bad_signature": (
        "У файла нет верной подписи Microsoft. Он удалён, ничего не установлено."
    ),
    "browser.setup.download_failed": "Установщик не скачался: {error}",
    "browser.setup.failed": "Компонент не установился: {error}",
    "browser.found.title": "Найдено на странице",
    "browser.found.label": "Что скачать",
    "browser.media.nameless": "Видео без названия",
    "browser.media.kind.page": "видео со страницы",
    "browser.media.kind.page_audio": "аудио со страницы",
    "browser.media.kind.hls": "видеопоток {container}",
    "browser.media.kind.dash": "видеопоток {container}",
    "browser.media.kind.video": "видео {container}",
    "browser.media.kind.audio": "аудио {container}",
    "browser.media.size_about": "примерно {size}",
    "browser.media.size_unknown": "размер неизвестен",
}

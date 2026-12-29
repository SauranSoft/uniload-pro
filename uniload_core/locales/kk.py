"""Kazakh interface text (Cyrillic script; same keys and placeholders as ru.py)."""

from __future__ import annotations

from typing import Final

MESSAGES: Final[dict[str, str]] = {
    # Storage
    "storage.error.folder_unavailable": (
        "Сақтау қалтасы қолжетімсіз: {path}. Диск қосулы екенін тексеріңіз немесе "
        "«Баптаулар» терезесінде басқа қалтаны таңдаңыз."
    ),
    # Errors of links, network and sites; playlist report; history recovery
    "storage.error.name_taken": (
        "Қалтада {name} атты файл тым көп. Артығын алып тастап, қайта жүктеңіз."
    ),
    "storage.error.part_missing": (
        "{name} уақытша файлы жүктеу аяқталмай тұрып жоғалды. Файлды қайта жүктеңіз."
    ),
    "storage.error.move_failed": (
        "Файл жүктелді, ол сақтаулы, бірақ {folder} қалтасына көшпеді: {error}. «Көшіруді "
        "қайталау» немесе «Басқа қалтаға сақтау» пәрменін таңдаңыз."
    ),
    "storage.error.read_only": (
        "Бұл қалтаға файл жазуға болмайды: {path}. «Баптаулар» терезесінде басқа қалтаны "
        "таңдаңыз."
    ),
    "security.url.empty": "Сілтеме бос.",
    "security.url.too_long": "Сілтеме {limit} таңбадан ұзын.",
    "security.url.control_chars": "Сілтемеде рұқсат етілмеген басқару таңбалары бар.",
    "security.url.bad_scheme": (
        "Бағдарлама тек http:// немесе https:// деп басталатын сілтемелерді қабылдайды."
    ),
    "security.url.no_host": "Сілтемеде сайт мекенжайы жоқ.",
    "security.url.bad_host": "Сайт мекенжайы қате: {host}.",
    "security.url.bad_port": "Сілтемедегі порт нөмірі қате.",
    "security.dns_failed": (
        "{host} сайты табылмады. Мекенжайды және интернет байланысын тексеріңіз."
    ),
    "security.internal_address": (
        "{host} мекенжайы ішкі желіге жатады. Ондай мекенжайдан жүктеуге тыйым салынған."
    ),
    "security.internal_resolved": (
        "{host} сайты ішкі желідегі {ip} мекенжайына апарады. Ондай мекенжайдан жүктеуге тыйым "
        "салынған."
    ),
    "security.downgrade": (
        "Сайт қорғалған HTTPS байланысынан қорғалмаған HTTP байланысына бағыттады. Жүктеу "
        "тоқтады."
    ),
    "security.path_outside": "{path} жолы рұқсат етілген қалтадан тыс жатыр.",
    "net.dns": "Сайт табылмады. Мекенжайды және интернет байланысын тексеріңіз.",
    "net.connect": (
        "Серверге қосылу мүмкін болмады. Интернетті тексеріңіз немесе кейінірек қайталаңыз."
    ),
    "net.timeout": "Сервер уақытында жауап бермеді.",
    "net.tls": (
        "Сайтпен қорғалған байланысты тексеру мүмкін болмады. Windows күні мен уақытын "
        "тексеріңіз."
    ),
    "net.proxy": "Прокси-сервер қосылуға рұқсат бермеді.",
    "net.dropped": "Сервермен байланыс үзілді.",
    "net.bad_reply": (
        "Сервер қате жауап жіберді, файлды жүктеу мүмкін емес. Кейінірек қайталаңыз немесе басқа "
        "сілтеме алыңыз."
    ),
    "net.other": "Желі қатесі (curl коды {code}).",
    "media.error.private": "жабық бейне, оны тек иесі мен шақырылған адамдар көре алады",
    "media.error.members": "бейне арнаның ақылы жазылушыларына ғана арналған",
    "media.error.bot": "сайт робот емес екеніңізді растауды сұрайды. Кейінірек қайталаңыз",
    "media.error.age": "бейнеде жас шектеуі бар, аккаунтқа кіру керек",
    "media.error.geo": "бейне сіздің елде қолжетімсіз",
    "media.error.removed": "бейне жойылған",
    "media.error.not_started": "трансляция немесе премьера әлі басталған жоқ",
    "media.error.drm": "бейне көшіруден қорғалған (DRM)",
    "media.error.login": "сайт бұл бейнені аккаунтқа кіргеннен кейін ғана көрсетеді",
    "media.error.live": (
        "бұл тікелей эфир, бағдарлама тек дайын жазбаларды жүктейді. Эфир аяқталып, сайт "
        "жазбаны сақтаған соң қайталаңыз"
    ),
    "media.error.transport": "сайт бұл бейнені бағдарлама қолдамайтын тәсілмен береді",
    "media.error.unsupported": "бұл бетте жүктеуге болатын бейне табылмады",
    "media.error.no_format": "сайт бейнені таңдалған сапада бермеді",
    "media.error.unavailable": "бейне қолжетімсіз",
    "core.media.playlist_failed": "Ойнату тізімінен жүктелмеген бейне: {count}",
    "core.media.playlist_failed_more": "және тағы {count}",
    "core.media.playlist_interrupted": (
        "Байланыс жоқ, ойнату тізімі тоқтады: {reason} «Қайта жүктеу» пәрмені оны жалғастырады, "
        "дайын файлдар қайта жүктелмейді."
    ),
    "main.playlist.partial": "Дайын, бірақ ойнату тізімінің бір бөлігі жүктелмеді",
    "main.queue.unverified": "Толықтығын тексеру мүмкін емес файл: {count}",
    "main.queue.partial": "Толық жүктелмеген ойнату тізімі: {count}",
    "main.recovery.title": "Жүктеу тарихы қалпына келді",
    "main.recovery.from_backup": (
        "Тарих файлы бүлінген. Бағдарлама тарих пен баптауларды сақтық көшірмеден қайтарды, "
        "соңғы жазбалар жоғалуы мүмкін. Жүктелген файлдар орнында.\n\nБүлінген файл мына жерде "
        "сақтаулы: {path}"
    ),
    "main.recovery.lost": (
        "Тарих файлы жоғалған немесе бос болып шықты. Бағдарлама тарих пен баптауларды сақтық "
        "көшірмеден қайтарды, соңғы жазбалар жоғалуы мүмкін. Жүктелген файлдар орнында."
    ),
    "main.recovery.empty": (
        "Тарих файлы бүлінген, сақтық көшірмесі жоқ. Тарих пен баптаулар жаңадан басталды. "
        "Жүктелген файлдар орнында.\n\nБүлінген файл мына жерде сақтаулы: {path}"
    ),
    # Menu bar
    "menu.file": "&Файл",
    "menu.file.new": "Жаңа жүктеу…\tCtrl+N",
    "menu.file.import": "Сілтемелер тізімін импорттау…\tCtrl+O",
    "menu.file.exit": "Шығу",
    "menu.tools": "&Құралдар",
    "menu.tools.settings": "Баптаулар…\tCtrl+,",
    "menu.help": "&Анықтама",
    "menu.help.about": "Бағдарлама туралы",
    "menu.tools.components": "Құрамдастар…",
    "menu.help.contents": "Анықтама\tF1",
    "menu.help.check_updates": "Бағдарлама жаңартуларын тексеру…",
    "menu.file.focus_url": "Сілтеме жолына өту\tCtrl+L",
    "menu.download": "&Жүктеу",
    "menu.download.pause": "Кідірту",
    "menu.download.resume": "Жалғастыру",
    "menu.download.cancel": "Жүктеуден бас тарту…",
    "menu.download.restart": "Басынан бастау…",
    "menu.download.cancel_waiting": "Кезектегі жүктеулердің бәрінен бас тарту…",
    "menu.download.reveal": "Explorer-де көрсету\tCtrl+Shift+O",
    "menu.download.copy_sha": "SHA-256 көшіру",
    "menu.download.copy_url": "Сілтемені көшіру",
    "menu.download.clear": "Тарихты тазалау…",
    "menu.view": "&Көрініс",
    "menu.view.details": "Мәліметтер тақтасы\tCtrl+I",
    "menu.view.refresh": "Тізімді жаңарту\tF5",
    "menu.view.sort": "Сұрыптау",
    "menu.view.sort.ascending": "Өсу ретімен",
    "menu.view.sort.descending": "Кему ретімен",
    # Settings window
    "settings.title": "Баптаулар",
    "settings.sections.accessible": "Баптаулар бөлімдері",
    "settings.section.downloads": "Жүктеу",
    "settings.section.folders": "Қалталар",
    "settings.ok": "Жарайды",
    "settings.cancel": "Бас тарту",
    "settings.reset_default": "Әдепкі",
    "settings.not_saved_title": "Баптаулар сақталған жоқ",
    "settings.saved_status": "Баптаулар сақталды",
    "settings.saved_for_next": (
        "Баптаулар сақталды. Қалталар мен ағын саны келесі файлдан бастап өзгереді"
    ),
    "settings.busy_title": "Жүктеу жүріп жатыр",
    "settings.threads.label": "Бір файлға арналған &ағын саны:",
    "settings.threads.accessible": "Бір файлға арналған ағын саны, {min}-ден {max}-ге дейін",
    "settings.threads.hint": (
        "Әдепкі мәні — {default}. Ағын көп болса, жылдам серверлерден жүктеу тездейді. "
        "Файл кемінде 8 МБ бөліктерге бөлінеді, сондықтан шағын файлдарға ағын аз "
        "беріледі: 20 МБ файл 2 ағынмен, 8 МБ-тан кіші файл бір ағынмен жүктеледі."
    ),
    "settings.threads.reset_accessible": "Ағын санын әдепкі мәнге қайтару",
    "settings.threads.warning": (
        "Ағын саны {threshold}-ден асса, кейбір серверлер мұны шабуыл деп қабылдап, "
        "жүктеуді уақытша бұғаттайды. Бейне сайттары үшін бағдарлама бәрібір {media_max} "
        "ағыннан артық пайдаланбайды."
    ),
    "settings.threads.single_thread_sites": (
        "Google Drive, Mega, Яндекс Диск және Облако Mail.ru әрқашан бір ағынмен "
        "жүктеледі: бұл сайттар көп ағынмен жүктелген файлдарды бүлдіреді."
    ),
    "settings.folders.intro": (
        "Жүктелген файлдар қайда сақталады. Таңдалған қалтаның ішінде файлдар сайттар "
        "бойынша ішкі қалталарға орналастырылады."
    ),
    "settings.folder.video": "&Бейне:",
    "settings.folder.music": "&Музыка:",
    "settings.folder.files": "Б&асқа файлдар:",
    "settings.folder.video.name": "бейне",
    "settings.folder.music.name": "музыка",
    "settings.folder.files.name": "басқа файлдар",
    "settings.folder.path_accessible": "Қалта: {name}",
    "settings.folder.browse": "Шолу…",
    "settings.folder.browse_accessible": "Қалтаны таңдау: {name}",
    "settings.folder.reset_accessible": "Әдепкі қалтаны қайтару: {name}",
    "settings.folder.default_hint.video": "Әдепкі: Windows жүйесінің «Бейнелер» қалтасы",
    "settings.folder.default_hint.music": "Әдепкі: Windows жүйесінің «Музыка» қалтасы",
    "settings.folder.default_hint.files": "Әдепкі: «Жүктеулер\\UniLoad»",
    "settings.folder.custom_hint": "Өз қалтаңыз таңдалды",
    "settings.folder.pick_title": "Қалта: {name}",
    "settings.folder.invalid_title": "Бұл қалтаны пайдалануға болмайды",
    "settings.folder.error.not_absolute": "Қалтаның толық жолын көрсетіңіз.",
    "settings.folder.error.unavailable": (
        "Қалта қолжетімсіз: {path}. Диск қосулы екенін тексеріңіз."
    ),
    "settings.folder.error.system": (
        "Бұл — Windows жүйелік қалтасы: {path}. Өз файлдарыңызға арналған қалтаны таңдаңыз."
    ),
    "settings.folder.error.app_data": (
        "UniLoad Pro бұл қалтада өзінің қызметтік деректерін сақтайды: {path}. Басқа "
        "қалтаны таңдаңыз."
    ),
    "settings.folder.error.not_dir": "Бұл қалта емес: {path}.",
    "settings.folder.error.read_only": (
        "Бұл қалтаға файл жазуға болмайды: {path}. Басқа қалтаны таңдаңыз немесе қатынау "
        "құқықтарын тексеріңіз."
    ),
    "settings.section.language": "Тіл",
    "settings.language.label": "Интерфейс &тілі:",
    "settings.language.accessible": "Интерфейс тілі",
    "settings.language.hint": (
        "Тіл бағдарлама қайта іске қосылғаннан кейін өзгереді. Алғаш іске қосқанда UniLoad "
        "Pro Windows тілін таңдайды."
    ),
    "settings.language.restart_title": "Бағдарламаны қайта іске қосу",
    "settings.language.restart_text": (
        "Интерфейс тілі қайта іске қосқаннан кейін өзгереді. UniLoad Pro бағдарламасын "
        "қазір қайта іске қосу керек пе?"
    ),
    "settings.section.browser": "Браузер",
    "settings.browser.home": "&Басты бет:",
    "settings.browser.home.hint": "Өріс бос болса, таңдалған іздеу жүйесінің басты беті ашылады.",
    "settings.browser.home.wrong": "Басты беттің мекенжайында қате бар. Мысалы: example.com",
    "settings.browser.search": "&Іздеу жүйесі:",
    "settings.browser.search.accessible": "Іздеу жүйесі",
    "settings.browser.search.duckduckgo": "DuckDuckGo",
    "settings.browser.search.google": "Google",
    "settings.browser.search.bing": "Bing",
    "settings.browser.search.yandex": "Яндекс",
    "settings.browser.login": "Сайтқа кіру деректерін &жүктеулерге беру",
    "settings.browser.login.hint": (
        "Браузерден басталған жүктеу өз сайтының cookies файлдарын алады, сондықтан "
        "кіргеннен кейін ғана ашылатын файлдар да жүктеледі. Бұл өшірулі болса, ондай "
        "файлдарды браузердің өзі алады, ал бейнелер жүктелмеуі мүмкін."
    ),
    "settings.browser.passwords": "Құпия &сөздерді сақтауды ұсыну",
    "settings.browser.clear": "Браузер деректерін &тазалау…",
    "settings.section.updates": "Жаңартулар",
    "settings.updates.check_at_start": "Іске қосылғанда жаңартуларды &тексеру",
    "settings.updates.hint": (
        "Бағдарлама тәулігіне бір реттен жиі емес UniLoad Pro бағдарламасының GitHub "
        "сайтындағы шығарылымдар бетіне жүгінеді. Келісіміңізсіз ештеңе жүктелмейді және "
        "орнатылмайды."
    ),
    "settings.section.appearance": "Безендіру",
    "settings.theme.label": "&Тақырып:",
    "settings.theme.accessible": "Безендіру тақырыбы",
    "settings.theme.system": "Windows сияқты",
    "settings.theme.dark": "Қараңғы",
    "settings.theme.light": "Ашық",
    "settings.theme.hint": (
        "Тақырып қайта іске қоспай-ақ бірден өзгереді. «Windows сияқты» Windows "
        "қолданбаларының режиміне (Параметрлер → Жекелендіру → Түстер) сәйкес келеді және "
        "онымен бірге ауысады."
    ),
    # About window
    "about.title": "Бағдарлама туралы",
    "about.version": "Нұсқа {version}",
    "about.developer": "Әзірлеуші: {developer}",
    "about.developer_name": "Саурансофт",
    "about.copyright": "© {year} {developer}. Барлық құқықтар қорғалған.",
    "about.whats_new_heading": "{version} нұсқасындағы жаңалықтар",
    "about.whats_new_accessible": "Осы нұсқадағы өзгерістер тізімі",
    "about.whats_new_body": (
        "16.0.0\n"
        "• Кірістірілген браузер: «Тексеру және жүктеу» батырмасының жанында «Браузер» "
        "батырмасы бар. Онда қойындылар, іздеу, бетбелгілер және тарих бар.\n"
        "• Браузердің төменгі жағындағы «Жүктеу» батырмасы беттен табылған бейне мен "
        "аудионы көрсетеді.\n"
        "• Сайттағы файлдар бірден бағдарлама кезегіне түседі, соның ішінде кіргеннен "
        "кейін ғана ашылатындары да.\n"
        "• Сілтеме өрісі өзі шешеді: бейне мен файл жүктеледі, кәдімгі бет браузерде "
        "ашылады.\n"
        "• Баптауларда «Браузер» бөлімі пайда болды: басты бет, іздеу жүйесі, құпия "
        "сөздер, деректерді тазалау."
    ),
    "about.third_party_heading": "Үшінші тарап құрамдастары",
    "about.third_party_body": (
        "Интерфейс LGPL-3.0 лицензиясы бойынша Qt және PySide6 (Qt for Python) негізінде "
        "жасалған. Бағдарлама қалтасындағы Qt кітапханаларын өз нұсқаңызбен ауыстыруға "
        "құқығыңыз бар. Медиа yt-dlp, FFmpeg және Deno арқылы, файлдар curl_cffi арқылы "
        "жүктеледі. Лицензия мәтіндері бағдарламаның жанындағы licenses қалтасында."
    ),
    "about.open_licenses": "Лицензиялар қалтасын ашу",
    "about.licenses_missing_title": "Қалта табылмады",
    "about.licenses_missing": (
        "Лицензиялар қалтасы табылмады: {path}. Бағдарламаны бастапқы мұрағаттан қайта "
        "орнатыңыз."
    ),
    "about.close": "Жабу",
    # Download core and engines
    "core.component.bad_redirect": "Location тақырыбы жоқ қате бағыттау.",
    "core.component.http_status": "Сервер HTTP {status} кодын қайтарды.",
    "core.component.archive_too_large": "Мұрағат өлшемі жүктеудің қауіпсіз шегінен асады.",
    "core.component.too_many_redirects": (
        "Құрамдасты жүктеу кезінде бағыттау шегінен асып кетті."
    ),
    "core.component.member_too_large": "{name} файлының өлшемі қауіпсіз шектен асады.",
    "core.component.unpack_overflow": "Мұрағатты ашу кезінде өлшем шегінен асып кетті.",
    "core.component.extracted_broken": "Шығарылған {name} файлы бүлінген немесе бос.",
    "core.component.checksum_mismatch": (
        "{name} мұрағатының SHA-256 бақылау сомасы бағдарламада бекітілген мәнмен сәйкес "
        "келмеді: мұрағат қабылданбады."
    ),
    "core.component.install_failed": "{name} орнату мүмкін болмады: {error}",
    "core.component.binaries_missing": (
        "FFmpeg мұрағатынан ffmpeg.exe және ffprobe.exe табылмады."
    ),
    "core.db.disk_full": (
        "Бағдарлама деректері сақталатын дискіде орын таусылды. Орын босатып, қайталап көріңіз."
    ),
    "core.db.locked": (
        "Тарих пен баптаулар файлын басқа бағдарлама пайдаланып жатыр. Оны жауып, қайталап "
        "көріңіз."
    ),
    "core.db.unavailable": "Тарих пен баптаулар файлы ашылмайды: {reason}.",
    "core.db.move_interrupted": (
        "Файл жүктелді, бірақ қалтаға көшкенше бағдарлама жабылып қалды. «Көшіруді қайталау» "
        "немесе «Басқа қалтаға сақтау» пәрменін таңдаңыз."
    ),
    "core.db.interrupted": (
        "Жүктеу үзілді: бағдарлама жабылды немесе апатты түрде тоқтады. Тоқтаған жерден "
        "жалғастыру үшін «Қайта жүктеу» пәрменін таңдаңыз."
    ),
    "core.inspect.audio_format": "Аудио {bitrate} ({ext})",
    "core.inspect.http_rejected": "Сервер тексеру сұрауын қабылдамады (HTTP {status}).",
    "core.too_many_redirects": "Бағыттаулардың ең көп саны асып кетті.",
    "core.inspect.page_without_video": (
        "Сілтеме веб-бетті ашады, ал онда бейне табылмады. Файлдың тікелей сілтемесі керек."
    ),
    "core.inspect.page_video_failed": (
        "Сілтеме веб-бетті ашады, одан бейнені алу мүмкін болмады: {reason}"
    ),
    "core.inspect.media_network_error": "Медиа сілтемесін талдау кезінде желі қатесі: {error}",
    "core.import.not_found": "Файл табылмады: {path}",
    "core.import.too_large": "Тізім файлы тым үлкен (ең көбі {max_mb} МБ).",
    "core.cancelled_by_user": "Жүктеуден пайдаланушы бас тартты.",
    "core.progress.offline": "Интернетті күтіп тұрмын. Ол қосылғанда, жүктеу өзі жалғасады.",
    "core.progress.inspecting": "[{index}/{count}] Сілтеме тексерілуде...",
    "core.operation_cancelled": "Әрекеттен пайдаланушы бас тартты.",
    "core.internal_error": "Ішкі қате: {error_type}: {error}",
    "core.progress.error": "Қате: {reason}",
    "core.part_kept": (
        "Жүктелген бөлік 7 күн сақталады. Жалғастыру үшін «Қайта жүктеу» пәрменін, ал сілтеме "
        "енді ашылмаса, «Жаңа сілтеме көрсету» пәрменін таңдаңыз."
    ),
    "core.disk.full": "Дискіде орын таусылды.",
    "core.disk.insufficient": (
        "Дискіде орын жеткіліксіз: {free_mb} МБ бос, {required_mb} МБ қажет."
    ),
    "core.guard.internal_blocked": (
        "{ip} ішкі мекенжайына ({host} түйіні) қосылу бұғатталды. Ондай "
        "мекенжайдан жүктеуге тыйым салынған."
    ),
    "core.guard.resolve_failed": "{host} түйінінің мекенжайын анықтау мүмкін болмады.",
    "core.guard.connect_failed": "{host}:{port} мекенжайына қосылу мүмкін болмады.",
    "core.guard.request_blocked": "Сұрауды қауіпсіздік саясаты бұғаттады: {error}",
    "core.guard.redirect_blocked": "Бағыттау бұғатталды: {error}",
    "core.guard.unavailable": (
        "yt-dlp желілік қорғанысы қолжетімсіз (yt-dlp нұсқасы үйлесімсіз). Қауіпсіздік "
        "мақсатында медианы жүктеу тоқтатылды."
    ),
    "core.eta.hours": "{hours} сағ {minutes:02d} мин",
    "core.eta.minutes": "{minutes} мин {seconds:02d} с",
    "core.eta.seconds": "{seconds} с",
    "core.media.installing_components": "Тексерілген FFmpeg/FFprobe құрамдастары орнатылуда...",
    "core.media.internal_blocked": "Ішкі желіге сұрау бұғатталды: {error}",
    "core.media.already_exists": "Файл бұрыннан бар (өткізілді)...",
    "core.media.untitled": "Медиа",
    "core.media.postprocessing": "Өңдеу және біріктіру (FFmpeg)...",
    "core.media.preparing": "[{index}/{count}] Медиа ағыны дайындалуда...",
    "core.media.nothing_downloaded": (
        "Ештеңе жүктелмеді: дереккөз қолжетімді бірде-бір файл қайтармады (ойнату тізімі "
        "бос, барлық элементтер сүзгіден өтпеді немесе қолжетімсіз)."
    ),
    "core.downloaded": "Жүктелді: {name}",
    "core.media.processing_done": "Өңдеу аяқталды",
    "core.turbo.assembly_cancelled": "Біріктіруден пайдаланушы бас тартты.",
    "core.turbo.size_mismatch": (
        "Файлдың тұтастығы бұзылды: {expected} байттың орнына {actual} байт алынды."
    ),
    "core.turbo.short_file": (
        "Сервер {expected} байт беретінін айтты, бірақ екі рет те {actual} байт қана жіберді. "
        "Сервердегі файл толық емес."
    ),
    "core.turbo.size_unknown": (
        "Сервер файлдың өлшемін айтпады, сондықтан бағдарлама оның толық жүктелгенін тексере "
        "алмайды."
    ),
    "core.turbo.checksum_mismatch": "Сервердің бақылау сомасы ({algo}) сәйкес келмеді.",
    "core.turbo.already_exists": "Файл бұрыннан бар (өткізілді): {name}",
    "core.turbo.mode_multi": "Турбо, ағын саны: {threads}",
    "core.turbo.mode_single": "Қауіпсіз бір ағынды режим",
    "core.turbo.verifying": "Тұтастығы тексерілуде: {name}",
    "core.turbo.assembling": "Бөліктер біріктірілуде: {name}",
    "core.turbo.bad_redirect": "Location тақырыбы жоқ қате бағыттау.",
    "core.turbo.http_error": "Сервер HTTP {status} қатесін қайтарды.",
    "core.turbo.page_instead": (
        "Сервер файлдың орнына веб-бет жіберді. Желі тіркеліп кіруді сұрап тұрған болуы мүмкін: "
        "сайтты браузерде ашыңыз, содан кейін жүктеуді қайталаңыз."
    ),
    "core.turbo.file_changed": "Сервердегі файл өзгерді, жүктеу басынан басталды.",
    "core.turbo.moving": "Қалтаға көшіп жатыр: {name}",
    "core.turbo.browser_failed": (
        "Файл толық жүктелмеді: браузер жүктеуді үзді. Бетті браузерде ашып, файлды қайта "
        "жүктеңіз."
    ),
    "core.turbo.file_busy": "{name} файлын басқа бағдарлама ашып тұр, көшіру қайталанады.",
    "core.turbo.other_file": (
        "Жаңа сілтеме басқа файлға апарады. Бұрынғы сілтеме өзгерген жоқ."
    ),
    "core.turbo.link_cannot_resume": (
        "Жаңа сілтемедегі сервер жүктеуді тоқтаған жерінен жалғастыра алмайды. Бұрынғы сілтеме "
        "өзгерген жоқ."
    ),
    "core.turbo.range_ignored": "Сервер Range тақырыбын елемеді (200 OK қайтарды).",
    "core.turbo.range_overflow": "Сервер сұралған ауқымнан көп байт жіберді.",
    "core.turbo.unexpected_status": "HTTP жауабының күтпеген коды: {status}.",
    "core.turbo.oversized": (
        "Сервер мәлімдегенінен көп дерек жіберді ({total} байт); жүктеу тоқтатылды."
    ),
    "core.turbo.requests_limited": "Сервер сұрауларды шектеді (HTTP {status}).",
    "core.turbo.download_error": "Файлды жүктеу қатесі: {error}",
    "core.component.downloading": "{name} {version} ({arch}) жүктелуде...",
    "core.component.verifying": "{name} мұрағатының SHA-256 бақылау сомасы тексерілуде...",
    "core.component.unpacking": "{name} ашылуда...",
    "core.component.binary_missing": "Мұрағаттан {name} файлы табылмады.",
    "core.ytdlp.broken_copy": "Жүктелген yt-dlp көшірмесі бүлінген немесе толық емес.",
    "core.ytdlp.bad_archive": "yt-dlp мұрағатының құрылымы жарамсыз, сондықтан қабылданбады.",
    "core.ytdlp.signature_failed": (
        "yt-dlp цифрлық қолтаңбасы тексеруден өтпеді: файлдар қабылданбады."
    ),
    "core.ytdlp.download_failed": "yt-dlp жаңартуын жүктеу мүмкін болмады: {error}",
    "core.ytdlp.self_test_failed": (
        "yt-dlp жаңа нұсқасы өзін-өзі тексеруден өтпеді және орнатылмады: {reason}"
    ),
    "core.ytdlp.checking": "yt-dlp соңғы нұсқасы ізделуде...",
    "core.ytdlp.downloading": "yt-dlp {version} жүктелуде...",
    "core.ytdlp.verifying": "yt-dlp цифрлық қолтаңбасы тексерілуде...",
    "core.ytdlp.unpacking": "yt-dlp ашылуда...",
    "core.ytdlp.self_testing": "yt-dlp жаңа нұсқасы өзін-өзі тексеруде...",
    "core.app_update.signature_failed": (
        "Жаңартудың қолтаңбасы Саурансофт кілтімен тексеруден өтпеді: жаңарту қабылданбады."
    ),
    "core.app_update.bad_manifest": (
        "Жаңарту сипаттамасы бүлінген немесе басқа бағдарламаға арналған."
    ),
    "core.app_update.not_configured": "Бағдарлама жаңартуларының сервері әзірге қосылмаған.",
    "core.app_update.no_connection": (
        "Жаңартулар серверімен байланыс жоқ. Интернет қосылымын тексеріп, қайталап "
        "көріңіз."
    ),
    "core.app_update.download_failed": "Жаңартуды жүктеу мүмкін болмады: {error}",
    "core.app_update.checking": "UniLoad Pro жаңа нұсқасы тексерілуде...",
    "core.app_update.downloading": "UniLoad Pro {version} жүктелуде...",
    "core.app_update.verifying": "Орнатушының бақылау сомасы тексерілуде...",
    "core.app_update.checksum_failed": (
        "Орнатушы жаңартудың қол қойылған сипаттамасымен сәйкес келмеді: файл қабылданбады."
    ),
    "core.app_update.windows_only": "Жаңарту тек Windows жүйесінде орнатылады.",
    "core.app_update.start_failed": "Орнатушыны іске қосу мүмкін болмады: {error}",
    # Main window
    "main.url.placeholder": (
        "Файлға, бейнеге немесе музыкаға сілтемені қойып, Enter пернесін басыңыз..."
    ),
    "main.url.accessible": "Жүктеуге арналған сілтемені жылдам енгізу",
    "main.url.description": (
        "Сілтемені қойып, Enter пернесін басыңыз. Бейнені немесе файлды жүктеуге болады, ал "
        "кәдімгі бет браузерде ашылады."
    ),
    "main.add": "Тексеру және жүктеу",
    "main.add.accessible": "Сілтемені тексеріп, жүктеуді бастау",
    "main.add.tooltip": "Сілтемені тексеру терезесін ашу (Ctrl+N)",
    "main.browser": "Браузер",
    "main.browser.accessible": "Кіріктірілген браузерді ашу. Өрісте сілтеме болса, сол ашылады",
    "main.import": "Импорт (.txt)",
    "main.import.accessible": "Мәтіндік файлдан сілтемелер тізімін импорттау",
    "main.import.tooltip": "Сілтемелер тізімін импорттау (Ctrl+O)",
    "main.pause": "Үзіліс",
    "main.resume": "Жалғастыру",
    "main.pause.accessible": "Белсенді жүктеуді кідірту немесе жалғастыру",
    "main.pause.tooltip": "Үзіліс / Жалғастыру (кестеде — Бос орын пернесі)",
    "main.cancel": "Бас тарту",
    "main.cancel.accessible": "Ағымдағы жүктеуден бас тартып, уақытша файлдарды жою",
    "main.restart": "Басынан бастау",
    "main.restart.accessible": "Ағымдағы жүктеуді басынан қайта бастау",
    "main.clear": "Тазалау",
    "main.clear.accessible": "Аяқталған және қатемен біткен жазбаларды тарихтан тазалау",
    "main.update.available": "UniLoad Pro бағдарламасының жаңа нұсқасы шықты: {version}.",
    "main.update.now": "Жаңарту…",
    "main.update.later": "Кейін",
    "main.status.ready": "Жұмысқа дайын",
    "main.status.disk_free": "Бос орын: {free}  |  ",
    "main.busy_title": "Жүктеу жүріп жатыр",
    "main.link.checking": "Сілтеме тексеріліп жатыр...",
    "main.starting": "Жүктеу басталуда...",
    "main.moving": "Дайын файл қалтаға көшіп жатыр...",
    "main.save_elsewhere_title": "{name} файлын қайда сақтау керек",
    "main.import.pick_title": "Сілтемелер тізімі бар файлды таңдаңыз",
    "main.import.filter": "Мәтіндік файлдар (*.txt)",
    "main.import.error_title": "Импорттау қатесі",
    "main.import.empty_title": "Тізім бос",
    "main.import.empty_text": "Таңдалған файлдан сілтеме табылмады.",
    "main.import.repeated": "Қайталанған сілтеме өткізілді: {count}",
    "main.import.ignored": "Сілтемесі жоқ жол: {count}",
    "main.import.nothing_new_title": "Жаңа сілтеме жоқ",
    "main.import.cut_title": "Сілтемелердің бәрі қосылған жоқ",
    "main.import.cut_text": (
        "Бағдарлама файлдан алғашқы {limit} сілтемені алады. Қосылмаған сілтеме: {count}. "
        "Қалған сілтемелерді басқа файлға сақтап, бөлек қосыңыз."
    ),
    "main.queue.added": "Кезекке қосылды. Күтіп тұрған сілтеме: {count}",
    "main.queue.starting": "Кезек басталады, сілтеме саны: {count}...",
    "main.sorted": "Сұрыптау: {order}",
    "main.continue.title": "Аяқталмаған жүктеулер",
    "main.continue.text": "Жүктеуді жалғастырасыз ба? Сілтеме саны: {count}.",
    "main.continue.later": (
        "Күтіп тұрған сілтеме: {count}. Бастау үшін «Жалғастыру» түйм"
        "есін басыңыз."
    ),
    "main.cancel_waiting.title": "Кезектегі жүктеулердің бәрінен бас тартасыз ба?",
    "main.cancel_waiting.text": (
        "Кезектегі жүктеулер басталмайды, сілтеме саны: {count}. Олар тізімде «Бас тартылды» "
        "күйімен қалады. Ағымдағы жүктеу жалғасады."
    ),
    "main.cancel_waiting.yes": "Кезектегілерден бас тарту",
    "main.cancel_waiting.keep": "Кезекте қалдыру",
    "main.cancel_waiting.done": "Бас тартылған жүктеу саны: {count}",
    "main.paused_snapshot": "Жүктеу кідіртілді",
    "main.resuming_snapshot": "Жүктеу жалғасуда...",
    "main.paused": "Жүктеу кідіртілді",
    "main.resumed": "Жүктеу жалғасты",
    "main.cancelling": "Тоқтатылуда, уақытша файлдар жойылуда...",
    "main.restarting": "Жүктеу басынан қайта басталуда...",
    "main.done": "Дайын: {name}",
    "main.cancelled": "Жүктеуден бас тартылды",
    "main.failed": "Жүктеу қатесі: {reason}",
    "main.unknown": "белгісіз",
    "main.queue.report": (
        "Барлық сілтеме: {total}\nЖүктелді: {success}\nӨткізілді: {skipped}\nҚате: {failed}"
    ),
    "main.queue.cancelled": "Бас тартылды: {count}",
    "main.queue.with_errors": "Кезек ескертулермен аяқталды",
    "main.queue.done": "Кезек аяқталды",
    "main.queue.held": "Кезек тоқтады",
    "main.worker_failed_title": "Жүктеу сәтсіз аяқталды",
    "main.folder_opened": "Қалта ашылды: {path}",
    "main.folder_missing_title": "Қалта табылмады",
    "main.folder_missing_text": "Қалта жылжытылған, жойылған немесе дискісі қосылмаған:\n{path}",
    "main.file_missing_title": "Файл табылмады",
    "main.file_missing_text": "Файл басқа орынға жылжытылған немесе дискіден жойылған:\n{path}",
    "main.no_file": "Ашатын файл жоқ: бұл жазбаның файлы жүктелмеген",
    "main.risky_title": "Бұл файлды ашасыз ба?",
    "main.risky_text": (
        "«{name}» файлы интернеттен жүктелді ({source}). Мұндай файлдар бағдарламаны іске "
        "қосып, Windows баптауларын өзгерте алады.\n\nДереккөзге сенсеңіз ғана ашыңыз."
    ),
    "main.unknown_source": "белгісіз дереккөз",
    "main.file_opened": "Файл ашылды: {name}",
    "main.sha_copied": "SHA-256 бақылау сомасы алмасу буферіне көшірілді.",
    "main.url_copied": "Сілтеме алмасу буферіне көшірілді.",
    "main.delete_title": "Тізімнен жою",
    "main.delete_text": (
        "«{name}» жазбасын тарихтан жою керек пе?\nЖүктелген файл дискіде қалады."
    ),
    "main.deleted": "Жазба тарихтан жойылды (дискідегі файл сақталды).",
    "main.delete_text_saved": (
        "«{name}» жазбасын тарихтан жою керек пе?\nЖүктелген дерек те жойылады: {size}. Бұл "
        "жүктеуді жалғастыру мүмкін болмайды."
    ),
    "main.deleted_saved": "Жазба мен жүктелген дерек жойылды.",
    "main.clear_title": "Тарихты тазалау",
    "main.clear_text": (
        "Аяқталған және қатемен біткен жазбаларды тізімнен жою керек пе?\nЖүктелген "
        "файлдар өз қалталарында қалады."
    ),
    "main.clear_text_saved": (
        "Аяқталған және қатемен біткен жазбаларды тізімнен жою керек пе?\nЖүктелген файлдар өз "
        "қалталарында қалады. Аяқталмаған жүктеулердің жүктелген бөліктері жойылады: {size}."
    ),
    "main.cleared": "Тазаланған тарих жазбалары: {count}",
    "main.close_busy_yes": "Тоқтату және шығу",
    "main.close_busy_text": (
        "Файл әлі жүктеліп жатыр. Шықсаңыз, жүктелген бөлігі мен кезек сақталады. Келесі рет "
        "қосқанда бағдарлама жүктеуді жалғастыруды сұрайды."
    ),
    "main.closing": "Белсенді жүктеу аяқталуда...",
    "main.start_failed": (
        "Бағдарлама тарих пен баптауларды аша алмады, сондықтан іске қосылмады.\n\n{reason}"
    ),
    "main.data_folder_failed": "Бағдарлама деректерінің қалтасына кіру мүмкін емес: {path}",
    "main.history_failed_title": "Тарих өзгерген жоқ",
    "main.crash_title": "Күтпеген қате",
    "main.crash_text": (
        "{error}\n\nТолық мәліметтер бағдарлама журналына жазылды. Қате қайталанса, "
        "UniLoad Pro бағдарламасын қайта іске қосыңыз."
    ),
    "main.already_running": (
        "UniLoad Pro қазірдің өзінде іске қосылған. Бағдарламаның ашық терезесіне ауысыңыз."
    ),
    "main.status.tools": "FFmpeg: {ffmpeg} · Deno: {deno} ({arch})",
    "main.status.tool_ready": "бар",
    "main.status.tool_missing": "жоқ",
    "main.status.tool_on_demand": "алғашқы медиа жүктеуде жүктеледі",
    "main.cancel_confirm_title": "Жүктеуден бас тарту керек пе?",
    "main.cancel_confirm_text": (
        "{size} жүктеліп қойды. Бас тартқаннан кейін жүктелген бөлік жойылады, жүктеуді "
        "жалғастыру мүмкін болмайды."
    ),
    "main.cancel_confirm_yes": "Бас тарту және жою",
    "main.restart_confirm_title": "Жүктеуді басынан бастау керек пе?",
    "main.restart_confirm_text": (
        "{size} жүктеліп қойды. Жүктелген бөлік жойылады, жүктеу басынан басталады."
    ),
    "main.restart_confirm_yes": "Басынан бастау",
    "main.confirm_keep": "Жүктеуді жалғастыру",
    # Units
    "unit.speed.mb": "{value} МБ/с",
    "unit.speed.kb": "{value} КБ/с",
    "unit.speed.b": "{value} Б/с",
    "unit.unknown": "Белгісіз",
    "unit.b": "{value} Б",
    "unit.kb": "{value} КБ",
    "unit.mb": "{value} МБ",
    "unit.gb": "{value} ГБ",
    # Task statuses
    "status.pending": "Күтуде",
    "status.inspecting": "Тексеру",
    "status.downloading": "Жүктелуде",
    "status.paused": "Үзіліс",
    "status.assembling": "Жинау",
    "status.completed": "Аяқталды",
    "status.skipped": "Өткізілді",
    "status.cancelled": "Бас тартылды",
    "status.failed": "Қате",
    # Navigation tree
    "tree.all": "Барлық жүктеулер",
    "tree.active": "Белсенді",
    "tree.completed": "Аяқталғандар",
    "tree.errors": "Қатесі барлар",
    "tree.video": "Бейне",
    "tree.audio": "Музыка",
    "tree.files": "Файлдар мен мұрағаттар",
    "tree.accessible": "Жүктеу санаттары мен қалталары бойынша шарлау",
    "tree.description": (
        "Жүктеулер санатын немесе сақтау қалтасын таңдаңыз. Қалтаны екі рет шерту оны "
        "Зерттеушіде ашады."
    ),
    "tree.overview": "Шолу",
    "tree.folders": "Жүктеу қалталары",
    "tree.folder_tooltip": "Сақтау қалтасы: {path}",
    "tree.open_folder": "Қалтаны Зерттеушіде ашу",
    # Background workers
    "worker.inspect_failed": "Сілтемені тексеру қатесі: {error}",
    "worker.download_failed": "Жүктеу ақауы: {error}",
    # Downloads table
    "table.col.name": "Файл атауы",
    "table.col.status": "Күйі",
    "table.col.progress": "Барысы",
    "table.col.size": "Өлшемі",
    "table.col.speed": "Жылдамдық / Қалды",
    "table.col.source": "Дереккөз",
    "table.sort.added": "қосылу ретімен, алдымен жаңалары",
    "table.sort.ascending": "өсу ретімен",
    "table.sort.descending": "кему ретімен",
    "table.accessible": "Жүктеулер тізімі",
    "table.description": (
        "Белсенді және аяқталған файлдар кестесі. Enter — файлды ашу, Бос орын — үзіліс, "
        "Shift+F10 — мәтінмәндік мәзір."
    ),
    "table.threads_short": " ({threads} ағын)",
    "table.offline": "Интернетті күту",
    "table.paused": "Үзіліс",
    "table.assembling": "Жинау / SHA-256",
    "table.empty.all": (
        "Жүктеулеріңіз осында көрінеді. Жоғарыдағы өріске сілтемені қойып, Enter "
        "пернесін басыңыз."
    ),
    "table.empty.filter": "Бұл бөлімде жүктеу жоқ.",
    "table.menu.open": "Файлды ашу",
    "table.menu.reveal": "Зерттеушіде көрсету",
    "table.menu.retry": "Қайта жүктеу",
    "table.menu.move_again": "Көшіруді қайталау",
    "table.menu.save_elsewhere": "Басқа қалтаға сақтау…",
    "table.menu.new_link": "Жаңа сілтеме көрсету…",
    "table.menu.copy_sha": "SHA-256 көшіру",
    "table.menu.copy_url": "Сілтемені көшіру",
    "table.menu.delete": "Тізімнен жою",
    # Details panel
    "details.progress.accessible": "Ағымдағы немесе таңдалған жүктеудің барысы",
    "details.ready_paste": "Жүйе дайын — жүктеу үшін жоғарыға сілтеме қойыңыз",
    "details.more": "Толығырақ",
    "details.less": "Мәліметтерді жасыру",
    "details.toggle.accessible": "Жүктеу туралы толық мәліметтерді көрсету немесе жасыру",
    "details.engine": "Қозғалтқыш және күйі:",
    "details.size_source": "Өлшемі және дереккөзі:",
    "details.path": "Дискідегі жолы:",
    "details.open_folder": "Қалтаны ашу",
    "details.copy_sha": "SHA-256 көшіру",
    "details.url_event": "Сілтеме / Оқиға:",
    "details.ready_select": "Жүйе дайын — тапсырманы таңдаңыз немесе сілтеме қойыңыз",
    "details.engine.turbo": "Турбо (curl_cffi)",
    "details.engine.media": "Медиа (yt-dlp)",
    "details.path_pending": "Орындалуда / көрсетілмеген",
    "details.sha_later": "Аяқталғаннан кейін есептеледі",
    "details.threads": " | {threads} ағын",
    "details.verifying": "Тұтастығы тексерілуде...",
    "details.preparing": "Файл дайындалуда...",
    "details.sha_computing": "Аяқталғаннан кейін есептеледі",
    # New link for an unfinished download
    "new_link.title": "Жаңа сілтеме",
    "new_link.file": "Файл: {name}",
    "new_link.text": (
        "{total} ішінен {downloaded} жүктелді. Осы файлдың жаңа сілтемесін қойыңыз. Бағдарлама "
        "оны тексеріп, жүктеуді тоқтаған жерінен жалғастырады."
    ),
    "new_link.label": "&Жаңа сілтеме:",
    "new_link.continue": "Жүктеуді жалғастыру",
    # New download window
    "add.quality.best": "Ең жоғары",
    "add.window_title": "Жаңа жүктеу — UniLoad Pro",
    "add.title": "Жаңа жүктеу",
    "add.subtitle": (
        "Файлға немесе бейнеге сілтеме қойыңыз. Бағдарлама серверді тексеріп, сақтау "
        "қалтасын анықтайды және қолжетімді сапа нұсқаларын көрсетеді."
    ),
    "add.url_label": "Жүктеу сілтемесі:",
    "add.url_accessible": "Жүктеу сілтемесі",
    "add.inspect": "Тексеру",
    "add.inspect_accessible": "Сілтемені серверде тексеру",
    "add.badge_ready": "Тексеруге дайын",
    "add.press_inspect": (
        "Серверді тексеру үшін «Тексеру» батырмасын немесе Enter пернесін басыңыз."
    ),
    "add.name": "Атауы: {name}",
    "add.size": "Өлшемі: {size}",
    "add.folder": "Қалта: {folder}",
    "add.mode_pending": "Режим: тексеруден кейін анықталады",
    "add.type": "Жүктеу түрі:",
    "add.video": "Бейне",
    "add.audio": "Аудио",
    "add.quality": "Сервердегі сапа:",
    "add.quality_accessible": "Бейне немесе аудио сапасын таңдау",
    "add.start": "Жүктеуді бастау",
    "add.enter_url": "Тексеру үшін сілтеме енгізіңіз.",
    "add.badge_inspecting": "Тексеру",
    "add.contacting": "Сервермен байланыс және пішімдерді талдау...",
    "add.playlist": "{name} (ойнату тізімі: {count})",
    "add.badge_media": "Медиа қозғалтқышы",
    "add.media_recognized": "Медиаресурс танылды. Пішім мен сапаны таңдаңыз.",
    "add.size_depends": "сапаға байланысты",
    "add.media_engine_note": (
        "Қозғалтқыш: yt-dlp + FFmpeg (TLS тексеруі қосулы, файлдар «Бейне» және «Музыка» "
        "қалталарына орналастырылады)."
    ),
    "add.badge_single": "1 ағын",
    "add.mode_single": (
        "Қауіпсіз бір ағынды режим (шағын файл, сайт шектеуі немесе Range қолдамайтын "
        "сервер)."
    ),
    "add.badge_turbo": "Турбо, ағын саны: {threads}",
    "add.mode_turbo": "Турбо режим, ағын саны: {threads}, бұғаттаудан бейімделгіш қорғаныспен.",
    "add.server_hash": " | Сервер хеші: {algo}",
    "add.auto_sha": " | SHA-256 автоматты түрде есептеледі",
    "add.file_ready": "Файл тексерілді және қауіпсіз жүктеуге дайын.",
    "add.badge_failed": "Тексеру қатесі",
    "add.best_auto": "Ең жоғары (автоматты таңдау)",
    # Components window
    "components.title": "Құрамдастар",
    "components.intro": (
        "Бағдарлама бейне мен музыканы жүктеп, өңдейтін құрамдастар. Әр жүктеу "
        "тексеріледі: yt-dlp — әзірлеушілерінің цифрлық қолтаңбасы бойынша, FFmpeg пен "
        "Deno — бағдарламаға енгізілген бақылау сомасы бойынша. Өзгерістер бірден күшіне "
        "енеді, yt-dlp жаңартуы — қайта іске қосқаннан кейін."
    ),
    "components.ytdlp.name": "yt-dlp — бейне сайттарынан жүктеу",
    "components.ffmpeg.name": "FFmpeg — біріктіру және қайта кодтау",
    "components.deno.name": "Deno — YouTube тексерулері",
    "components.version_bundled": "Нұсқа {version} (бағдарламаға енгізілген)",
    "components.version_updated": "Нұсқа {version} (жаңарту)",
    "components.pending_restart": (
        "{version} нұсқасы орнатылды, қайта іске қосқаннан кейін жұмыс істейді."
    ),
    "components.pending_bundled": "Қайта іске қосқаннан кейін енгізілген нұсқа пайдаланылады.",
    "components.managed": "Бағдарлама орнатқан, нұсқа {version}",
    "components.found": "Табылды: {path}",
    "components.missing.ffmpeg": (
        "Орнатылмаған — алғашқы бейнені жүктеген кезде автоматты түрде жүктеледі."
    ),
    "components.missing.deno": "Табылмады — YouTube бейнелерінің бір бөлігі жүктелмеуі мүмкін.",
    "components.check_update": "Жаңартуларды тексеру",
    "components.reset": "Енгізілген нұсқаны қайтару",
    "components.reinstall": "Қайта орнату",
    "components.install": "Орнату",
    "components.progress_accessible": "Орындалу барысы",
    "task.cancelling": "Тоқтатылып жатыр…",
    "task.cancelled": "Тоқтатылды. Ештеңе орнатылған жоқ, бұрынғы нұсқа орнында қалды.",
    "components.working": "Күте тұрыңыз…",
    "components.busy_text": (
        "Құрамдастарды ағымдағы жүктеу аяқталғаннан кейін немесе одан бас тартқаннан кейін "
        "жаңартуға болады."
    ),
    "components.up_to_date": "yt-dlp соңғы нұсқасы орнатылған ({version}).",
    "components.updated": "yt-dlp {version} тексерілді және орнатылды.",
    "components.updated_restart_text": (
        "yt-dlp {version} тексерілді және орнатылды. Ол қайта іске қосқаннан кейін жұмыс "
        "істейді. UniLoad Pro бағдарламасын қазір қайта іске қосу керек пе?"
    ),
    "components.reset_restart_text": (
        "Қайта іске қосқаннан кейін yt-dlp енгізілген нұсқасы пайдаланылады. UniLoad Pro "
        "бағдарламасын қазір қайта іске қосу керек пе?"
    ),
    "components.reinstalled": (
        "{name} қайта орнатылды: нұсқа {version}, бақылау сомасы тексерілді."
    ),
    "components.error_title": "Орындау мүмкін болмады",
    "components.failed_update_title": "yt-dlp жаңартуы өшірілді",
    "components.failed_update_text": (
        "yt-dlp {version} жаңартуы іске қосылмады, сондықтан бағдарлама енгізілген нұсқаға "
        "қайтты. Қайта жаңартуды «Құралдар → Құрамдастар» терезесінде жасауға болады."
    ),
    # Help window
    "help.title": "Анықтама — UniLoad Pro",
    "help.search.label": "&Анықтамадан іздеу:",
    "help.search.placeholder": "Мысалы: ағын, ойнату тізімі, қалта",
    "help.search.accessible": "Анықтамадан іздеу",
    "help.topics.accessible": "Анықтама бөлімдері",
    "help.content.accessible": "Анықтама бөлімінің мәтіні",
    "help.no_results": "Ештеңе табылмады. Басқа сөзбен іздеп көріңіз.",
    "help.missing": "Анықтама файлдары табылмады. UniLoad Pro бағдарламасын қайта орнатыңыз.",
    # Program update window
    "app_update.title": "UniLoad Pro жаңарту",
    "app_update.current": "Орнатылған нұсқа: {version}",
    "app_update.intro": (
        "Бағдарлама жаңартуға Саурансофт қол қойғанын және орнатушы қол қойылған "
        "сипаттамамен сәйкес келетінін тексереді. Тек осыдан кейін ғана ол іске қосылады."
    ),
    "app_update.check": "Жаңартуларды тексеру",
    "app_update.install": "Жүктеу және орнату",
    "app_update.notes_accessible": "Қолжетімді нұсқадағы жаңалықтар",
    "app_update.up_to_date": "Сізде соңғы нұсқа орнатылған ({version}).",
    "app_update.available": "{version} нұсқасы қолжетімді ({size} МБ).",
    "app_update.confirm": (
        "UniLoad Pro {version} орнатушысы тексерілді. Оны орнату үшін бағдарлама жабылып, "
        "орнатудан кейін қайта ашылады. Қазір орнату керек пе?"
    ),
    "app_update.ready_later": (
        "Орнатушы жүктеліп, тексерілді. Оны кейін осы терезеден орнатуға болады."
    ),
    "app_update.busy_text": (
        "Бағдарламаны ағымдағы жүктеу аяқталғаннан кейін немесе одан бас тартқаннан кейін "
        "жаңартуға болады."
    ),
    # Browser
    "browser.name": "Браузер",
    "browser.back": "Артқа",
    "browser.forward": "Алға",
    "browser.reload": "Жаңарту",
    "browser.stop": "Тоқтату",
    "browser.home": "Басты бет",
    "browser.address": "Мекенжай немесе іздеу",
    "browser.address.description": "Сайт мекенжайын немесе іздейтін сөзді жазып, Enter басыңыз",
    "browser.tabs": "Қойындылар",
    "browser.new_tab": "Жаңа қойынды",
    "browser.page": "Бет",
    "browser.loading": "Бет жүктеліп жатыр",
    "browser.load_failed": "Бет ашылмады: {host}",
    "browser.certificate": "{host} сайты бұғатталды: сертификаты жарамсыз",
    "browser.popup_refused": "Сайт жаңа терезені өзі ашпақ болды, браузер оны ашпады",
    "browser.zoom": "Масштаб {percent} %",
    "browser.find": "Беттен іздеу",
    "browser.find.next": "Келесі",
    "browser.find.previous": "Алдыңғы",
    "browser.find.close": "Іздеуді жабу",
    "browser.find.result": "{count} сәйкестіктің {number}-сі",
    "browser.find.nothing": "Ештеңе табылмады",
    "browser.permission": "{host} сайты рұқсат сұрап тұр: {device}. Рұқсат бересіз бе?",
    "browser.device.microphone": "микрофон",
    "browser.device.camera": "камера",
    "browser.device.location": "орналасқан жер",
    "browser.device.clipboard": "алмасу буферін оқу",
    "browser.device.downloads": "бірнеше файлды жүктеу",
    "browser.page_crashed": "Бет жұмысын тоқтатты. Оны қайта ашу керек пе?",
    "browser.engine_crashed": "Браузер жұмысын тоқтатты, терезесі жабылды. Браузерді қайта ашыңыз.",
    "browser.no_engine": (
        "Браузер іске қосылмады. Windows жүйесінің «Microsoft Edge WebView2» компоненті "
        "орнатылғанын тексеріңіз."
    ),
    "browser.download": "Жүктеу",
    "browser.download.found": "Жүктеу, табылғаны: {count}",
    "browser.download.accessible": "Беттен табылған бейне мен аудионы көрсету",
    "browser.download.added": "Жүктеулерге қосылды",
    "browser.menu": "Мәзір",
    "browser.bookmark.add": "Бетбелгі қосу",
    "browser.bookmark.remove": "Бетбелгіні жою",
    "browser.bookmark.added": "Бетбелгі қосылды",
    "browser.bookmark.removed": "Бетбелгі жойылды",
    "browser.bookmark.failed": "Бетбелгілер өзгерген жоқ: файлға қол жетпейді",
    "browser.bookmarks": "Бетбелгілер",
    "browser.history": "Тарих",
    "browser.settings": "Браузер баптаулары",
    "browser.help": "Анықтама",
    "browser.places.search": "Атауы мен мекенжайы арқылы іздеу",
    "browser.places.empty": "Ештеңе табылмады",
    "browser.places.open": "Ашу",
    "browser.places.delete": "Жою",
    "browser.places.deleted": "Жойылды",
    "browser.places.delete_all": "Бәрін жою",
    "browser.places.delete_all.question": (
        "Кірген беттер тарихын толық жою керек пе? Бетбелгілер қалады."
    ),
    "browser.places.not_deleted": "Жою мүмкін болмады: файлға қол жетпейді. Қайталап көріңіз.",
    "browser.clear.title": "Браузер деректерін тазалау",
    "browser.clear.label": "Нені жою керек:",
    "browser.clear.history": "&Кірген беттер тарихы",
    "browser.clear.sites": "&Cookies файлдары мен сайт деректері, соның ішінде кіру деректері",
    "browser.clear.passwords": "&Сақталған құпия сөздер мен форма деректері",
    "browser.clear.cache": "Беттердің &уақытша файлдары",
    "browser.clear.hint": (
        "Cookies жойылса, сайттарға қайта кіресіз, ал кезектегі жүктеулер кіру "
        "деректерінен айырылады. Бетбелгілер мен жүктелген файлдар жойылмайды."
    ),
    "browser.clear.button": "Жою",
    "browser.clear.working": "Деректер жойылып жатыр",
    "browser.clear.done": "Браузер деректері жойылды.",
    "browser.clear.failed": (
        "Деректерді толық жою мүмкін болмады. Браузерді жауып, қайталап көріңіз."
    ),
    "browser.account_warning": (
        "Сіз Google аккаунтына кіріп жатырсыз. Кіргеннен кейін YouTube бейнелері осы "
        "аккаунт атынан жүктеледі, сондықтан YouTube оны шектеуі немесе бұғаттауы "
        "мүмкін. Ашық бейнелер аккаунтсыз да жүктеледі. Кіру деректерін жүктеулерге "
        "беруді браузер баптауларында өшіруге болады."
    ),
    "browser.setup.title": "Браузерге керек құрамдас",
    "browser.setup.text": (
        "Браузерге Windows жүйесінің «Microsoft Edge WebView2» құрамдасы керек, бұл "
        "компьютерде ол жоқ. Бағдарлама орнатушыны Microsoft сайтынан жүктеп (шамамен 2 "
        "МБ), оның қолтаңбасын тексереді. Құрамдастың өзін орнатушы бөлек жүктейді."
    ),
    "browser.setup.install": "Жүктеп, орнату",
    "browser.setup.downloading": "Microsoft орнатушысы жүктеліп жатыр",
    "browser.setup.verifying": "Microsoft қолтаңбасы тексеріліп жатыр",
    "browser.setup.installing": "Құрамдас орнатылып жатыр, бұл бірнеше минут алуы мүмкін",
    "browser.setup.bad_signature": (
        "Файлда Microsoft компаниясының жарамды қолтаңбасы жоқ. Файл жойылды, ештеңе "
        "орнатылған жоқ."
    ),
    "browser.setup.download_failed": "Орнатушы жүктелмеді: {error}",
    "browser.setup.failed": "Құрамдас орнатылмады: {error}",
    "browser.found.title": "Беттен табылғандар",
    "browser.found.label": "Нені жүктеу керек",
    "browser.media.nameless": "Атауы жоқ бейне",
    "browser.media.kind.page": "беттегі бейне",
    "browser.media.kind.page_audio": "беттегі аудио",
    "browser.media.kind.hls": "{container} бейне ағыны",
    "browser.media.kind.dash": "{container} бейне ағыны",
    "browser.media.kind.video": "{container} бейнесі",
    "browser.media.kind.audio": "{container} аудиосы",
    "browser.media.size_about": "шамамен {size}",
    "browser.media.size_unknown": "көлемі белгісіз",
}

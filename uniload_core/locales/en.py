"""English interface text (same keys and placeholders as ru.py)."""

from __future__ import annotations

from typing import Final

MESSAGES: Final[dict[str, str]] = {
    # Storage
    "storage.error.folder_unavailable": (
        "The download folder is unavailable: {path}. Check that the drive is connected, or "
        "choose another folder in Settings."
    ),
    # Errors of links, network and sites; playlist report; history recovery
    "storage.error.name_taken": (
        "The folder has too many files named {name}. Remove some of them and download again."
    ),
    "storage.error.part_missing": (
        "The temporary file {name} disappeared before the download ended. Download the file "
        "again."
    ),
    "storage.error.move_failed": (
        "The file is downloaded and safe, but it was not moved to the folder {folder}: {error}. "
        "Choose Move again or Save to another folder."
    ),
    "storage.error.read_only": (
        "Files cannot be written to this folder: {path}. Choose another folder in Settings."
    ),
    "security.url.empty": "The link is empty.",
    "security.url.too_long": "The link is longer than {limit} characters.",
    "security.url.control_chars": "The link contains control characters that are not allowed.",
    "security.url.bad_scheme": "Only links that start with http:// or https:// are supported.",
    "security.url.no_host": "The link has no site address.",
    "security.url.bad_host": "Invalid site address: {host}.",
    "security.url.bad_port": "The link has a wrong port number.",
    "security.dns_failed": (
        "Site {host} was not found. Check the address and your internet connection."
    ),
    "security.internal_address": (
        "The address {host} belongs to an internal network. Downloads from such addresses are "
        "blocked."
    ),
    "security.internal_resolved": (
        "Site {host} points to the internal network address {ip}. Downloads from such "
        "addresses are blocked."
    ),
    "security.downgrade": (
        "The site redirected from secure HTTPS to insecure HTTP. The download was stopped."
    ),
    "security.path_outside": "The path {path} is outside the permitted folder.",
    "net.dns": "The site was not found. Check the address and your internet connection.",
    "net.connect": (
        "Could not connect to the server. Check your internet connection or try again later."
    ),
    "net.timeout": "The server did not answer in time.",
    "net.tls": (
        "The secure connection to the site could not be verified. Check the date and time in "
        "Windows."
    ),
    "net.proxy": "The proxy server refused the connection.",
    "net.dropped": "The connection to the server was lost.",
    "net.bad_reply": (
        "The server sent a faulty reply, so the file cannot be downloaded. Try again later or use "
        "another link."
    ),
    "net.other": "Network error (curl code {code}).",
    "media.error.private": "private video, only the owner and invited people can watch it",
    "media.error.members": "the video is for paying channel members only",
    "media.error.bot": "the site asks to confirm that you are not a robot. Try again later",
    "media.error.age": "age-restricted video, signing in is required",
    "media.error.geo": "the video is not available in your country",
    "media.error.removed": "the video has been removed",
    "media.error.not_started": "the live stream or premiere has not started yet",
    "media.error.drm": "the video is copy-protected (DRM)",
    "media.error.login": "the site shows this video only after signing in",
    "media.error.live": (
        "this is a live stream, and the program downloads only finished recordings. Try again "
        "when the stream is over and the site has saved it"
    ),
    "media.error.transport": "the site sends this video in a way that the program does not support",
    "media.error.unsupported": "no video that can be downloaded was found on this page",
    "media.error.no_format": "the site did not offer the video in the chosen quality",
    "media.error.unavailable": "the video is unavailable",
    "core.media.playlist_failed": "Playlist videos not downloaded: {count}",
    "core.media.playlist_failed_more": "and {count} more",
    "core.media.playlist_interrupted": (
        "The playlist was stopped, there is no connection: {reason} Download again continues "
        "it; finished files are not downloaded twice."
    ),
    "main.playlist.partial": "Done, but part of the playlist was not downloaded",
    "main.queue.unverified": "Files that cannot be checked for completeness: {count}",
    "main.queue.partial": "Playlists downloaded only in part: {count}",
    "main.recovery.title": "Download history restored",
    "main.recovery.from_backup": (
        "The history file was damaged. The program restored the history and settings from the "
        "backup copy; the latest records may be missing. Downloaded files are not "
        "affected.\n\nThe damaged file was kept: {path}"
    ),
    "main.recovery.lost": (
        "The history file was missing or empty. The program restored the history and settings "
        "from the backup copy; the latest records may be missing. Downloaded files are not "
        "affected."
    ),
    "main.recovery.empty": (
        "The history file was damaged and there is no backup copy. The history and settings "
        "start anew. Downloaded files are not affected.\n\nThe damaged file was kept: {path}"
    ),
    # Menu bar
    "menu.file": "&File",
    "menu.file.new": "New download…\tCtrl+N",
    "menu.file.import": "Import link list…\tCtrl+O",
    "menu.file.exit": "Exit",
    "menu.tools": "&Tools",
    "menu.tools.settings": "Settings…\tCtrl+,",
    "menu.help": "&Help",
    "menu.help.about": "About UniLoad Pro",
    "menu.tools.components": "Components…",
    "menu.help.contents": "Help\tF1",
    "menu.help.check_updates": "Check for program updates…",
    "menu.file.focus_url": "Go to link field\tCtrl+L",
    "menu.download": "&Download",
    "menu.download.pause": "Pause",
    "menu.download.resume": "Resume",
    "menu.download.cancel": "Cancel download…",
    "menu.download.restart": "Start over…",
    "menu.download.cancel_waiting": "Cancel all waiting…",
    "menu.download.reveal": "Show in File Explorer\tCtrl+Shift+O",
    "menu.download.copy_sha": "Copy SHA-256",
    "menu.download.copy_url": "Copy link",
    "menu.download.clear": "Clear history…",
    "menu.view": "&View",
    "menu.view.details": "Details panel\tCtrl+I",
    "menu.view.refresh": "Refresh list\tF5",
    "menu.view.sort": "Sort",
    "menu.view.sort.ascending": "Ascending",
    "menu.view.sort.descending": "Descending",
    # Settings window
    "settings.title": "Settings",
    "settings.sections.accessible": "Settings sections",
    "settings.section.downloads": "Downloads",
    "settings.section.folders": "Folders",
    "settings.ok": "OK",
    "settings.cancel": "Cancel",
    "settings.reset_default": "Default",
    "settings.not_saved_title": "The settings were not saved",
    "settings.saved_status": "Settings saved",
    "settings.saved_for_next": "Settings saved. Folders and threads change from the next file",
    "settings.busy_title": "Download in progress",
    "settings.threads.label": "&Threads per file:",
    "settings.threads.accessible": "Number of threads per file, from {min} to {max}",
    "settings.threads.hint": (
        "Default is {default}. More threads speed up downloads from fast servers. A file "
        "is split into parts of at least 8 MB, so small files get fewer threads: a 20 MB "
        "file downloads in 2 threads, a file under 8 MB in one."
    ),
    "settings.threads.reset_accessible": "Restore the default number of threads",
    "settings.threads.warning": (
        "More than {threshold} threads: some servers treat this as an attack and "
        "temporarily block the download. For video sites the program still uses at most "
        "{media_max} threads."
    ),
    "settings.threads.single_thread_sites": (
        "Google Drive, Mega, Yandex Disk and Cloud Mail.ru always download in a single "
        "thread: these sites corrupt files downloaded in several threads."
    ),
    "settings.folders.intro": (
        "Where to save downloads. Inside the chosen folder, files are sorted into "
        "subfolders by site."
    ),
    "settings.folder.video": "&Video:",
    "settings.folder.music": "&Music:",
    "settings.folder.files": "&Other files:",
    "settings.folder.video.name": "video",
    "settings.folder.music.name": "music",
    "settings.folder.files.name": "other files",
    "settings.folder.path_accessible": "Folder for {name}",
    "settings.folder.browse": "Browse…",
    "settings.folder.browse_accessible": "Choose a folder for {name}",
    "settings.folder.reset_accessible": "Restore the default folder for {name}",
    "settings.folder.default_hint.video": "Default: the Windows Videos folder",
    "settings.folder.default_hint.music": "Default: the Windows Music folder",
    "settings.folder.default_hint.files": "Default: Downloads\\UniLoad",
    "settings.folder.custom_hint": "Custom folder selected",
    "settings.folder.pick_title": "Folder for {name}",
    "settings.folder.invalid_title": "This folder cannot be used",
    "settings.folder.error.not_absolute": "Enter the full path to the folder.",
    "settings.folder.error.unavailable": (
        "The folder is unavailable: {path}. Check that the drive is connected."
    ),
    "settings.folder.error.system": (
        "This is a Windows system folder: {path}. Choose a folder for your own files."
    ),
    "settings.folder.error.app_data": (
        "UniLoad Pro keeps its own service data in this folder: {path}. Choose another "
        "folder."
    ),
    "settings.folder.error.not_dir": "This is not a folder: {path}.",
    "settings.folder.error.read_only": (
        "Files cannot be written to this folder: {path}. Choose another folder or check "
        "the access permissions."
    ),
    "settings.section.language": "Language",
    "settings.language.label": "Interface &language:",
    "settings.language.accessible": "Interface language",
    "settings.language.hint": (
        "The language changes after the program restarts. On first launch UniLoad Pro uses "
        "the Windows display language."
    ),
    "settings.language.restart_title": "Restart the program",
    "settings.language.restart_text": (
        "The interface language will change after a restart. Restart UniLoad Pro now?"
    ),
    "settings.section.browser": "Browser",
    "settings.browser.home": "&Home page:",
    "settings.browser.home.hint": (
        "If the field is empty, the first page of the chosen search engine opens."
    ),
    "settings.browser.home.wrong": (
        "The address of the home page is not correct. Example: example.com"
    ),
    "settings.browser.search": "&Search engine:",
    "settings.browser.search.accessible": "Search engine",
    "settings.browser.search.duckduckgo": "DuckDuckGo",
    "settings.browser.search.google": "Google",
    "settings.browser.search.bing": "Bing",
    "settings.browser.search.yandex": "Yandex",
    "settings.browser.login": "Share the site &login with downloads",
    "settings.browser.login.hint": (
        "A download from the browser gets the cookies of its site, so files that need a "
        "login work too. Without this the browser itself gets such files, and videos may "
        "fail."
    ),
    "settings.browser.passwords": "Offer to save &passwords",
    "settings.browser.clear": "&Clear browser data…",
    "settings.section.updates": "Updates",
    "settings.updates.check_at_start": "Check for updates at &startup",
    "settings.updates.hint": (
        "At most once a day the program contacts the UniLoad Pro releases page on "
        "GitHub. Nothing is downloaded or installed without your consent."
    ),
    "settings.section.appearance": "Appearance",
    "settings.theme.label": "&Theme:",
    "settings.theme.accessible": "Interface theme",
    "settings.theme.system": "Same as Windows",
    "settings.theme.dark": "Dark",
    "settings.theme.light": "Light",
    "settings.theme.hint": (
        "The theme changes immediately, without a restart. “Same as Windows” follows the "
        "Windows app mode (Settings → Personalization → Colors) and switches along with it."
    ),
    # About window
    "about.title": "About UniLoad Pro",
    "about.version": "Version {version}",
    "about.developer": "Developer: {developer}",
    "about.developer_name": "Sauransoft",
    "about.copyright": "© {year} {developer}. All rights reserved.",
    "about.whats_new_heading": "What's new in version {version}",
    "about.whats_new_accessible": "List of changes in this version",
    "about.whats_new_body": (
        "16.0.0\n"
        "• A built-in browser: the Browser button is next to Check and download. It has "
        "tabs, search, bookmarks and history.\n"
        "• The Download button at the bottom of the browser shows the video and audio "
        "found on the page.\n"
        "• Files from sites go straight to the queue of the program, those behind a "
        "login too.\n"
        "• The link field decides itself: videos and files are downloaded, an ordinary "
        "page opens in the browser.\n"
        "• The settings have a new Browser section: home page, search engine, passwords, "
        "clearing data."
    ),
    "about.third_party_heading": "Third-party components",
    "about.third_party_body": (
        "The interface is built with Qt and PySide6 (Qt for Python) under the LGPL-3.0 "
        "license. You may replace the Qt libraries in the program folder with your own "
        "version. Media is downloaded with yt-dlp, FFmpeg and Deno, files with curl_cffi. "
        "The license texts are in the licenses folder next to the program."
    ),
    "about.open_licenses": "Open the licenses folder",
    "about.licenses_missing_title": "Folder not found",
    "about.licenses_missing": (
        "The licenses folder was not found: {path}. Reinstall the program from the "
        "original archive."
    ),
    "about.close": "Close",
    # Download core and engines
    "core.component.bad_redirect": "Invalid redirect without a Location header.",
    "core.component.http_status": "The server returned HTTP code {status}.",
    "core.component.archive_too_large": "The archive exceeds the safe download size limit.",
    "core.component.too_many_redirects": "Too many redirects while downloading a component.",
    "core.component.member_too_large": "The file {name} exceeds the safe size limit.",
    "core.component.unpack_overflow": "The archive exceeded the size limit while unpacking.",
    "core.component.extracted_broken": "The extracted file {name} is damaged or empty.",
    "core.component.checksum_mismatch": (
        "The SHA-256 checksum of the {name} archive does not match the one built into the "
        "program: the archive was rejected."
    ),
    "core.component.install_failed": "Could not install {name}: {error}",
    "core.component.binaries_missing": (
        "ffmpeg.exe and ffprobe.exe were not found in the FFmpeg archive."
    ),
    "core.db.disk_full": (
        "The disk with the program's data is full. Free some space and try again."
    ),
    "core.db.locked": (
        "Another program is using the file with the history and settings. Close it and try again."
    ),
    "core.db.unavailable": "The file with the history and settings can't be used: {reason}.",
    "core.db.move_interrupted": (
        "The file is downloaded, but the program was closed before it reached its folder. Choose "
        "Move again or Save to another folder."
    ),
    "core.db.interrupted": (
        "Download interrupted: the program was closed or crashed. Choose “Download again” "
        "to continue where it stopped."
    ),
    "core.inspect.audio_format": "Audio {bitrate} ({ext})",
    "core.inspect.http_rejected": "The server rejected the inspection request (HTTP {status}).",
    "core.too_many_redirects": "Too many redirects.",
    "core.inspect.page_without_video": (
        "The link opens a web page, and no video was found on it. A direct link to the file is "
        "needed."
    ),
    "core.inspect.page_video_failed": (
        "The link opens a web page, and its video could not be reached: {reason}"
    ),
    "core.inspect.media_network_error": "Network error while analyzing the media link: {error}",
    "core.import.not_found": "File not found: {path}",
    "core.import.too_large": "The link list file is too large (maximum {max_mb} MB).",
    "core.cancelled_by_user": "Download cancelled by the user.",
    "core.progress.offline": (
        "Waiting for the internet. The download will go on by itself when it is back."
    ),
    "core.progress.inspecting": "[{index}/{count}] Inspecting the link...",
    "core.operation_cancelled": "Operation cancelled by the user.",
    "core.internal_error": "Internal error: {error_type}: {error}",
    "core.progress.error": "Error: {reason}",
    "core.part_kept": (
        "The downloaded part is kept for 7 days. Choose Download again to continue, or Use a new "
        "link if this link no longer works."
    ),
    "core.disk.full": "The disk is full.",
    "core.disk.insufficient": (
        "Not enough disk space: {free_mb} MB available, {required_mb} MB required."
    ),
    "core.guard.internal_blocked": (
        "Connection to the internal address {ip} (host {host}) was blocked. "
        "Downloads from such addresses are not allowed."
    ),
    "core.guard.resolve_failed": "Could not resolve the address of host {host}.",
    "core.guard.connect_failed": "Could not connect to {host}:{port}.",
    "core.guard.request_blocked": "Request blocked by the security policy: {error}",
    "core.guard.redirect_blocked": "Redirect blocked: {error}",
    "core.guard.unavailable": (
        "The yt-dlp network guard is unavailable (incompatible yt-dlp version). Media "
        "download was stopped for security reasons."
    ),
    "core.eta.hours": "{hours} h {minutes:02d} min",
    "core.eta.minutes": "{minutes} min {seconds:02d} s",
    "core.eta.seconds": "{seconds} s",
    "core.media.installing_components": "Installing verified FFmpeg/FFprobe components...",
    "core.media.internal_blocked": "A request to the internal network was blocked: {error}",
    "core.media.already_exists": "The file already exists (skipped)...",
    "core.media.untitled": "Media",
    "core.media.postprocessing": "Processing and merging (FFmpeg)...",
    "core.media.preparing": "[{index}/{count}] Preparing the media stream...",
    "core.media.nothing_downloaded": (
        "Nothing was downloaded: the source returned no available file (empty playlist, or "
        "all items were filtered out or unavailable)."
    ),
    "core.downloaded": "Downloaded: {name}",
    "core.media.processing_done": "Processing complete",
    "core.turbo.assembly_cancelled": "Merging cancelled by the user.",
    "core.turbo.size_mismatch": (
        "File integrity check failed: received {actual} bytes instead of {expected}."
    ),
    "core.turbo.short_file": (
        "The server announced {expected} bytes but sent only {actual}, twice. The file on the "
        "server is incomplete."
    ),
    "core.turbo.size_unknown": (
        "The server did not tell the size of the file, so the program cannot check that all of "
        "it has arrived."
    ),
    "core.turbo.checksum_mismatch": "The server checksum ({algo}) does not match.",
    "core.turbo.already_exists": "The file already exists (skipped): {name}",
    "core.turbo.mode_multi": "Turbo, {threads} threads",
    "core.turbo.mode_single": "Safe single-thread mode",
    "core.turbo.verifying": "Verifying integrity: {name}",
    "core.turbo.assembling": "Merging parts: {name}",
    "core.turbo.bad_redirect": "Invalid redirect without a Location header.",
    "core.turbo.http_error": "The server returned HTTP error {status}.",
    "core.turbo.page_instead": (
        "The server sent a web page instead of the file. The network may be asking you to sign "
        "in: open this site in a browser, then try again."
    ),
    "core.turbo.file_changed": (
        "The file on the server has changed, so the download started over."
    ),
    "core.turbo.moving": "Moving to the folder: {name}",
    "core.turbo.browser_failed": (
        "The browser did not get the whole file. Open the page in the browser and download the "
        "file again."
    ),
    "core.turbo.file_busy": "Another program is using {name}, trying to move it again.",
    "core.turbo.other_file": (
        "The new link leads to another file. The previous link was kept."
    ),
    "core.turbo.link_cannot_resume": (
        "The server of the new link can't continue a download where it stopped. The previous "
        "link was kept."
    ),
    "core.turbo.range_ignored": "The server ignored the Range header (returned 200 OK).",
    "core.turbo.range_overflow": "The server sent more bytes than the requested range.",
    "core.turbo.unexpected_status": "Unexpected HTTP response code {status}.",
    "core.turbo.oversized": (
        "The server sent more data than it announced ({total} bytes); the download was "
        "stopped."
    ),
    "core.turbo.requests_limited": "The server limited requests (HTTP {status}).",
    "core.turbo.download_error": "File download error: {error}",
    "core.component.downloading": "Downloading {name} {version} ({arch})...",
    "core.component.verifying": "Verifying the SHA-256 checksum of the {name} archive...",
    "core.component.unpacking": "Unpacking {name}...",
    "core.component.binary_missing": "The file {name} was not found in the archive.",
    "core.ytdlp.broken_copy": "The downloaded copy of yt-dlp is damaged or incomplete.",
    "core.ytdlp.bad_archive": "The yt-dlp archive has an invalid structure and was rejected.",
    "core.ytdlp.signature_failed": (
        "The yt-dlp digital signature did not verify: the files were rejected."
    ),
    "core.ytdlp.download_failed": "Could not download the yt-dlp update: {error}",
    "core.ytdlp.self_test_failed": (
        "The new yt-dlp version failed its self-test and was not installed: {reason}"
    ),
    "core.ytdlp.checking": "Looking for the latest yt-dlp version...",
    "core.ytdlp.downloading": "Downloading yt-dlp {version}...",
    "core.ytdlp.verifying": "Verifying the yt-dlp digital signature...",
    "core.ytdlp.unpacking": "Unpacking yt-dlp...",
    "core.ytdlp.self_testing": "Self-testing the new yt-dlp version...",
    "core.app_update.signature_failed": (
        "The update's signature did not verify with the Sauransoft key: the update was "
        "rejected."
    ),
    "core.app_update.bad_manifest": (
        "The update description is damaged or meant for another program."
    ),
    "core.app_update.not_configured": "The program update server is not connected yet.",
    "core.app_update.no_connection": (
        "The update server cannot be reached. Check your internet connection and try "
        "again."
    ),
    "core.app_update.download_failed": "Could not download the update: {error}",
    "core.app_update.checking": "Checking for a new version of UniLoad Pro...",
    "core.app_update.downloading": "Downloading UniLoad Pro {version}...",
    "core.app_update.verifying": "Verifying the installer's checksum...",
    "core.app_update.checksum_failed": (
        "The installer does not match the signed update description: the file was rejected."
    ),
    "core.app_update.windows_only": "Updates can only be installed on Windows.",
    "core.app_update.start_failed": "Could not start the installer: {error}",
    # Main window
    "main.url.placeholder": "Paste a link to a file, video or music and press Enter...",
    "main.url.accessible": "Quick link input for downloading",
    "main.url.description": (
        "Paste a link and press Enter. A video or a file can be downloaded, an ordinary page "
        "opens in the browser."
    ),
    "main.add": "Check and download",
    "main.add.accessible": "Check the link and start downloading",
    "main.add.tooltip": "Open the link check window (Ctrl+N)",
    "main.browser": "Browser",
    "main.browser.accessible": "Open the built-in browser. A link in the field is opened in it",
    "main.import": "Import (.txt)",
    "main.import.accessible": "Import a list of links from a text file",
    "main.import.tooltip": "Import a link list (Ctrl+O)",
    "main.pause": "Pause",
    "main.resume": "Resume",
    "main.pause.accessible": "Pause or resume the active download",
    "main.pause.tooltip": "Pause / Resume (Space in the table)",
    "main.cancel": "Cancel",
    "main.cancel.accessible": "Cancel the current download and delete temporary files",
    "main.restart": "Start over",
    "main.restart.accessible": "Restart the current download from the beginning",
    "main.clear": "Clear",
    "main.clear.accessible": "Clear finished and failed entries from the history",
    "main.update.available": "A new version of UniLoad Pro is available: {version}.",
    "main.update.now": "Update…",
    "main.update.later": "Later",
    "main.status.ready": "Ready",
    "main.status.disk_free": "Free: {free}  |  ",
    "main.busy_title": "Download in progress",
    "main.link.checking": "Checking the link...",
    "main.starting": "Starting download...",
    "main.moving": "Moving the finished file...",
    "main.save_elsewhere_title": "Where to save {name}",
    "main.import.pick_title": "Choose a file with a list of links",
    "main.import.filter": "Text files (*.txt)",
    "main.import.error_title": "Import error",
    "main.import.empty_title": "Empty list",
    "main.import.empty_text": "No links were found in the selected file.",
    "main.import.repeated": "Repeated links left out: {count}",
    "main.import.ignored": "Lines without a link: {count}",
    "main.import.nothing_new_title": "No new links",
    "main.import.cut_title": "Not all links were added",
    "main.import.cut_text": (
        "The program takes the first {limit} links of a file. Not added: {count}. Save the "
        "other links to another file and add it separately."
    ),
    "main.queue.added": "Added to the queue. Waiting: {count}",
    "main.queue.starting": "Starting the queue, links: {count}...",
    "main.sorted": "Sorting: {order}",
    "main.continue.title": "Unfinished downloads",
    "main.continue.text": "Continue downloading, links: {count}?",
    "main.continue.later": "Links waiting: {count}. To start them, press Resume.",
    "main.cancel_waiting.title": "Cancel all waiting downloads?",
    "main.cancel_waiting.text": (
        "The waiting downloads will not start, links: {count}. They stay in the list as "
        "cancelled. The current download goes on."
    ),
    "main.cancel_waiting.yes": "Cancel waiting",
    "main.cancel_waiting.keep": "Keep in the queue",
    "main.cancel_waiting.done": "Waiting downloads cancelled: {count}",
    "main.paused_snapshot": "Download paused",
    "main.resuming_snapshot": "Resuming download...",
    "main.paused": "Download paused",
    "main.resumed": "Download resumed",
    "main.cancelling": "Stopping and removing temporary files...",
    "main.restarting": "Restarting the download from the beginning...",
    "main.done": "Done: {name}",
    "main.cancelled": "Download cancelled",
    "main.failed": "Download error: {reason}",
    "main.unknown": "unknown",
    "main.queue.report": (
        "Total links: {total}\nDownloaded: {success}\nSkipped: {skipped}\nErrors: {failed}"
    ),
    "main.queue.cancelled": "Cancelled: {count}",
    "main.queue.with_errors": "Queue finished with issues",
    "main.queue.done": "Queue finished",
    "main.queue.held": "The queue has stopped",
    "main.worker_failed_title": "Download failed",
    "main.folder_opened": "Folder opened: {path}",
    "main.folder_missing_title": "Folder not found",
    "main.folder_missing_text": (
        "The folder was moved or deleted, or its disk is not connecte"
        "d:\n{path}"
    ),
    "main.file_missing_title": "File not found",
    "main.file_missing_text": "The file was moved or deleted from the disk:\n{path}",
    "main.no_file": "Nothing to open: the file of this row is not downloaded",
    "main.risky_title": "Open this file?",
    "main.risky_text": (
        "“{name}” was downloaded from the internet ({source}). Files of this type can run "
        "programs and change Windows settings.\n\nOpen it only if you trust the source."
    ),
    "main.unknown_source": "unknown source",
    "main.file_opened": "File opened: {name}",
    "main.sha_copied": "The SHA-256 checksum was copied to the clipboard.",
    "main.url_copied": "The link was copied to the clipboard.",
    "main.delete_title": "Remove from list",
    "main.delete_text": (
        "Remove the entry “{name}” from the history?\nThe downloaded file stays on the "
        "disk."
    ),
    "main.deleted": "Entry removed from the history (the file on the disk was kept).",
    "main.delete_text_saved": (
        "Remove the entry “{name}” from the history?\nThe downloaded data is deleted with it: "
        "{size}. You won't be able to continue this download."
    ),
    "main.deleted_saved": "The entry and the downloaded data were deleted.",
    "main.clear_title": "Clear history",
    "main.clear_text": (
        "Remove finished and failed entries from the list?\nDownloaded files stay in their "
        "folders."
    ),
    "main.clear_text_saved": (
        "Remove finished and failed entries from the list?\nDownloaded files stay in their "
        "folders. Unfinished downloads are removed with their downloaded parts: {size}."
    ),
    "main.cleared": "History entries cleared: {count}",
    "main.close_busy_yes": "Stop and exit",
    "main.close_busy_text": (
        "A file is still being downloaded. If you exit, the downloaded part and the queue are "
        "kept. At the next start the program will ask whether to go on."
    ),
    "main.closing": "Finishing the active download...",
    "main.start_failed": (
        "The program can't open its history and settings, so it did not start.\n\n{reason}"
    ),
    "main.data_folder_failed": "The program has no access to its data folder: {path}",
    "main.history_failed_title": "The history was not changed",
    "main.crash_title": "Unexpected error",
    "main.crash_text": (
        "{error}\n\nThe details were written to the program log. If the error repeats, "
        "restart UniLoad Pro."
    ),
    "main.already_running": (
        "UniLoad Pro is already running. Switch to the open program window."
    ),
    "main.status.tools": "FFmpeg: {ffmpeg} · Deno: {deno} ({arch})",
    "main.status.tool_ready": "installed",
    "main.status.tool_missing": "missing",
    "main.status.tool_on_demand": "downloads with the first media download",
    "main.cancel_confirm_title": "Cancel this download?",
    "main.cancel_confirm_text": (
        "{size} is already downloaded. Cancelling deletes the downloaded part, and the "
        "download can't be resumed."
    ),
    "main.cancel_confirm_yes": "Cancel and delete",
    "main.restart_confirm_title": "Start this download over?",
    "main.restart_confirm_text": (
        "{size} is already downloaded. The downloaded part is deleted and the download "
        "starts from the beginning."
    ),
    "main.restart_confirm_yes": "Start over",
    "main.confirm_keep": "Keep downloading",
    # Units
    "unit.speed.mb": "{value} MB/s",
    "unit.speed.kb": "{value} KB/s",
    "unit.speed.b": "{value} B/s",
    "unit.unknown": "Unknown",
    "unit.b": "{value} B",
    "unit.kb": "{value} KB",
    "unit.mb": "{value} MB",
    "unit.gb": "{value} GB",
    # Task statuses
    "status.pending": "Waiting",
    "status.inspecting": "Checking",
    "status.downloading": "Downloading",
    "status.paused": "Paused",
    "status.assembling": "Merging",
    "status.completed": "Done",
    "status.skipped": "Skipped",
    "status.cancelled": "Cancelled",
    "status.failed": "Error",
    # Navigation tree
    "tree.all": "All downloads",
    "tree.active": "Active",
    "tree.completed": "Completed",
    "tree.errors": "With errors",
    "tree.video": "Video",
    "tree.audio": "Music",
    "tree.files": "Files and archives",
    "tree.accessible": "Navigation by download categories and folders",
    "tree.description": (
        "Choose a download category or a save folder. Double-click a folder to open it in "
        "File Explorer."
    ),
    "tree.overview": "Overview",
    "tree.folders": "Download folders",
    "tree.folder_tooltip": "Save folder: {path}",
    "tree.open_folder": "Open folder in File Explorer",
    # Background workers
    "worker.inspect_failed": "Link check error: {error}",
    "worker.download_failed": "Download failure: {error}",
    # Downloads table
    "table.col.name": "File name",
    "table.col.status": "Status",
    "table.col.progress": "Progress",
    "table.col.size": "Size",
    "table.col.speed": "Speed / Remaining",
    "table.col.source": "Source",
    "table.sort.added": "in the order of adding, newest first",
    "table.sort.ascending": "ascending",
    "table.sort.descending": "descending",
    "table.accessible": "Download list",
    "table.description": (
        "Table of active and finished files. Enter opens a file, Space pauses, Shift+F10 "
        "opens the context menu."
    ),
    "table.threads_short": " ({threads} thr.)",
    "table.offline": "Waiting for the internet",
    "table.paused": "Paused",
    "table.assembling": "Merging / SHA-256",
    "table.empty.all": (
        "Your downloads will appear here. Paste a link in the field above and press "
        "Enter."
    ),
    "table.empty.filter": "There are no downloads in this section.",
    "table.menu.open": "Open file",
    "table.menu.reveal": "Show in File Explorer",
    "table.menu.retry": "Download again",
    "table.menu.move_again": "Move again",
    "table.menu.save_elsewhere": "Save to another folder…",
    "table.menu.new_link": "Use a new link…",
    "table.menu.copy_sha": "Copy SHA-256",
    "table.menu.copy_url": "Copy link",
    "table.menu.delete": "Remove from list",
    # Details panel
    "details.progress.accessible": "Progress of the current or selected download",
    "details.ready_paste": "Ready — paste a link above to download",
    "details.more": "Details",
    "details.less": "Hide details",
    "details.toggle.accessible": "Show or hide download details",
    "details.engine": "Engine and status:",
    "details.size_source": "Size and source:",
    "details.path": "Path on disk:",
    "details.open_folder": "Open folder",
    "details.copy_sha": "Copy SHA-256",
    "details.url_event": "Link / Event:",
    "details.ready_select": "Ready — select a task or paste a link",
    "details.engine.turbo": "Turbo (curl_cffi)",
    "details.engine.media": "Media (yt-dlp)",
    "details.path_pending": "In progress / not set",
    "details.sha_later": "Will be calculated after completion",
    "details.threads": " | {threads} thr.",
    "details.verifying": "Verifying integrity...",
    "details.preparing": "Preparing the file...",
    "details.sha_computing": "Calculated after completion",
    # New link for an unfinished download
    "new_link.title": "New link",
    "new_link.file": "File: {name}",
    "new_link.text": (
        "{downloaded} of {total} downloaded. Paste a new link to the same file. The program "
        "checks it and continues where it stopped."
    ),
    "new_link.label": "&New link:",
    "new_link.continue": "Continue download",
    # New download window
    "add.quality.best": "Best",
    "add.window_title": "New download — UniLoad Pro",
    "add.title": "New download",
    "add.subtitle": (
        "Paste a link to a file or video. The program checks the server, determines the "
        "save folder and shows the available quality options."
    ),
    "add.url_label": "Download link:",
    "add.url_accessible": "Download link",
    "add.inspect": "Check",
    "add.inspect_accessible": "Check the link on the server",
    "add.badge_ready": "Ready to check",
    "add.press_inspect": "Press “Check” or Enter to check the server.",
    "add.name": "Name: {name}",
    "add.size": "Size: {size}",
    "add.folder": "Folder: {folder}",
    "add.mode_pending": "Mode: determined after the check",
    "add.type": "Download type:",
    "add.video": "Video",
    "add.audio": "Audio",
    "add.quality": "Quality from the server:",
    "add.quality_accessible": "Choose video or audio quality",
    "add.start": "Start download",
    "add.enter_url": "Enter a link to check.",
    "add.badge_inspecting": "Checking",
    "add.contacting": "Contacting the server and analyzing formats...",
    "add.playlist": "{name} (playlist: {count})",
    "add.badge_media": "Media engine",
    "add.media_recognized": "Media recognized. Choose the format and quality.",
    "add.size_depends": "depends on quality",
    "add.media_engine_note": (
        "Engine: yt-dlp + FFmpeg (TLS verification on, files are sorted into the Video and "
        "Music folders)."
    ),
    "add.badge_single": "1 thread",
    "add.mode_single": (
        "Safe single-thread mode (small file, site restriction, or a server without Range "
        "support)."
    ),
    "add.badge_turbo": "Turbo, {threads} threads",
    "add.mode_turbo": (
        "Turbo mode, {threads} threads, with adaptive protection against blocking."
    ),
    "add.server_hash": " | Server hash: {algo}",
    "add.auto_sha": " | SHA-256 calculated automatically",
    "add.file_ready": "The file was checked and is ready for a safe download.",
    "add.badge_failed": "Check failed",
    "add.best_auto": "Best (automatic)",
    # Components window
    "components.title": "Components",
    "components.intro": (
        "The components the program uses to download and process video and music. Every "
        "download is verified: yt-dlp against its developers' digital signature, FFmpeg "
        "and Deno against a checksum built into the program. Changes take effect "
        "immediately; a yt-dlp update takes effect after a restart."
    ),
    "components.ytdlp.name": "yt-dlp — downloads from video sites",
    "components.ffmpeg.name": "FFmpeg — merging and converting",
    "components.deno.name": "Deno — YouTube checks",
    "components.version_bundled": "Version {version} (built into the program)",
    "components.version_updated": "Version {version} (update)",
    "components.pending_restart": (
        "Version {version} is installed and will be used after a restart."
    ),
    "components.pending_bundled": "The built-in version will be used after a restart.",
    "components.managed": "Installed by the program, version {version}",
    "components.found": "Found: {path}",
    "components.missing.ffmpeg": (
        "Not installed — downloaded automatically with the first video download."
    ),
    "components.missing.deno": "Not found — some YouTube videos may fail to download.",
    "components.check_update": "Check for updates",
    "components.reset": "Return to the built-in version",
    "components.reinstall": "Reinstall",
    "components.install": "Install",
    "components.progress_accessible": "Progress",
    "task.cancelling": "Cancelling…",
    "task.cancelled": "Cancelled. Nothing was installed; the previous version is still in place.",
    "components.working": "Please wait…",
    "components.busy_text": (
        "Components can be updated once the current download finishes or after you cancel "
        "it."
    ),
    "components.up_to_date": "The latest yt-dlp version is installed ({version}).",
    "components.updated": "yt-dlp {version} was verified and installed.",
    "components.updated_restart_text": (
        "yt-dlp {version} was verified and installed. It will be used after a restart. "
        "Restart UniLoad Pro now?"
    ),
    "components.reset_restart_text": (
        "The built-in yt-dlp version will be used after a restart. Restart UniLoad Pro now?"
    ),
    "components.reinstalled": "{name} reinstalled: version {version}, checksum verified.",
    "components.error_title": "Could not complete",
    "components.failed_update_title": "yt-dlp update switched off",
    "components.failed_update_text": (
        "The yt-dlp {version} update did not start, so the program returned to the "
        "built-in version. You can update again in Tools → Components."
    ),
    # Help window
    "help.title": "Help — UniLoad Pro",
    "help.search.label": "&Search Help:",
    "help.search.placeholder": "For example: threads, playlist, folder",
    "help.search.accessible": "Search Help",
    "help.topics.accessible": "Help topics",
    "help.content.accessible": "Help topic text",
    "help.no_results": "Nothing found. Try another word.",
    "help.missing": "The Help files were not found. Reinstall UniLoad Pro.",
    # Program update window
    "app_update.title": "Update UniLoad Pro",
    "app_update.current": "Installed version: {version}",
    "app_update.intro": (
        "The program checks that the update is signed by Sauransoft and that the installer "
        "matches the signed description. Only then is the installer started."
    ),
    "app_update.check": "Check for updates",
    "app_update.install": "Download and install",
    "app_update.notes_accessible": "What is new in the available version",
    "app_update.up_to_date": "You have the latest version ({version}).",
    "app_update.available": "Version {version} is available ({size} MB).",
    "app_update.confirm": (
        "The UniLoad Pro {version} installer has been verified. To install it, the program "
        "will close and open again after the installation. Install now?"
    ),
    "app_update.ready_later": (
        "The installer has been downloaded and verified. You can install it later from "
        "this window."
    ),
    "app_update.busy_text": (
        "The program can be updated once the current download finishes or after you cancel "
        "it."
    ),
    # Browser
    "browser.name": "Browser",
    "browser.back": "Back",
    "browser.forward": "Forward",
    "browser.reload": "Reload",
    "browser.stop": "Stop",
    "browser.home": "Home",
    "browser.address": "Address or search",
    "browser.address.description": "Type a site address or words to search for and press Enter",
    "browser.tabs": "Tabs",
    "browser.new_tab": "New tab",
    "browser.page": "Page",
    "browser.loading": "The page is loading",
    "browser.load_failed": "The page did not open: {host}",
    "browser.certificate": "The site {host} is blocked: its certificate is not valid",
    "browser.popup_refused": (
        "The site tried to open a new window by itself, and the browser did not open it"
    ),
    "browser.zoom": "Zoom {percent}%",
    "browser.find": "Find in page",
    "browser.find.next": "Next",
    "browser.find.previous": "Previous",
    "browser.find.close": "Close search",
    "browser.find.result": "Match {number} of {count}",
    "browser.find.nothing": "Nothing found",
    "browser.permission": "The site {host} asks for access: {device}. Allow it?",
    "browser.device.microphone": "microphone",
    "browser.device.camera": "camera",
    "browser.device.location": "location",
    "browser.device.clipboard": "reading the clipboard",
    "browser.device.downloads": "downloading several files",
    "browser.page_crashed": "The page has stopped working. Open it again?",
    "browser.engine_crashed": (
        "The browser has stopped working and its window was closed. Open the browser "
        "again."
    ),
    "browser.no_engine": (
        "The browser did not start. Check that the Windows component “Microsoft Edge "
        "WebView2” is installed."
    ),
    "browser.download": "Download",
    "browser.download.found": "Download, found: {count}",
    "browser.download.accessible": "Show the video and audio found on the page",
    "browser.download.added": "Added to the downloads",
    "browser.menu": "Menu",
    "browser.bookmark.add": "Add bookmark",
    "browser.bookmark.remove": "Remove bookmark",
    "browser.bookmark.added": "Bookmark added",
    "browser.bookmark.removed": "Bookmark removed",
    "browser.bookmark.failed": "The bookmarks were not changed: the file is not available",
    "browser.bookmarks": "Bookmarks",
    "browser.history": "History",
    "browser.settings": "Browser settings",
    "browser.help": "Help",
    "browser.places.search": "Search titles and addresses",
    "browser.places.empty": "Nothing found",
    "browser.places.open": "Open",
    "browser.places.delete": "Delete",
    "browser.places.deleted": "Deleted",
    "browser.places.delete_all": "Delete all",
    "browser.places.delete_all.question": (
        "Delete the whole history of visited pages? The bookmarks stay."
    ),
    "browser.places.not_deleted": "It could not be deleted: the file is not available. Try again.",
    "browser.clear.title": "Clear browser data",
    "browser.clear.label": "What to delete:",
    "browser.clear.history": "&History of visited pages",
    "browser.clear.sites": "&Cookies and site data, logins included",
    "browser.clear.passwords": "Saved &passwords and form data",
    "browser.clear.cache": "&Temporary files of pages",
    "browser.clear.hint": (
        "Without the cookies you have to sign in again, and waiting downloads lose their "
        "login. Bookmarks and downloaded files are not deleted."
    ),
    "browser.clear.button": "Delete",
    "browser.clear.working": "Deleting the data",
    "browser.clear.done": "The browser data has been deleted.",
    "browser.clear.failed": "Some data could not be deleted. Close the browser and try again.",
    "browser.account_warning": (
        "You are signing in to a Google account. After that YouTube videos are "
        "downloaded in the name of this account, and YouTube may restrict or block it. "
        "Public videos can be downloaded without signing in. You can stop sharing the "
        "login with downloads in the browser settings."
    ),
    "browser.setup.title": "Component for the browser",
    "browser.setup.text": (
        "The browser needs the Windows component “Microsoft Edge WebView2”, and this "
        "computer does not have it. The program downloads the installer from the "
        "Microsoft site (about 2 MB) and checks its signature. The installer then "
        "downloads the component itself."
    ),
    "browser.setup.install": "Download and install",
    "browser.setup.downloading": "Downloading the Microsoft installer",
    "browser.setup.verifying": "Checking the signature of Microsoft",
    "browser.setup.installing": "Installing the component, this may take a few minutes",
    "browser.setup.bad_signature": (
        "The file has no valid signature of Microsoft. It was deleted, and nothing was "
        "installed."
    ),
    "browser.setup.download_failed": "The installer was not downloaded: {error}",
    "browser.setup.failed": "The component was not installed: {error}",
    "browser.found.title": "Found on the page",
    "browser.found.label": "What to download",
    "browser.media.nameless": "Video without a title",
    "browser.media.kind.page": "video of the page",
    "browser.media.kind.page_audio": "audio of the page",
    "browser.media.kind.hls": "{container} stream",
    "browser.media.kind.dash": "{container} stream",
    "browser.media.kind.video": "{container} video",
    "browser.media.kind.audio": "{container} audio",
    "browser.media.size_about": "about {size}",
    "browser.media.size_unknown": "size unknown",
}

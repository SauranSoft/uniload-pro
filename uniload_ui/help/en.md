# UniLoad Pro Help

## Getting started
<!-- id: start -->

UniLoad Pro downloads files, video and music. It has two engines:

- **Turbo** — for ordinary files: programs, archives, disk images, documents. The file is split into parts, and the parts are downloaded at the same time over several connections (threads).
- **Media** — for video sites: YouTube, VK, RuTube, TikTok and others. It runs on yt-dlp and FFmpeg.

The engine is chosen automatically from the link. You do not need to pick it.

**Download a file in three steps:**

1. Copy the link in your browser.
2. Paste it into the link field at the top of the window (Ctrl+L) and press Enter.
3. The program checks the link. For a video or a file it opens the New download window; an ordinary page opens in the [built-in browser](#browser). For a video, choose the type and quality, then select Start download.

Progress is shown in the table and on the panel below it. Press Enter or double-click to open a finished file.

Press F1 in any window of the program to open Help at the topic for that window.

## New download
<!-- id: add -->

The New download window opens from the Check and download button, from Enter in the link field, or with Ctrl+N.

1. Paste the link and select Check or press Enter. You can leave out `https://`. Enter in the link field only checks the link; it does not start the download.
2. The program contacts the server and shows the file name, size, destination folder and download mode.
3. Select Start download.

If you change the link, the previous result disappears: check the new link again.

**An ordinary file.** The program tells you how many threads it will use. Single-thread mode turns on by itself when:

- the file is smaller than 8 MB;
- the server cannot send the file in parts;
- it is a file-sharing service that damages files downloaded over several connections: Google Drive, Mega, Yandex Disk, Cloud Mail.ru.

If the server publishes a checksum for the file, the program compares the download with it. The program also computes SHA-256 for every file.

**Video and music.** Choose the download type:

- Video — video with sound, saved as MP4;
- Audio — sound only: MP3 at 320 or 192 kbit/s, or uncompressed WAV, as chosen in the quality list.

For a video, the Quality from the server list shows the sizes the site offers. The size of a vertical video is its width. Best picks the best available one. If the folder already has the video in another quality, the new one is saved next to it with the size in its name: `Clip [id] 480p.mp4`. If the link points to a playlist, the number of videos is shown next to the title: all of them will be downloaded. Private and removed videos are skipped and listed with the reasons at the end. The list stays in the download details. If the site stops answering, the playlist stops; Download again continues it.

Live streams are not recorded. Try again when the stream is over and the site has saved it.

**Web page.** If a link in the main window leads to an ordinary page, the [built-in browser](#browser) opens. The New download window says that the page has no video and saves nothing.

The first video download may take longer than usual: the program downloads FFmpeg once and checks its checksum. See [Components](#components).

## Browser
<!-- id: browser -->

The browser is for files and videos that have no direct link or need you to sign in to a site. The Browser button of the main window opens it. If the link field holds an address, that address opens.

Type a site address or words to search for into the Address or search field and press Enter.

**Files.** Press the download button of the site. The file goes to the common list of UniLoad Pro; the browser has no list of its own. Some files can be received only by the browser itself. Even then you may close the tab and the browser window: the download goes on while the program is open.

**Video and audio.** Start playing. When the program finds a recording, the Download button at the bottom of the window becomes available and shows how many were found. Press it, choose the recording and, if there is a choice, the quality. Not everything is found: films with copy protection cannot be downloaded.

**Signing in.** Sign in to a site as usual. Downloads get this login, but only for their own site. Google sometimes refuses to sign you in from built-in browsers, and there is no way around it. After you sign in to a Google account, YouTube videos are downloaded in its name, and YouTube may restrict the account.

**Bookmarks and history.** Open them from the browser menu. In the list Enter opens a page and Delete removes an entry. The history is kept for 90 days.

**Safety.** A site with a wrong certificate does not open. The browser asks every time before a site may use the microphone, the camera or your location.

| Keys | Action |
|---|---|
| F6 | Move between the page, the Download button and the address field |
| Ctrl+L | Address field |
| Ctrl+T, Ctrl+W | New tab, close the tab |
| Ctrl+Tab, Ctrl+Shift+Tab | Next, previous tab |
| Alt+Left, Alt+Right | Back, forward |
| Alt+Home | Home page |
| F5 | Reload the page |
| Ctrl+F, F3 | Find in the page, next match |
| Ctrl+D | Add or remove a bookmark |
| Ctrl+Shift+O | Bookmarks |
| Ctrl+H | History |
| Ctrl+Plus, Ctrl+Minus, Ctrl+0 | Zoom |
| F11 | Full screen |

The browser runs on the Windows component Microsoft Edge WebView2. If it is missing, the program offers to install it from the Microsoft site.

## List of links
<!-- id: import -->

To download many files in a row, put the links into a text file and choose File → Import link list… (Ctrl+O), or select the Import (.txt) button.

The file must have:

- one link per line (empty lines, and lines that start with `#`, are skipped, so you can keep notes);
- UTF-8 (Notepad's default), UTF-16 or Windows-1251 encoding;
- no more than 5,000 links and 5 MB. If there are more links, the program tells how many were left out.

Lines without a link are skipped, and a link inside a line of text is found. Repeated links and links that already wait in the queue are not added again. The program tells how many lines it has skipped when the list starts.

All links appear in the table at once as Waiting and are downloaded one after another. If another download is running, the list waits behind it. At the end the program shows a report: how many were downloaded, how many were skipped (they were already on disk), and how many failed.

## Managing downloads
<!-- id: manage -->

The buttons under the link field and the Download menu act on the current download:

- **Pause / Resume** — stop the download without losing what has been downloaded, and continue from the same place. Space does the same in the table.
- **Cancel** — stop the current download and delete its temporary files. The queue goes on.
- **Start over** — delete what has been downloaded and start the current download from the beginning.
- **Clear** — remove finished, cancelled and failed entries from the list. The queue stays. Downloaded files stay on disk; the parts of unfinished downloads are deleted, and the program first tells their size.

If 50 MB or more has been downloaded, the program asks before Cancel and Start over. Keep downloading is the default button, so Enter and Esc delete nothing.

**The queue.** Files are downloaded one at a time. You can add a link or a list at any moment; it goes to the end of the queue. Download again also puts an entry into the queue while a download is running. Remove from list (Delete) takes out a single Waiting entry. Download → Cancel all waiting… stops everything that has not started, and the current file is downloaded to the end. Pause holds the queue too.

If the download folder is unavailable or the disk is full, the queue stops and the program tells why. The links stay in the list: connect the drive or free some space, then press Resume.

While a file is being downloaded, the computer does not go to sleep by itself. During a pause and after the end of the queue the usual Windows settings apply. The screen turns off as always.

The queue is kept when you exit and after a crash. At the next start the program asks whether to continue and tells the number of links. If you answer No, all links, including the interrupted ones, stay in the table and the Resume button starts them later.

**Was a download interrupted** by a lost connection, a refusal by the server or closing the program? Nothing that was downloaded is lost: see [If a download was interrupted](#resume).

**Commands for an entry** are in the Download menu and in the context menu (right-click, Shift+F10 or the Menu key):

- Open file (Enter);
- Show in File Explorer;
- Download again — download the file once more, or continue an interrupted download. If the file is downloaded but did not reach its folder, the command is called Move again;
- Use a new link… — continue an interrupted download from another link;
- Save to another folder… — choose a folder for a file that is downloaded but was not moved;
- Copy SHA-256 — the checksum to verify the file;
- Copy link;
- Remove from list (Delete) — the entry leaves the history; the file stays on disk. An unfinished download is removed together with its downloaded parts.

Use a new link… and Save to another folder… are unavailable while another download is running.

On temporary server errors the program retries up to 5 times with pauses. If the server asks to reduce the load (errors 429 and 503), the program lowers the number of threads by itself.

## If a download was interrupted
<!-- id: resume -->

**No internet.** The program shows Waiting for the internet and waits as long as it takes. When the connection is back, the download goes on by itself; a video and a list of links wait in the same way. If there is internet but the site does not answer, the program reports the error and goes on with the next link of the list.

A lost connection, a refusal by the server, a shutdown or closing the program does not erase what has been downloaded. The program keeps the parts of the file for 7 days, or longer while the entry waits in the queue.

**Continue the download.** After an exit or a crash the program itself offers to continue at the next start. Otherwise select the entry in the table and choose Download → Download again. The program asks the server whether it is still the same file and continues from where it stopped. If the file was replaced on the server in the meantime, the program says so and downloads the new one from the beginning: parts of two versions are never mixed.

**The link no longer works.** File hosts often give a link for a few hours only. Get a new link to the same file on the site, select the interrupted download in the table and choose Download → Use a new link…. The program compares the size and samples of the downloaded data with the file behind the new link. If another file is there, the earlier download stays as it was.

**The file is downloaded but was not moved to its folder.** This happens if the disk is disconnected or full, or if an antivirus keeps the file open for long. The file is already on the computer and checked, so there is no need to download it again:

- Move again puts it into its usual folder;
- Save to another folder… asks where to put it.

The finished file waits until you move it or remove the entry.

If you remove an entry with an unfinished download from the table, the downloaded data is deleted with it. The program warns you first and tells the size.

After a sudden power failure the latest data may not have reached the disk. The program notices that and downloads it again, up to 8 MB per thread.

## Main window
<!-- id: window -->

**On the left is navigation.** The Overview section filters the table:

- All downloads;
- Active;
- Completed;
- With errors;
- Video, Music, Files and archives.

The Download folders section shows where files are saved. Double-click a folder to open it in File Explorer.

**In the centre is the downloads table.** Its columns are: file name, status, progress, size, speed and time left, and source. Statuses:

| Status | Meaning |
|---|---|
| Waiting | The download is queued |
| Checking | The program is contacting the server |
| Downloading | The file is being downloaded |
| Paused | The download is paused |
| Merging | Parts are being joined and SHA-256 computed |
| Done | The file is downloaded and verified |
| Skipped | This file is already on disk |
| Cancelled | The download was cancelled |
| Error | The download failed; the reason is on the details panel |

**Sorting.** Click a column header: the first click sorts in ascending order, the second in descending order, the third brings back the order of adding. View → Sort does the same from the keyboard. A screen reader names the column and the order. The list cannot be sorted by speed.

You can read the list in peace during a download: when it ends, the focus and the selected row stay where they are. If the focus was on Pause, Cancel or Start over, it moves to the link field, because these buttons are switched off then. While files are left in the queue, the focus stays on the buttons.

The program remembers the size and the place of the window. Its taskbar button shows the progress and flashes when everything is done and you are in another program.

**At the bottom is the details panel** for the selected or current download. Details (Ctrl+I) shows the engine, size, path on disk, link and SHA-256.

**The status bar** shows free disk space and the state of the FFmpeg and Deno components.

## Where files are saved
<!-- id: files -->

By default:

- video goes to the Windows Videos folder;
- music goes to the Windows Music folder;
- other files go to Downloads\UniLoad.

Inside these folders, files are sorted into per-site subfolders, for example `Videos\youtube.com`. You can change the folders in Settings: see [Settings: folders](#settings-folders).

**Files with the same name are not overwritten.** If a file with the same name and the same size already exists, the download is skipped. If the file is different, a number is added to the new file's name: `file (1).zip`.

**Protection from dangerous files.** Downloaded files get the Windows "from the internet" mark, so Windows SmartScreen checks them when they are run. UniLoad Pro also asks for confirmation before it opens a file that can run a program or change Windows settings: programs, scripts, disk images, shortcuts, documents with macros. The list also has every file type that Outlook blocks.

**Checksum.** SHA-256 is computed for every downloaded file. Copy it and compare it with the checksum on the file author's site: if they match, the file has not been altered.

## Settings: language
<!-- id: settings-language -->

Tools → Settings… → Language (Ctrl+,). The interface is available in Kazakh, Russian and English.

On first launch UniLoad Pro uses the Windows language. If Windows uses another language, English is used. A new language takes effect after a restart: the program offers to restart by itself.

## Settings: appearance
<!-- id: settings-appearance -->

Tools → Settings… → Appearance. Themes:

- **Same as Windows** (default) — light or dark, the same as Windows apps. The mode is set in Windows: Settings → Personalization → Colors. If you switch it there, the program switches straight away.
- **Dark**.
- **Light**.

The theme changes immediately, without a restart.

## Settings: downloads
<!-- id: settings-downloads -->

Tools → Settings… → Downloads. Here you set the number of threads per file: from 1 to 32, 8 by default. Default returns it to 8.

- More threads speed up downloads from fast servers.
- A file is split into parts of at least 8 MB, so small files get fewer threads: a 20 MB file downloads over 2 threads, a file under 8 MB over one.
- Above 16 threads, some servers treat the download as an attack and block it for a while. If downloads start breaking off, lower the number of threads.
- For video sites the program uses no more than 16 threads.
- Google Drive, Mega, Yandex Disk and Cloud Mail.ru always download over a single thread.

Settings can be changed during a download too. The new number of threads counts from the next file.

## Settings: folders
<!-- id: settings-folders -->

Tools → Settings… → Folders. You can set separate folders for video, music and other files.

- Browse… — choose a folder;
- Default — return to the standard folder.

The program does not let you choose:

- a Windows system folder;
- the folder where UniLoad Pro keeps its own data;
- a folder on a drive that is disconnected or write-protected.

A new folder counts from the next file. The current file goes to the previous one.

If the drive with the chosen folder is disconnected (an external drive, for example), the program tells you at its start and when a download starts. Connect the drive or choose another folder.

## Settings: browser
<!-- id: settings-browser -->

Tools → Settings… → Browser, or Menu → Browser settings in the [browser](#browser) itself.

- **Home page.** A new tab opens it. If the field is empty, the first page of the search engine opens.
- **Search engine.** DuckDuckGo, Google, Bing or Yandex.
- **Share the site login with downloads.** A download gets the cookies of its site. Without this the browser itself gets files that need a login, and videos may fail.
- **Offer to save passwords.** Off by default.
- **Clear browser data…** Deletes the history of visited pages, the cookies together with the logins, saved passwords and temporary files: select what you want. Bookmarks and downloaded files stay.

## Settings: updates
<!-- id: settings-updates -->

Tools → Settings… → Updates. While Check for updates at startup is selected, the program contacts the UniLoad Pro releases page on GitHub at most once a day.

If there is a new version, a strip with the Update… and Later buttons appears below the buttons of the main window, and a screen reader speaks it. The focus stays where it is. Nothing is downloaded or installed without your consent. For the installation itself see [Installation and updates](#updates).

## Components
<!-- id: components -->

Tools → Components… shows the three components that video and music downloads need:

- **yt-dlp** — downloads from video sites;
- **FFmpeg** — merges video with sound and converts formats;
- **Deno** — runs YouTube's checks.

The window does not open while a download is running.

**Updating yt-dlp.** Video sites often change, and yt-dlp is updated to keep up with them. If videos stop downloading, select Check for updates. Before installing, the program:

1. verifies the yt-dlp developers' digital signature with a key built into UniLoad Pro;
2. checks the checksum of the downloaded archive;
3. tests the new version in a separate process.

If any check fails, the update is not installed. The new version is used after a restart.

If the updated yt-dlp fails to start, the program returns to the built-in version by itself and tells you. Return to the built-in version does the same by hand.

**FFmpeg and Deno.** Reinstall (or Install) downloads a verified version whose checksum is built into the program. The working copy is replaced only after a successful check, so a failed attempt breaks nothing.

**Cancelling.** A progress bar and a Cancel button are shown during the download. If you cancel, the previous version stays in place. Once files are being installed, cancelling is no longer possible.

FFmpeg is downloaded automatically with the first video download. Without Deno some YouTube videos may fail to download: if the status bar says that Deno is missing, select Install.

## Security and home network
<!-- id: security -->

UniLoad Pro protects your computer and your home network:

- **Certificate checks.** Every HTTPS connection is verified; the check cannot be turned off.
- **Home network protection.** The program does not open links to addresses inside your network: a router, a network storage device, 192.168.x.x, localhost. This stops websites from using the downloader to reach your devices. The protection also covers redirects and video sites.
- **Sign-in data.** Only a download from the same site gets the cookies of the browser. They are not passed on when a site redirects to another one, and they are not written to the download history or the log.
- **Safe file names.** Characters and reserved names that Windows forbids are replaced.
- **The "from the internet" mark.** Downloaded files are marked the same way a browser marks them.
- **yt-dlp plugins.** If other yt-dlp plugins are installed on the computer, UniLoad Pro does not load them.

**Downloading from devices at home.** UniLoad Pro cannot download from your own network storage or router: the protection is always on and cannot be turned off. Open such a file in File Explorer or your usual browser. The Local network button of versions up to 15.0 is gone, and its earlier state has no effect.

## Keyboard shortcuts
<!-- id: keys -->

| Keys | Action |
|---|---|
| F1 | Help for the current window |
| Ctrl+L | Go to the link field |
| Enter (in the link field) | Check the link |
| Ctrl+N | New download |
| Ctrl+O | Import a list of links |
| Ctrl+, | Settings |
| Ctrl+I | Show or hide details |
| Ctrl+Shift+O | Open the folder of the selected download |
| F5 | Refresh the list |
| Tab, Shift+Tab | Move to the next or previous element |
| Enter (in the table) | Open the file |
| Enter or Space (on a drop-down list) | Open the list |
| Space (in the table) | Pause / Resume |
| Delete (in the table) | Remove the entry from the list |
| Shift+F10 or the Menu key | The entry's context menu |
| Alt or F10 | Go to the menu bar |

You can use the program without a mouse. It works with the NVDA and Windows Narrator screen readers: every control has a label, and progress is announced without extra noise.

## Troubleshooting
<!-- id: troubleshooting -->

**A video does not download, or downloads without sound.**

- Open Tools → Components….
- Select Check for updates for yt-dlp.
- If Deno is not found, install it.
- If FFmpeg is damaged, reinstall it.

**"HTTP error 403" or "access denied".** The link has expired or is only available after you sign in to the site. Open the site in the [built-in browser](#browser), sign in and press the download button there. An interrupted download can continue from it: see [If a download was interrupted](#resume).

**Downloads often break off.** The program continues from where the connection broke and gives up only after five failed attempts in a row. Time without internet does not count. The server may limit the number of connections. Lower the number of threads in Settings: see [Settings: downloads](#settings-downloads).

**"Connection to the internal address … was blocked".** Home network protection was triggered. It cannot be turned off. If it is your own device, get the file with File Explorer or your usual browser.

**"Download history restored".** The history file was damaged or lost, for example by a sudden power cut. The program restored the history and settings from the backup copy. The latest records may be missing; downloaded files are not affected. A damaged file stays beside it as `state.damaged-….db` and can be deleted. The program keeps the last three of them.

**"Another program is using the file with the history and settings".** This usually happens during a backup, or if `state.db` is open in another program. Downloads go on, and the program saves their records as soon as the file is free. Settings, removing entries and clearing the list have to be repeated.

**"The server did not tell the size of the file…".** The file has been downloaded, but there is nothing to compare its length with: a connection lost at the end would look the same. Open the file and check that it is whole.

**VPN and proxy.** The program takes the proxy from the Windows settings. It does not read automatic configuration (PAC) files: in that case enter the address of the proxy in Windows by hand.

**"Not enough disk space".** A file needs as much space as is left to download, and a margin for joining the parts: the size of one part and another 64 MB. The size of a video is not known in advance, so it needs at least 500 MB. If the download folder is on another drive, both drives need the space: until the download ends, the parts are on the system drive. Free up space or choose a folder on another drive.

**"The download folder is unavailable".** Connect the drive or choose another folder in Settings.

**"UniLoad Pro is already running".** Only one copy of the program can run at a time. Find its window on the taskbar.

**An error keeps coming back.** Details are written to the program log: see [Program data](#data).

## Program data
<!-- id: data -->

The program's own data is kept in `%LOCALAPPDATA%\UniLoadPro`. To open it, paste this path into the File Explorer address bar.

| What | Where |
|---|---|
| History and settings | `state.db` |
| Backup copies of the history and settings: the latest and yesterday's | `state.backup.db`, `state.backup-old.db` |
| Activity log | `logs` folder |
| Unfinished parts (kept for 7 days) and finished files that could not be moved | `staging` folder |
| FFmpeg and Deno installed by the program | `bin` folder |
| Browser data: bookmarks, visited pages, site logins | `browser` folder |
| yt-dlp updates | `components\yt-dlp` folder |
| Downloaded installer of a new version (deleted at the next start) | `updates` folder |

Links are masked in the log: access keys and their parameters are not written.

The program itself only goes online:

- to your links and to the pages that you open in the browser;
- to download the WebView2 component from the Microsoft site with your consent;
- to download or check components (FFmpeg with the first video download; the others only when you ask in the Components window);
- when you check for program updates;
- after a lost connection, to find out whether there is internet: to the page `www.msftconnecttest.com`, which Windows itself uses, or, if it cannot be reached, to `github.com`.

UniLoad Pro does not collect or send information about you or your computer. The sites that you open in the browser follow their own rules, and WebView2 follows those of Microsoft.

## Key features
<!-- id: features -->

- **Two engines in one program.** A Turbo engine for files and a Media engine for video sites, chosen automatically.
- **Built-in browser.** Downloads files and videos that need you to sign in or have no direct link.
- **Speed with care.** Up to 32 threads per file. When a server limits downloads, the number of threads drops by itself, and file-sharing services that damage files downloaded over several connections use a single thread.
- **Integrity.** Parts are checked, SHA-256 is computed for every file, and the file is compared with the server's checksum when the server provides one.
- **Verified updates.** A yt-dlp update is installed only after its digital signature is verified and the update passes a self-test, and it rolls back by itself if it fails.
- **Protection.** HTTPS checks, home network protection, the "from the internet" mark, and a warning before programs are run.
- **Resume after a failure.** Unfinished parts are kept for 7 days.
- **Three languages.** Kazakh, Russian and English interface and help.
- **Accessibility.** Full keyboard control and screen reader support.
- **Dark and light themes**, including an automatic one that follows Windows.

## Installation and updates
<!-- id: updates -->

**Installation.** Run `UniLoadPro_v…_Setup_win_amd64.exe` and choose a language: both the installer and the program will use it. The program is installed for you only, without administrator rights, into `%LOCALAPPDATA%\Programs\UniLoad Pro`. The installer creates a Start menu shortcut and, if you like, a desktop shortcut.

**Updates.** The program tells you about a new version at startup: see [Settings: updates](#settings-updates). To check yourself, choose Help → Check for program updates…; the check starts at once. Before it starts the installer, the program:

1. verifies the Sauransoft digital signature on the update description;
2. checks the size and checksum of the downloaded installer.

If any check fails, the update is not installed. The download can be cancelled. During installation the program closes and then opens again. Settings, history and downloaded files are kept.

**Uninstalling.** Windows Settings → Apps → Installed apps → UniLoad Pro → Uninstall. Downloaded files, history and settings are kept. The uninstaller asks separately about the data of the browser. To remove them as well, delete the `%LOCALAPPDATA%\UniLoadPro` folder: see [Program data](#data).

## About
<!-- id: about -->

The program version and the list of changes are in Help → About UniLoad Pro.

Developer: Sauransoft. © 2026 Sauransoft. All rights reserved.

The interface is built on Qt and PySide6 under the LGPL-3.0 license: you may replace the Qt libraries in the program folder with your own version. Video and music are downloaded with yt-dlp, FFmpeg and Deno, files with curl_cffi. The license texts are in the `licenses` folder next to the program. Open the licenses folder in the About window opens it.

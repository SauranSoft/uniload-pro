"""Main Windows Explorer-style window for UniLoad Pro v13.0 (isolated in uniload_ui)."""

from __future__ import annotations

import dataclasses
import logging
import os
import sqlite3

# subprocess only restarts this program after the interface language changes
import subprocess  # nosec B404
import sys
import threading
import time
import traceback
from collections import deque
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Final

from PySide6.QtCore import (
    QLibraryInfo,
    QLockFile,
    QSize,
    Qt,
    QTimer,
    QTranslator,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QCloseEvent,
    QDesktopServices,
    QKeySequence,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from uniload_core import ytdlp_update
from uniload_core.app_update import (
    AppUpdateInfo,
    AppUpdater,
    known_newer_version,
    remember_check,
    remove_old_installers,
    start_check_due,
    updates_available,
)
from uniload_core.config import APP_FULL_VERSION, APP_NAME, MAX_IMPORT_URLS, QUALITY_BEST
from uniload_core.database import DatabaseRecovery
from uniload_core.error_text import describe_error
from uniload_core.i18n import (
    active_language,
    detect_windows_language,
    installer_language,
    set_language,
    tr,
)
from uniload_core.manager import DownloadManager, load_urls_from_text_file
from uniload_core.models import (
    BatchSummary,
    DownloadTask,
    EngineKind,
    MediaCategory,
    ProbeResult,
    ProgressSnapshot,
    RequestContext,
    SavedData,
    TaskStatus,
)
from uniload_core.places import Places
from uniload_core.security import complete_url
from uniload_core.settings import SettingsError, validate_download_folder
from uniload_core.storage import (
    get_category_root_dir,
    get_local_data_dir,
    unreachable_folder,
)
from uniload_core.web_address import is_site_address, is_web_address
from uniload_ui import messages
from uniload_ui.about_dialog import AboutDialog
from uniload_ui.add_dialog import AddDownloadDialog
from uniload_ui.app_update_dialog import AppUpdateDialog
from uniload_ui.browser_data_dialog import BrowserDataDialog
from uniload_ui.browser_login import BrowserLogin
from uniload_ui.browser_page import BrowserPage
from uniload_ui.browser_window import BrowserWindow
from uniload_ui.components_dialog import ComponentsDialog
from uniload_ui.details_panel import DetailsPanel
from uniload_ui.downloads_table import (
    ACTIVE_STATUSES,
    SORT_COLUMNS,
    DownloadsTable,
    column_title,
    retry_label,
)
from uniload_ui.explorer_tree import ExplorerTree, TreeFilterKey, open_folder_in_explorer
from uniload_ui.free_space import FreeSpace
from uniload_ui.help_window import TOPIC_START, open_help
from uniload_ui.icons import icon, on_accent_icon
from uniload_ui.keep_awake import KeepAwake
from uniload_ui.new_link_dialog import NewLinkDialog
from uniload_ui.risky_files import can_run_code
from uniload_ui.settings_dialog import SECTION_BROWSER, SettingsDialog
from uniload_ui.taskbar import BarState, TaskbarProgress
from uniload_ui.theme import (
    active_palette,
    apply_app_icon,
    apply_app_theme,
    apply_windows_frame,
    create_mono_font,
    follow_windows_theme,
    scaled,
    text_scale,
    theme_notifier,
)
from uniload_ui.webview2 import WebViewError, WebViewMissingError, runtime_version
from uniload_ui.webview_setup_dialog import WebViewSetupDialog
from uniload_ui.widgets import FlowLayout, IconLineEdit, announce, describe_button
from uniload_ui.window_place import restore_place, save_place
from uniload_ui.workers import (
    ComponentTaskWorker,
    DownloadRequest,
    InspectWorker,
    SingleDownloadWorker,
    format_bytes,
    play_ui_sound,
    wait_for_running_workers,
)

logger = logging.getLogger(__name__)

_WINDOW_TITLE = f"{APP_NAME} v{APP_FULL_VERSION}"

_START_CHECK_DELAY_MS: Final[int] = 2000
# Between the files of a queue nothing is spoken more often than this
_QUEUE_NEWS_SEC: Final[float] = 5.0
_GEOMETRY_KEY: Final[str] = "window_geometry"
_LOCK_FILE_NAME: Final[str] = "uniload.lock"
# Ask before Cancel or Start over throws away at least this much downloaded data
CONFIRM_DISCARD_BYTES: Final[int] = 50 * 1024 * 1024
# From this Windows text size on, the buttons next to the link field get their own row
_WRAP_TEXT_SCALE: Final[float] = 1.5


class UniLoadV13Window(QMainWindow):
    """Windows Explorer-style main window wired to the frozen uniload_core foundation."""

    _folder_missing = Signal(str)

    def __init__(self, manager: DownloadManager, *, owns_manager: bool = False) -> None:
        super().__init__()
        self.manager = manager
        self._owns_manager = owns_manager
        self._active_worker: SingleDownloadWorker | None = None
        self._browser: BrowserWindow | None = None
        # Closed browser windows that the queue still needs
        self._former_browsers: set[BrowserWindow] = set()
        self._login = BrowserLogin(
            get_local_data_dir() / "browser",
            self._page_with_login,
            lambda: manager.settings.shares_login,
            self,
        )
        self._link_check: InspectWorker | None = None
        self._update_worker: ComponentTaskWorker | None = None
        self._active_task_id: str | None = None
        self._active_request: DownloadRequest | None = None
        # Downloads that wait for their turn, and what the user has chosen for them
        self._queue: deque[str] = deque()
        self._requests: dict[str, DownloadRequest] = {}
        # Downloads of an earlier run that wait until the user continues them
        self._held = [task.task_id for task in manager.waiting_tasks()]
        # The results since the queue was started last
        self._summary = BatchSummary()
        self._started_count = 0
        self._last_news_at = 0.0
        self._pending_restart = False
        self._was_cancelled = False
        self._pending_close = False
        # Bytes the running download has already received (for the discard question)
        self._active_downloaded = 0
        self._last_snapshot: ProgressSnapshot | None = None
        # A finished file on its way to its folder; Cancel does not delete it
        self._only_moving = False
        # Where Qt put the focus when the button that had it was switched off
        self._stand_in_focus: QWidget | None = None
        # Set when the user changes the interface language and agrees to restart now
        self.restart_requested = False

        self.setWindowTitle(_WINDOW_TITLE)
        self.setMinimumSize(940, 620)
        self._fit_to_screen()
        self._taskbar = TaskbarProgress(self)
        self._free_space = FreeSpace(self)
        self._free_space.found.connect(self._on_free_space)
        self._folder_missing.connect(self._on_folder_missing)
        self._awake = KeepAwake()

        self._build_ui()
        self._apply_icons()
        theme_notifier().changed.connect(self._apply_icons)
        self._bind_signals()
        self._bind_shortcuts()
        self._center_window()
        restore_place(self, self.manager.db, _GEOMETRY_KEY)
        apply_windows_frame(self)

        self.refresh_history()
        self._refresh_environment_status()
        self._update_command_buttons()

    def _build_menu_bar(self) -> None:
        menu_bar = self.menuBar()

        # Every command of the window is in the menu bar, with its shortcut shown (Apple HIG,
        # the-menu-bar.md). Shortcuts after "\t" are only shown: the window's QShortcuts
        # handle them, so they also work while a menu is closed.
        file_menu = menu_bar.addMenu(tr("menu.file"))
        file_menu.addAction(tr("menu.file.new"), self.open_add_dialog_empty)
        file_menu.addAction(tr("menu.file.focus_url"), self._focus_quick_url)
        file_menu.addAction(tr("menu.file.import"), self.import_urls_file)
        file_menu.addSeparator()
        file_menu.addAction(tr("menu.file.exit"), self.close)

        download_menu = menu_bar.addMenu(tr("menu.download"))
        self.action_pause = download_menu.addAction(
            tr("menu.download.pause"), self.toggle_pause_active
        )
        self.action_cancel = download_menu.addAction(
            tr("menu.download.cancel"), self.cancel_active_download
        )
        self.action_restart = download_menu.addAction(
            tr("menu.download.restart"), self.restart_active_download
        )
        self.action_cancel_waiting = download_menu.addAction(
            tr("menu.download.cancel_waiting"), self.cancel_waiting_downloads
        )
        download_menu.addSeparator()
        self.action_open = download_menu.addAction(
            tr("table.menu.open"), lambda: self._with_selected(self.open_task_file)
        )
        self.action_retry = download_menu.addAction(
            tr("table.menu.retry"), lambda: self._with_selected(self.retry_task_by_id)
        )
        self.action_save_elsewhere = download_menu.addAction(
            tr("table.menu.save_elsewhere"),
            lambda: self._with_selected(self.save_task_elsewhere),
        )
        self.action_new_link = download_menu.addAction(
            tr("table.menu.new_link"), lambda: self._with_selected(self.continue_with_new_link)
        )
        self.action_reveal = download_menu.addAction(
            tr("menu.download.reveal"), self._reveal_selected_folder
        )
        self.action_copy_sha = download_menu.addAction(
            tr("menu.download.copy_sha"), self._copy_selected_sha256
        )
        self.action_copy_url = download_menu.addAction(
            tr("menu.download.copy_url"), self._copy_selected_url
        )
        download_menu.addSeparator()
        self.action_delete = download_menu.addAction(
            tr("table.menu.delete") + "…", lambda: self._with_selected(self.delete_task_by_id)
        )
        self.action_clear = download_menu.addAction(
            tr("menu.download.clear"), self.clear_finished_history
        )

        view_menu = menu_bar.addMenu(tr("menu.view"))
        self.action_details = view_menu.addAction(tr("menu.view.details"))
        self.action_details.setCheckable(True)
        self.action_details.triggered.connect(self._on_details_action)
        view_menu.addAction(tr("menu.view.refresh"), self._refresh_history_now)
        self._build_sort_menu(view_menu)

        tools_menu = menu_bar.addMenu(tr("menu.tools"))
        self.action_settings = tools_menu.addAction(tr("menu.tools.settings"), self.open_settings)
        self.action_components = tools_menu.addAction(
            tr("menu.tools.components"), self.open_components
        )
        for menu in (download_menu, view_menu, tools_menu):
            menu.aboutToShow.connect(self._sync_menu_actions)

        help_menu = menu_bar.addMenu(tr("menu.help"))
        self.action_help = help_menu.addAction(tr("menu.help.contents"), self.open_help)
        # Shown only once the update site exists (UPDATE_SITE_BASE in config.py)
        self.action_app_update = (
            help_menu.addAction(tr("menu.help.check_updates"), self.open_app_update)
            if updates_available()
            else None
        )
        help_menu.addSeparator()
        help_menu.addAction(tr("menu.help.about"), self.open_about)

    def _build_sort_menu(self, view_menu: QMenu) -> None:
        """The same as a click on a column of the list, for the keyboard."""
        menu = view_menu.addMenu(tr("menu.view.sort"))
        columns, directions = QActionGroup(self), QActionGroup(self)
        self.sort_actions: dict[int | None, QAction] = {}
        for column in (None, *SORT_COLUMNS):
            text = tr("table.sort.added") if column is None else column_title(column)
            action = menu.addAction(text)
            action.triggered.connect(lambda _on, chosen=column: self._sort_by(chosen))
            columns.addAction(action)
            self.sort_actions[column] = action
        menu.addSeparator()
        self.action_ascending = menu.addAction(tr("menu.view.sort.ascending"))
        self.action_descending = menu.addAction(tr("menu.view.sort.descending"))
        for action, is_descending in (
            (self.action_ascending, False),
            (self.action_descending, True),
        ):
            action.triggered.connect(
                lambda _on, value=is_descending: self._sort_direction(descending=value)
            )
            directions.addAction(action)
        for action in (*columns.actions(), *directions.actions()):
            action.setCheckable(True)
        menu.aboutToShow.connect(self._sync_sort_menu)

    def _sort_by(self, column: int | None) -> None:
        self.downloads_table.set_sort_order(None if column is None else (column, False))

    def _sort_direction(self, *, descending: bool) -> None:
        order = self.downloads_table.sort_order
        if order is not None:
            self.downloads_table.set_sort_order((order[0], descending))

    def _sync_sort_menu(self) -> None:
        order = self.downloads_table.sort_order
        self.sort_actions[order[0] if order else None].setChecked(True)
        for action, is_descending in (
            (self.action_ascending, False),
            (self.action_descending, True),
        ):
            action.setEnabled(order is not None)
            action.setChecked(order is not None and order[1] is is_descending)

    def _on_sort_changed(self) -> None:
        self._show_status_message(tr("main.sorted", order=self.downloads_table.sort_text()))

    def _build_ui(self) -> None:
        self._build_menu_bar()
        central = QWidget()
        self.setCentralWidget(central)

        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # 1. Top command bar in two rows, so the link field always gets the full width
        #    in every interface language: [link field | check | import]
        #    and [pause | cancel | restart ...... clear]
        command_bar = QFrame()
        command_bar.setObjectName("CommandBar")
        bar_layout = QVBoxLayout(command_bar)
        bar_layout.setContentsMargins(14, 10, 14, 10)
        bar_layout.setSpacing(8)

        url_row = QHBoxLayout()
        url_row.setSpacing(10)
        self.quick_url_input = IconLineEdit(icon("link"))
        self.quick_url_input.setPlaceholderText(tr("main.url.placeholder"))
        self.quick_url_input.setAccessibleName(tr("main.url.accessible"))
        self.quick_url_input.setAccessibleDescription(tr("main.url.description"))
        url_row.addWidget(self.quick_url_input, 1)

        self.btn_add = QPushButton(tr("main.add"))
        self.btn_add.setObjectName("PrimaryButton")
        describe_button(self.btn_add, tr("main.add.accessible"))
        self.btn_add.setToolTip(tr("main.add.tooltip"))

        self.btn_browser = QPushButton(tr("main.browser"))
        describe_button(self.btn_browser, tr("main.browser.accessible"))
        self.btn_browser.setToolTip(tr("main.browser.accessible"))

        self.btn_import = QPushButton(tr("main.import"))
        describe_button(self.btn_import, tr("main.import.accessible"))
        self.btn_import.setToolTip(tr("main.import.tooltip"))
        bar_layout.addLayout(url_row)
        # With large text the two buttons would squeeze the link field: give them a row
        if text_scale() < _WRAP_TEXT_SCALE:
            url_row.addWidget(self.btn_add)
            url_row.addWidget(self.btn_browser)
            url_row.addWidget(self.btn_import)
        else:
            url_buttons = FlowLayout()
            url_buttons.addWidget(self.btn_add)
            url_buttons.addWidget(self.btn_browser)
            url_buttons.addWidget(self.btn_import)
            bar_layout.addLayout(url_buttons)

        # Clear stays on the right; the row wraps when large text does not fit
        controls_row = FlowLayout(trailing_from=3)
        self.btn_pause = QPushButton(tr("main.pause"))
        self.btn_pause.setObjectName("WarningButton")
        describe_button(self.btn_pause, tr("main.pause.accessible"))
        self.btn_pause.setToolTip(tr("main.pause.tooltip"))
        controls_row.addWidget(self.btn_pause)

        self.btn_cancel = QPushButton(tr("main.cancel"))
        self.btn_cancel.setObjectName("DangerButton")
        describe_button(self.btn_cancel, tr("main.cancel.accessible"))
        controls_row.addWidget(self.btn_cancel)

        self.btn_restart = QPushButton(tr("main.restart"))
        describe_button(self.btn_restart, tr("main.restart.accessible"))
        controls_row.addWidget(self.btn_restart)

        self.btn_clear = QPushButton(tr("main.clear"))
        describe_button(self.btn_clear, tr("main.clear.accessible"))
        controls_row.addWidget(self.btn_clear)

        bar_layout.addLayout(controls_row)

        root_layout.addWidget(command_bar)
        root_layout.addWidget(self._build_update_bar())

        # 2. Center Explorer-style Split Area: Navigation Tree | Downloads Table
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)

        self.explorer_tree = ExplorerTree(self.manager.paths)
        self.downloads_table = DownloadsTable()
        self.downloads_table.saved_data = self.manager.saved_data

        table_wrapper = QWidget()
        table_layout = QVBoxLayout(table_wrapper)
        table_layout.setContentsMargins(10, 10, 10, 10)
        table_layout.setSpacing(0)
        table_layout.addWidget(self.downloads_table)

        self.splitter.addWidget(self.explorer_tree)
        self.splitter.addWidget(table_wrapper)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([scaled(290), self.width() - scaled(290)])
        root_layout.addWidget(self.splitter, 1)

        # 3. Bottom Two-Tier Strip: Colored Progress Bar + Speed + Expandable "Подробнее"
        self.details_panel = DetailsPanel()
        root_layout.addWidget(self.details_panel)

        # 4. Slim Environment Status Bar
        status_bar = self.statusBar()
        if status_bar is not None:
            self.lbl_env_disk = QLabel("")
            self.lbl_env_disk.setFont(create_mono_font(9))
            self.lbl_env_tools = QLabel("")
            self.lbl_env_tools.setFont(create_mono_font(9))
            status_bar.addPermanentWidget(self.lbl_env_disk)
            status_bar.addPermanentWidget(self.lbl_env_tools)
            status_bar.showMessage(tr("main.status.ready"))

        # Explicit logical keyboard tab order for NVDA and keyboard users
        self.setTabOrder(self.quick_url_input, self.btn_add)
        self.setTabOrder(self.btn_add, self.btn_browser)
        self.setTabOrder(self.btn_browser, self.btn_import)
        self.setTabOrder(self.btn_import, self.btn_pause)
        self.setTabOrder(self.btn_pause, self.btn_cancel)
        self.setTabOrder(self.btn_cancel, self.btn_restart)
        self.setTabOrder(self.btn_restart, self.btn_clear)
        self.setTabOrder(self.btn_clear, self.btn_update_now)
        self.setTabOrder(self.btn_update_now, self.btn_update_later)
        self.setTabOrder(self.btn_update_later, self.explorer_tree)
        self.setTabOrder(self.explorer_tree, self.downloads_table)
        self.setTabOrder(self.downloads_table, self.details_panel.btn_toggle)

    def _build_update_bar(self) -> QFrame:
        """A strip that tells about a new version; it never takes the focus by itself."""
        self.update_bar = QFrame()
        self.update_bar.setObjectName("UpdateBar")
        row = QHBoxLayout(self.update_bar)
        row.setContentsMargins(14, 6, 14, 6)
        row.setSpacing(10)
        self.lbl_update = QLabel("")
        self.lbl_update.setWordWrap(True)
        row.addWidget(self.lbl_update, 1)
        self.btn_update_now = QPushButton(tr("main.update.now"))
        self.btn_update_now.setObjectName("PrimaryButton")
        self.btn_update_now.clicked.connect(self.open_app_update)
        row.addWidget(self.btn_update_now)
        self.btn_update_later = QPushButton(tr("main.update.later"))
        self.btn_update_later.clicked.connect(self._hide_update_bar)
        row.addWidget(self.btn_update_later)
        self.update_bar.setVisible(False)
        return self.update_bar

    def _hide_update_bar(self) -> None:
        self.update_bar.setVisible(False)
        self.quick_url_input.setFocus()

    def _bind_signals(self) -> None:
        self.quick_url_input.textEdited.connect(self._drop_link_check)
        self.quick_url_input.returnPressed.connect(self.open_add_dialog_from_quick_bar)
        self.btn_add.clicked.connect(self.open_add_dialog_from_quick_bar)
        self.btn_browser.clicked.connect(self.open_browser_from_quick_bar)
        self.btn_import.clicked.connect(self.import_urls_file)
        self.btn_pause.clicked.connect(self.toggle_pause_active)
        self.btn_cancel.clicked.connect(self.cancel_active_download)
        self.btn_restart.clicked.connect(self.restart_active_download)
        self.btn_clear.clicked.connect(self.clear_finished_history)

        self.explorer_tree.filter_changed.connect(self._on_tree_filter_changed)
        self.explorer_tree.folder_opened.connect(self._on_folder_opened)
        self.explorer_tree.folder_missing.connect(self._report_missing_folder)

        self.downloads_table.sort_changed.connect(self._on_sort_changed)
        self.downloads_table.task_selected.connect(self._on_task_selected)
        self.downloads_table.open_file_requested.connect(self.open_task_file)
        self.downloads_table.reveal_folder_requested.connect(self.reveal_task_folder)
        self.downloads_table.pause_toggle_requested.connect(self._on_table_pause_requested)
        self.downloads_table.retry_requested.connect(self.retry_task_by_id)
        self.downloads_table.save_elsewhere_requested.connect(self.save_task_elsewhere)
        self.downloads_table.new_link_requested.connect(self.continue_with_new_link)
        self.downloads_table.copy_sha256_requested.connect(self.copy_task_sha256)
        self.downloads_table.copy_url_requested.connect(self.copy_task_url)
        self.downloads_table.delete_requested.connect(self.delete_task_by_id)

        self.details_panel.open_folder_clicked.connect(self.reveal_task_folder)
        self.details_panel.copy_sha256_clicked.connect(self.copy_task_sha256)

    def _bind_shortcuts(self) -> None:
        self._shortcuts: list[QShortcut] = []
        shortcut_map = (
            ("Ctrl+N", self.open_add_dialog_empty),
            ("Ctrl+L", self._focus_quick_url),
            ("Ctrl+O", self.import_urls_file),
            ("Ctrl+Shift+O", self._reveal_selected_folder),
            ("Ctrl+I", self._toggle_details_drawer),
            ("F5", self.refresh_history),
            ("Ctrl+,", self.open_settings),
            (QKeySequence.StandardKey.HelpContents, self.open_help),
        )
        for sequence, handler in shortcut_map:
            sc = QShortcut(QKeySequence(sequence), self)
            sc.activated.connect(handler)
            self._shortcuts.append(sc)

    def _fit_to_screen(self) -> None:
        """Start larger when Windows text is larger, but never beyond the screen."""
        want = QSize(scaled(1160), scaled(740))
        screen = self.screen()
        if screen is not None:
            want = want.boundedTo(screen.availableGeometry().size() * 0.95)
        self.resize(want.expandedTo(self.minimumSize()))

    def _with_selected(self, action: Callable[[str], None]) -> None:
        task_id = self.downloads_table.selected_task_id
        if task_id:
            action(task_id)

    def _center_window(self) -> None:
        screen = self.screen()
        if screen is None:
            return
        geo = self.frameGeometry()
        geo.moveCenter(screen.availableGeometry().center())
        self.move(geo.topLeft())

    def _show_status_message(self, text: str, timeout_ms: int = 4000) -> None:
        self.statusBar().showMessage(text, timeout_ms)
        # The status bar never takes focus, so screen readers have to be told
        announce(self, text)

    @property
    def _is_browsing(self) -> bool:
        return self._browser is not None and self._browser.isActiveWindow()

    def _show_result(self, text: str, timeout_ms: int = 4000) -> None:
        """Tell how a download has ended, in the browser if the user is there."""
        self.statusBar().showMessage(text, timeout_ms)
        if self._browser is not None and self._is_browsing:
            self._browser.tell(text)
        else:
            announce(self, text)

    def _refresh_environment_status(self) -> None:
        files_root = get_category_root_dir(self.manager.paths, MediaCategory.FILE)
        self._free_space.ask(files_root, self.manager.paths.downloads_dir)

        comp = self.manager.inspect_components()
        ready = tr("main.status.tool_ready")
        self.lbl_env_tools.setText(
            tr(
                "main.status.tools",
                ffmpeg=ready if comp.has_ffmpeg_suite else tr("main.status.tool_on_demand"),
                deno=ready if comp.deno_path is not None else tr("main.status.tool_missing"),
                arch=comp.arch,
            )
        )

    def _on_free_space(self, free: object) -> None:
        self.lbl_env_disk.setText(
            tr("main.status.disk_free", free=format_bytes(free)) if isinstance(free, int) else ""
        )

    @property
    def is_downloading(self) -> bool:
        """Return True when a download worker is actively running."""
        return self._active_worker is not None and self._active_worker.isRunning()

    @property
    def _waiting_ids(self) -> list[str]:
        """Downloads that have not started: those in the queue and those of an earlier run."""
        return [*self._queue, *self._held]

    def _update_command_buttons(self) -> None:
        running = self.is_downloading
        if self._active_worker is None and not self._waiting_ids:
            for browser in list(self._former_browsers):
                browser.release_login()
        self.btn_pause.setEnabled(running or bool(self._held))
        self.btn_cancel.setEnabled(running)
        self.btn_restart.setEnabled(running)
        self.btn_clear.setEnabled(not running)
        self.downloads_table.busy = running

        paused = (
            running and self._active_worker is not None and self._active_worker.is_paused
        )
        self._awake.hold(running and not paused)
        can_go_on = paused or not running and bool(self._held)
        self.btn_pause.setText(tr("main.resume") if can_go_on else tr("main.pause"))
        self.btn_pause.setIcon(
            icon("play" if can_go_on else "pause", active_palette().warning_fg)
        )
        self._sync_menu_actions()

    def _is_on_command_button(self) -> bool:
        """Tell if the focus is on Pause, Cancel or Start over."""
        return self.focusWidget() in (self.btn_pause, self.btn_cancel, self.btn_restart)

    def _is_reading(self) -> bool:
        """Tell if the user is in the list or in the details of the selected download."""
        place = self.focusWidget()
        return place is self.downloads_table or (
            place is not None and self.details_panel.isAncestorOf(place)
        )

    def _switch_commands_off(self) -> None:
        """Make Pause, Cancel and Start over unavailable while a download is stopping."""
        had_focus = self._is_on_command_button()
        for button in (self.btn_pause, self.btn_cancel, self.btn_restart):
            button.setEnabled(False)
        self._stand_in_focus = self.focusWidget() if had_focus else None

    def _show_stopped(self, task_id: str | None = None) -> None:
        """Bring the window up to date after a download; the user stays in their place.

        Only from a button that is switched off the focus goes to the link field, and the
        download is selected unless the user is reading the list.
        """
        place = self.focusWidget()
        reading = self._is_reading() and place is not self._stand_in_focus
        if place is None or place is self._stand_in_focus or self._is_on_command_button():
            self.quick_url_input.setFocus()
        self._stand_in_focus = None
        self._update_command_buttons()
        self.refresh_history(select_task_id=None if reading else task_id)
        self._refresh_environment_status()

    def _apply_icons(self) -> None:
        """Give the command buttons their icons in the current theme's colours."""
        p = active_palette()
        size = QSize(scaled(16), scaled(16))
        self.quick_url_input.set_icon(icon("link"))
        self.btn_add.setIcon(on_accent_icon("search"))
        self.btn_import.setIcon(icon("folder", p.text_primary))
        paused = self._active_worker is not None and self._active_worker.is_paused
        self.btn_pause.setIcon(icon("play" if paused else "pause", p.warning_fg))
        self.btn_cancel.setIcon(icon("stop", p.danger_fg))
        self.btn_restart.setIcon(icon("restart", p.text_primary))
        self.btn_clear.setIcon(icon("clear", p.text_primary))
        for button in (
            self.btn_add,
            self.btn_import,
            self.btn_pause,
            self.btn_cancel,
            self.btn_restart,
            self.btn_clear,
        ):
            button.setIconSize(size)

    def _sync_menu_actions(self) -> None:
        """Match the menu commands to the buttons and to the selected download."""
        running = self.is_downloading
        paused = running and self._active_worker is not None and self._active_worker.is_paused
        can_go_on = paused or not running and bool(self._held)
        self.action_pause.setText(
            tr("menu.download.resume") if can_go_on else tr("menu.download.pause")
        )
        self.action_cancel_waiting.setEnabled(bool(self._waiting_ids))
        for action, button in (
            (self.action_pause, self.btn_pause),
            (self.action_cancel, self.btn_cancel),
            (self.action_restart, self.btn_restart),
            (self.action_clear, self.btn_clear),
        ):
            action.setEnabled(button.isEnabled())
        self.action_details.setChecked(self.details_panel.btn_toggle.isChecked())
        task = self._selected_task()
        idle_task = task is not None and task.status not in ACTIVE_STATUSES
        self.action_open.setEnabled(
            task is not None and task.target_path is not None and task.target_path.is_file()
        )
        saved = (
            self.manager.saved_data(task.task_id)
            if task is not None and idle_task
            else SavedData.NONE
        )
        self.action_retry.setText(retry_label(saved))
        self.action_retry.setEnabled(idle_task)
        self.action_save_elsewhere.setEnabled(saved is SavedData.FINISHED and not running)
        self.action_new_link.setEnabled(saved is SavedData.PART and not running)
        self.action_delete.setEnabled(
            idle_task or (task is not None and task.status is TaskStatus.PENDING)
        )
        self.action_reveal.setEnabled(task is not None and task.target_path is not None)
        self.action_copy_sha.setEnabled(task is not None and bool(task.sha256))
        self.action_copy_url.setEnabled(task is not None)

    def _selected_task(self) -> DownloadTask | None:
        task_id = self.downloads_table.selected_task_id
        return self.downloads_table.get_task(task_id) if task_id else None

    def _copy_selected_sha256(self) -> None:
        task_id = self.downloads_table.selected_task_id
        if task_id:
            self.copy_task_sha256(task_id)

    def _copy_selected_url(self) -> None:
        task_id = self.downloads_table.selected_task_id
        if task_id:
            self.copy_task_url(task_id)

    def _on_details_action(self, checked: bool) -> None:
        self.details_panel.set_expanded(checked)

    def _refresh_history_now(self) -> None:
        self.refresh_history()

    def refresh_history(self, *, select_task_id: str | None = None) -> None:
        """Reload all tasks from SQLite and synchronize tree counters and table."""
        tasks = self.manager.list_history(limit=None)
        self.explorer_tree.update_counts(tasks)
        self.downloads_table.set_tasks(tasks, select_task_id=select_task_id)
        self._show_details()

    def _show_details(self) -> None:
        """Describe the selected download, or the running one if none is selected."""
        selected_id, snapshot = self.downloads_table.selected_task_id, self._last_snapshot
        if (
            self.is_downloading
            and snapshot is not None
            and selected_id in {None, self._active_task_id}
        ):
            running = self.downloads_table.get_task(snapshot.task_id)
            self.details_panel.apply_live_snapshot(snapshot, running)
        else:
            self.details_panel.show_task(self._selected_task())

    def _focus_quick_url(self) -> None:
        self.quick_url_input.setFocus()
        self.quick_url_input.selectAll()

    def _toggle_details_drawer(self) -> None:
        self.details_panel.set_expanded(not self.details_panel.btn_toggle.isChecked())

    def _reveal_selected_folder(self) -> None:
        tid = self.downloads_table.selected_task_id
        if tid:
            self.reveal_task_folder(tid)

    def open_add_dialog_empty(self) -> None:
        """Open AddDownloadDialog via Ctrl+N (picks up clipboard URL automatically)."""
        self._launch_add_dialog(initial_url="", auto_inspect=False)

    def open_add_dialog_from_quick_bar(self) -> None:
        """Offer the video or the file of the typed link; an ordinary page opens in the browser."""
        typed = self.quick_url_input.text().strip()
        address = complete_url(typed)
        if self._link_check is not None:
            return  # The answer is on its way
        if not is_web_address(address):
            self._launch_add_dialog(initial_url=typed, auto_inspect=bool(typed))
        elif is_site_address(address):
            self.open_browser_from_quick_bar()
        else:
            worker = InspectWorker(self.manager, typed)
            worker.probe_ready.connect(lambda probe: self._on_link_checked(worker, typed, probe))
            worker.probe_failed.connect(lambda _text: self._on_link_checked(worker, typed, None))
            self._link_check = worker
            self._show_status_message(tr("main.link.checking"), 0)
            worker.start()

    def _on_link_checked(self, worker: InspectWorker, typed: str, probe: object) -> None:
        if worker is not self._link_check:
            return
        self._link_check = None
        self.statusBar().clearMessage()
        if QApplication.activeModalWidget() is not None:
            return  # The user does something else meanwhile; the link stays in its field
        if worker.is_for_browser:
            self.open_browser_from_quick_bar()
            return
        found = probe if isinstance(probe, ProbeResult) else None
        self._launch_add_dialog(initial_url=typed, auto_inspect=True, probe=found)

    def _drop_link_check(self) -> None:
        worker, self._link_check = self._link_check, None
        if worker is not None:
            worker.cancel()
            self.statusBar().clearMessage()

    def open_browser_from_quick_bar(self) -> None:
        """Open the browser with what is in the link field, or as it was left."""
        self._drop_link_check()
        typed = self.quick_url_input.text().strip()
        if self._open_browser(typed):
            self.quick_url_input.clear()

    def _open_browser(self, text: str) -> bool:
        if self._browser is None:
            browser = BrowserWindow(
                self.manager, get_local_data_dir() / "browser", login=self._login
            )
            try:
                browser.start()
            except WebViewMissingError:
                browser.deleteLater()
                return self._install_webview() and self._open_browser(text)
            except (WebViewError, OSError) as exc:
                logger.error("The browser does not start: %s", exc)
                browser.deleteLater()
                messages.warning(self, tr("browser.name"), tr("browser.no_engine"))
                return False
            browser.download_requested.connect(self.start_single_download)
            browser.closed.connect(self._on_browser_closed)
            browser.settings_requested.connect(self._open_browser_settings)
            browser.needs_login = self._needs_login
            self._browser = browser
            browser.open_tab(text)
        elif text:
            self._browser.open_tab(text)
        self._browser.bring_to_front()
        return True

    def _install_webview(self) -> bool:
        """Offer the engine of the browser; tell if Windows has it now."""
        dialog = WebViewSetupDialog(get_local_data_dir(), self)
        if messages.run_dialog(dialog) != WebViewSetupDialog.DialogCode.Accepted:
            return False
        if runtime_version() is None:
            messages.warning(self, tr("browser.name"), tr("browser.no_engine"))
            return False
        return True

    def _open_browser_settings(self) -> None:
        self.open_settings(SECTION_BROWSER, self._browser)

    def _clear_browser(self, parent: QWidget) -> None:
        places = Places(get_local_data_dir() / "browser")
        messages.run_dialog(BrowserDataDialog(places, self._login.clear_data, parent))

    def _on_browser_closed(self) -> None:
        browser, self._browser = self._browser, None
        if browser is None:
            return
        if browser.is_in_use:
            self._former_browsers.add(browser)
            browser.released.connect(lambda: self._forget_browser(browser))
        else:
            browser.deleteLater()

    def _page_with_login(self) -> BrowserPage | None:
        """Return a page to read the cookies from, if there is one."""
        if self._browser is not None:
            return self._browser.page
        pages = (browser.resting_page for browser in self._former_browsers)
        return next((page for page in pages if page is not None), None)

    def _needs_login(self) -> bool:
        """Tell if a waiting download will use the login of the browser."""
        if not self.manager.settings.shares_login:
            return False
        requests = map(self._request_of, self._waiting_ids)
        contexts = (request.context for request in requests if request is not None)
        return any(context is not None and context.from_browser for context in contexts)

    def _forget_browser(self, browser: BrowserWindow) -> None:
        self._former_browsers.discard(browser)
        browser.deleteLater()

    def _launch_add_dialog(
        self, *, initial_url: str, auto_inspect: bool, probe: ProbeResult | None = None
    ) -> None:
        self._drop_link_check()
        dialog = AddDownloadDialog(
            self.manager,
            initial_url=initial_url,
            auto_inspect=auto_inspect,
            probe=probe,
            parent=self,
        )
        if messages.run_dialog(dialog) == AddDownloadDialog.DialogCode.Accepted:
            request = dialog.download_request
            if request is not None:
                self.quick_url_input.clear()
                self.start_single_download(request)

    def start_single_download(self, request: DownloadRequest) -> None:
        """Start one confirmed download, or put it into the queue if another one is running."""
        is_busy = self._active_worker is not None
        if request.task_id is not None and (
            request.task_id in self._waiting_ids
            or (is_busy and request.task_id == self._active_task_id)
        ):
            return
        if request.task_id is None:
            (task,) = self.manager.enqueue(
                [request.url],
                requested_mode=request.requested_mode,
                quality_label=request.quality_label,
                selected_format_id=request.selected_format_id,
                context=request.context,
            )
            if (file := request.browser_file) is not None:
                self.manager.describe_browser_file(task, file)
                file.start(self.manager.staging_dir_of(task.task_id))
        else:
            row = self.manager.enqueue_again(request.task_id)
            if row is None:
                return
            task = row
        self._requests[task.task_id] = dataclasses.replace(
            request,
            task_id=task.task_id,
            # What is known about the link may be out of date when its turn comes
            probe=None if is_busy else request.probe,
        )
        self.downloads_table.add_tasks([task])
        self._enqueue([task.task_id], tr("main.starting"))

    def _enqueue(self, task_ids: list[str], text: str, note: str = "") -> None:
        """Start the first of these downloads now, or all of them when their turn comes."""
        self._queue.extend(task_ids)
        self.explorer_tree.update_counts(self.downloads_table.tasks)
        if self._active_worker is not None:
            self._sync_menu_actions()
            added = tr("main.queue.added", count=len(self._queue))
            self._show_status_message(f"{added}. {note}" if note else added)
            return
        self._summary = BatchSummary()
        self._started_count = 0
        if self._start_next():
            self.btn_pause.setFocus()
            play_ui_sound("start")
            text = tr("main.moving") if self._only_moving else text
            self._show_status_message(f"{text} {note}" if note else text)

    def _request_of(self, task_id: str) -> DownloadRequest | None:
        """Return what to download for a row of the queue; None if the row is gone."""
        if (request := self._requests.get(task_id)) is not None:
            return request
        task = self.downloads_table.get_task(task_id) or self.manager.get_task(task_id)
        return None if task is None else self._request_again(task)

    @staticmethod
    def _request_again(
        task: DownloadTask, *, link: str | None = None, folder: Path | None = None
    ) -> DownloadRequest:
        """Describe a download that uses the row of a task and what it has downloaded."""
        return DownloadRequest(
            url=link or task.url,
            requested_mode=task.requested_mode,
            quality_label=task.quality_label or QUALITY_BEST,
            selected_format_id=task.selected_format_id,
            context=None
            if task.page_url is None
            else RequestContext(
                referer=task.page_url or None, title=task.page_title, from_browser=True
            ),
            task_id=task.task_id,
            folder=folder,
        )

    def _start_next(self) -> bool:
        """Start the download whose turn it is; False if the queue is empty."""
        while self._queue:
            task_id = self._queue.popleft()
            request = self._request_of(task_id)
            if request is not None:
                break
        else:
            return False
        # The selection goes on with the queue only if the user has not chosen another row
        follows = self._started_count == 0 or (
            self.downloads_table.selected_task_id in {None, self._active_task_id}
        )
        self._active_request = request
        self._active_task_id = task_id
        self._active_downloaded = 0
        self._last_snapshot = None
        self._pending_restart = self._was_cancelled = False
        self._only_moving = self.manager.saved_data(task_id) is SavedData.FINISHED
        self._started_count += 1

        worker = SingleDownloadWorker(
            self.manager,
            request,
            item_index=self._started_count,
            item_count=self._started_count + len(self._queue),
            login=self._login,
        )
        worker.progress_updated.connect(self._on_worker_progress)
        worker.task_finished.connect(self._on_single_finished)
        worker.worker_failed.connect(self._on_worker_failed)
        self._active_worker = worker
        worker.start()
        # Only a started worker counts as a running download, which enables Pause and Cancel
        self._update_command_buttons()
        self._taskbar.show(BarState.BUSY)
        if follows and not self._is_reading():
            self.downloads_table.select_task(task_id)
        return True

    def _forget_waiting(self, task_ids: list[str]) -> None:
        """Take downloads out of the queue of this window."""
        gone = set(task_ids)
        self._queue = deque(task_id for task_id in self._queue if task_id not in gone)
        self._held = [task_id for task_id in self._held if task_id not in gone]
        for task_id in gone:
            request = self._requests.pop(task_id, None)
            if request is not None and request.browser_file is not None:
                request.browser_file.discard()
        self._update_command_buttons()

    def cancel_waiting_downloads(self) -> None:
        """Cancel everything that has not started; the running download goes on."""
        count = len(self._waiting_ids)
        if not count or not messages.confirm_destructive(
            self,
            tr("main.cancel_waiting.title"),
            tr("main.cancel_waiting.text", count=count),
            confirm_label=tr("main.cancel_waiting.yes"),
            keep_label=tr("main.cancel_waiting.keep"),
        ):
            return
        waiting = self._waiting_ids  # Some may have started while the question was open
        self._forget_waiting(waiting)
        cancelled = self.manager.cancel_waiting(waiting)
        self.downloads_table.add_tasks(cancelled)
        self.explorer_tree.update_counts(self.downloads_table.tasks)
        self._show_status_message(tr("main.cancel_waiting.done", count=len(cancelled)))

    def import_urls_file(self) -> None:
        """Import a text file of links and put them into the queue."""
        fname, _ = QFileDialog.getOpenFileName(
            self,
            tr("main.import.pick_title"),
            "",
            tr("main.import.filter"),
        )
        if not fname:
            return
        try:
            links = load_urls_from_text_file(Path(fname))
        except (OSError, ValueError) as exc:
            messages.critical(self, tr("main.import.error_title"), str(exc))
            return

        if not links.urls:
            messages.info(self, tr("main.import.empty_title"), tr("main.import.empty_text"))
            return

        self.start_batch_download(links.urls, ignored=links.ignored)
        if links.left_out:
            messages.warning(
                self,
                tr("main.import.cut_title"),
                tr("main.import.cut_text", limit=MAX_IMPORT_URLS, count=links.left_out),
            )

    def start_batch_download(self, urls: list[str], *, ignored: int = 0) -> None:
        """Put a list of links into the queue; all of them are in the history at once.

        Links that the list repeats and those that already wait or run are left out.
        """
        new_urls = list(dict.fromkeys(complete_url(url.strip()) for url in urls))
        present = self._queued_links()
        new_urls = [url for url in new_urls if url not in present]
        notes = [
            tr(key, count=count)
            for key, count in (
                ("main.import.repeated", len(urls) - len(new_urls)),
                ("main.import.ignored", ignored),
            )
            if count
        ]
        if not new_urls:
            messages.info(self, tr("main.import.nothing_new_title"), "\n".join(notes))
            return
        tasks = self.manager.enqueue(new_urls)
        self.downloads_table.add_tasks(tasks)
        self._enqueue(
            [task.task_id for task in tasks],
            tr("main.queue.starting", count=len(tasks)),
            ". ".join(notes),
        )

    def _queued_links(self) -> set[str]:
        """Return the links that wait or run and are downloaded the way a list is."""
        task_ids = self._waiting_ids
        if self._active_worker is not None and self._active_task_id is not None:
            task_ids.append(self._active_task_id)
        tasks = filter(None, map(self.downloads_table.get_task, task_ids))
        return {task.url for task in tasks if task.requested_mode == "video"}

    def toggle_pause_active(self) -> None:
        """Pause or resume the running download, or start those that wait since last time."""
        if self._active_worker is None and self._held:
            self._continue_held()
            return
        if self._active_worker is None or not self._active_worker.isRunning():
            return
        now_paused = self._active_worker.toggle_pause()
        self._update_command_buttons()
        if self._active_task_id:
            self.manager.set_paused(self._active_task_id, now_paused)
            msg = tr("main.paused_snapshot") if now_paused else tr("main.resuming_snapshot")
            task = self.downloads_table.get_task(self._active_task_id)
            snapshot = ProgressSnapshot(
                task_id=self._active_task_id,
                status=TaskStatus.PAUSED if now_paused else TaskStatus.DOWNLOADING,
                message=msg,
                percent=self._last_snapshot.percent if self._last_snapshot else 0,
                downloaded_bytes=self._active_downloaded,
                total_bytes=task.total_bytes if task is not None else None,
            )
            self._on_worker_progress(snapshot)
        self._show_status_message(tr("main.paused") if now_paused else tr("main.resumed"))

    def _confirm_discard(self, *, restart: bool) -> bool:
        """Ask before throwing away a large downloaded part; small ones go without asking."""
        if self._only_moving or self._active_downloaded < CONFIRM_DISCARD_BYTES:
            return True
        prefix = "main.restart_confirm" if restart else "main.cancel_confirm"
        return messages.confirm_destructive(
            self,
            tr(f"{prefix}_title"),
            tr(f"{prefix}_text", size=format_bytes(self._active_downloaded)),
            confirm_label=tr(f"{prefix}_yes"),
            keep_label=tr("main.confirm_keep"),
        )

    def _still_runs(self, worker: SingleDownloadWorker) -> bool:
        """Tell if a question was answered in time: the queue may have gone on meanwhile."""
        return worker is self._active_worker and worker.isRunning()

    def cancel_active_download(self) -> None:
        """Cancel the running worker and remove temporary staging files."""
        worker = self._active_worker
        if worker is None or not worker.isRunning():
            return
        if not self._confirm_discard(restart=False) or not self._still_runs(worker):
            return
        self._pending_restart = False
        self._was_cancelled = True
        self._switch_commands_off()
        self._show_status_message(tr("main.cancelling"))
        worker.cancel(wipe=True)

    def restart_active_download(self) -> None:
        """Cancel current download, wipe temporary parts, and restart from scratch."""
        worker = self._active_worker
        if worker is None or not worker.isRunning():
            return
        if not self._confirm_discard(restart=True) or not self._still_runs(worker):
            return
        self._pending_restart = True
        self._switch_commands_off()
        self._show_status_message(tr("main.restarting"))
        worker.cancel(wipe=True)

    def _on_worker_progress(self, snapshot_obj: object) -> None:
        if not isinstance(snapshot_obj, ProgressSnapshot):
            return
        snapshot = self._keep_paused(snapshot_obj)
        if snapshot.task_id != self._active_task_id:
            self._active_downloaded = 0
        self._active_downloaded = max(self._active_downloaded, snapshot.downloaded_bytes or 0)
        self._active_task_id = snapshot.task_id
        task = self.downloads_table.get_task(snapshot.task_id)
        if task is None:
            task = self.manager.get_task(snapshot.task_id)
            if task is not None:
                self.refresh_history(
                    select_task_id=None if self._is_reading() else task.task_id
                )
                task = self.downloads_table.get_task(task.task_id) or task
        elif task.status is not snapshot.status or not task.filename:
            # The name and the site of the file become known on the way
            task = self.manager.get_task(snapshot.task_id) or task

        self.downloads_table.apply_live_snapshot(snapshot, task)
        self._last_snapshot = snapshot
        if self.downloads_table.selected_task_id in {None, snapshot.task_id}:
            self.details_panel.apply_live_snapshot(snapshot, task)
        self._show_on_taskbar(snapshot)
        if snapshot.notice:
            self._show_status_message(snapshot.notice)

    def _show_on_taskbar(self, snapshot: ProgressSnapshot) -> None:
        if snapshot.status is TaskStatus.PAUSED or snapshot.is_offline:
            self._taskbar.show(BarState.PAUSED, snapshot.percent)
        elif snapshot.status is TaskStatus.DOWNLOADING and snapshot.total_bytes:
            self._taskbar.show(BarState.NORMAL, snapshot.percent)
        elif snapshot.status in ACTIVE_STATUSES:
            self._taskbar.show(BarState.BUSY)

    def _keep_paused(self, snapshot: ProgressSnapshot) -> ProgressSnapshot:
        """Leave a download paused in the window when news come that it sent before it stopped.

        A link, for example, is checked to the end before the download obeys the pause.
        """
        paused = self._active_worker is not None and self._active_worker.is_paused
        if not paused or snapshot.status not in {TaskStatus.INSPECTING, TaskStatus.DOWNLOADING}:
            return snapshot
        return dataclasses.replace(
            snapshot, status=TaskStatus.PAUSED, message=tr("main.paused_snapshot")
        )

    def _on_single_finished(self, task_obj: object) -> None:
        self._active_worker = None
        if self._pending_close:
            self._keep_for_next_start()
            self.close()
            return
        task = task_obj if isinstance(task_obj, DownloadTask) else None
        task_id = self._active_task_id
        if self._pending_restart and task_id is not None:
            self._pending_restart = False
            self._request_by_link(task_id)
            self.manager.return_to_queue([task_id])
            self._queue.appendleft(task_id)
            self._started_count -= 1
            self._go_on()
            return
        if task_id is not None:
            self._requests.pop(task_id, None)
        if task is not None and task.blocks_queue and self._queue:
            self._hold_queue(task)
            return
        if task is not None:
            self._summary.add(task)
            row = task
            if task.status is TaskStatus.CANCELLED:
                # If the row has a file from before, it is a finished one again
                row = self.manager.get_task(task.task_id) or task
            self.downloads_table.put_task(row)
        if self._queue:
            if task is not None:
                self._tell_between(self._result_text(task))
            self._go_on()
            return
        self._show_stopped(task.task_id if task else None)
        self._taskbar.finish()
        if self._started_count > 1:
            self._report_queue()
        elif task is not None:
            self._report_single(task)

    def _request_by_link(self, task_id: str) -> None:
        """Try again without the browser: what it has got of the file is gone."""
        request = self._requests.get(task_id)
        if request is not None and request.browser_file is not None:
            self._requests[task_id] = dataclasses.replace(request, browser_file=None)

    def _hold_queue(self, task: DownloadTask) -> None:
        """Stop the queue: the next downloads would fail for the same reason."""
        waiting = list(self._queue)
        self._queue.clear()
        if self.manager.saved_data(task.task_id) is SavedData.FINISHED:
            self._summary.add(task)  # The row offers to move the file
        else:
            self._request_by_link(task.task_id)
            self.manager.return_to_queue([task.task_id])
            waiting.insert(0, task.task_id)
        self._held += waiting
        self._show_stopped(task.task_id)
        self._taskbar.finish()
        parts = [
            task.error_message or tr("main.unknown"),
            tr("main.continue.later", count=len(self._held)),
        ]
        if self._summary.total:
            parts.append(self._queue_counts())
        self._report(tr("main.queue.held"), "\n\n".join(parts), is_problem=True)

    def _go_on(self) -> None:
        """Start the next download; the user stays where they are."""
        place = self.focusWidget()
        was_on_button = place is None or place is self._stand_in_focus
        self._stand_in_focus = None
        self.explorer_tree.update_counts(self.downloads_table.tasks)
        if not self._start_next():
            self._show_stopped()
            self._taskbar.finish()
            return
        if was_on_button or self._is_on_command_button():
            self.btn_pause.setFocus()
        self._show_details()

    @staticmethod
    def _result_text(task: DownloadTask) -> str:
        """Say in one sentence how a download has ended."""
        if task.status is TaskStatus.CANCELLED:
            return tr("main.cancelled")
        if task.status not in {TaskStatus.COMPLETED, TaskStatus.SKIPPED}:
            return tr("main.failed", reason=task.error_message or tr("main.unknown"))
        text = tr("main.done", name=task.filename)
        return f"{text}. {task.error_message}" if task.error_message else text

    def _tell_between(self, text: str) -> None:
        """Show a result while the queue goes on; many small files are not all spoken."""
        now = time.monotonic()
        if now - self._last_news_at >= _QUEUE_NEWS_SEC:
            self._last_news_at = now
            self._show_result(text)
        else:
            self.statusBar().showMessage(text, 4000)

    def _report(self, title: str, text: str, *, is_problem: bool) -> None:
        """Show a result in a box, but never on top of what the user is doing."""
        play_ui_sound("error" if is_problem else "success")
        is_typing = self.focusWidget() is self.quick_url_input and self.quick_url_input.text()
        if is_typing or self._is_browsing or QApplication.activeModalWidget() is not None:
            self._show_result(f"{title}. {text}", 15000)
            return
        (messages.warning if is_problem else messages.info)(self, title, text)

    def _report_single(self, task: DownloadTask) -> None:
        """Tell how the only download has ended."""
        if task.status in {TaskStatus.COMPLETED, TaskStatus.SKIPPED}:
            if task.error_message and task.engine is not EngineKind.TURBO:
                title = tr("main.playlist.partial")
                self._show_status_message(title)
                self._report(title, task.error_message, is_problem=True)
                return
            play_ui_sound("success")
        elif task.status is not TaskStatus.CANCELLED:
            play_ui_sound("error")
            if self.downloads_table.selected_task_id == task.task_id:
                self.details_panel.set_expanded(True)
        self._show_result(self._result_text(task))

    def _queue_counts(self) -> str:
        """Return the results of the queue, one in a line."""
        summary = self._summary
        report = tr(
            "main.queue.report",
            total=summary.total,
            success=summary.success,
            skipped=summary.skipped,
            failed=summary.failed,
        )
        for key, count in (
            ("main.queue.cancelled", summary.cancelled_items),
            ("main.queue.partial", summary.partial),
            ("main.queue.unverified", summary.unverified),
        ):
            if count:
                report += "\n" + tr(key, count=count)
        return report

    def _report_queue(self) -> None:
        """Tell how the downloads of the queue have ended."""
        is_problem = self._summary.failed > 0 or self._summary.partial > 0
        title = tr("main.queue.with_errors" if is_problem else "main.queue.done")
        self._report(title, self._queue_counts(), is_problem=is_problem)

    def _on_worker_failed(self, error_msg: str) -> None:
        self._active_worker = None
        self._pending_restart = False
        if self._pending_close:
            self.close()
            return
        self._requests.pop(self._active_task_id or "", None)
        if self._queue:
            self._summary.failed += 1
            self._tell_between(error_msg)
            self._go_on()
            return
        self._show_stopped()
        self._taskbar.finish()
        self._report(tr("main.worker_failed_title"), error_msg, is_problem=True)

    def open_settings(self, section: int = 0, parent: QWidget | None = None) -> None:
        """Show the settings window and apply the result when the user presses OK.

        A running download goes on with the folder and the threads that it has.
        """
        dialog = SettingsDialog(
            self.manager.settings,
            default_paths=self.manager.default_paths,
            clear_browser=self._clear_browser,
            section=section,
            parent=parent or self,
        )
        if messages.run_dialog(dialog) != SettingsDialog.DialogCode.Accepted:
            return
        new_settings = dialog.result_settings
        if new_settings is None:
            return
        old = self.manager.settings
        language_changed = new_settings.language != old.language
        theme_changed = new_settings.theme != old.theme
        downloads_changed = (
            new_settings.threads,
            new_settings.video_dir,
            new_settings.music_dir,
            new_settings.files_dir,
        ) != (old.threads, old.video_dir, old.music_dir, old.files_dir)
        try:
            self.manager.apply_settings(new_settings)
        except sqlite3.Error as exc:
            self._report_unchanged(tr("settings.not_saved_title"), exc)
            return
        if self._browser is not None:
            self._browser.apply_settings()
        app = QApplication.instance()
        if theme_changed and isinstance(app, QApplication):
            apply_app_theme(app, new_settings.theme)
        self.explorer_tree.set_paths(self.manager.paths)
        self._refresh_environment_status()
        self._show_result(
            tr("settings.saved_for_next")
            if downloads_changed and self.is_downloading
            else tr("settings.saved_status")
        )
        if language_changed and messages.ask_yes_no(
            self,
            tr("settings.language.restart_title"),
            tr("settings.language.restart_text"),
            default_yes=True,
        ):
            self.restart_requested = True
            if not self.close() and not self._pending_close:
                self.restart_requested = False  # The running download was more important

    def open_components(self) -> None:
        """Show yt-dlp, FFmpeg and Deno with their update and reinstall actions."""
        if self.is_downloading:
            # Reinstalling would replace ffmpeg.exe/deno.exe while a download uses them
            messages.info(self, tr("settings.busy_title"), tr("components.busy_text"))
            return
        dialog = ComponentsDialog(self.manager, self)
        messages.run_dialog(dialog)
        self._refresh_environment_status()
        if dialog.restart_requested:
            self.restart_requested = True
            self.close()

    def report_start(self) -> None:
        """Tell what the user has to know after the start, one message after another."""
        self.report_history_recovery()
        self.report_ytdlp_update_failure()
        threading.Thread(target=self._look_for_folders, daemon=True).start()
        self.offer_to_continue()

    def _look_for_folders(self) -> None:
        """Look, in a thread, if the disks of the chosen folders are connected."""
        chosen = self.manager.settings
        try:
            missing = unreachable_folder(
                (chosen.video_dir, chosen.music_dir, chosen.files_dir)
            )
            if missing is not None:
                self._folder_missing.emit(str(missing))
        except (OSError, RuntimeError) as exc:  # RuntimeError: the window is closed
            logger.info("The folders were not checked: %s", exc)

    def _on_folder_missing(self, path: str) -> None:
        self._show_status_message(tr("storage.error.folder_unavailable", path=path), 15000)

    def offer_to_continue(self) -> None:
        """Ask whether to go on with the downloads that the last run has left."""
        interrupted = self.manager.interrupted_task_ids
        count = len(self._held) + len(interrupted)
        if count == 0 or self._active_worker is not None:
            return
        goes_on = messages.ask_yes_no(
            self,
            tr("main.continue.title"),
            tr("main.continue.text", count=count),
            default_yes=True,
        )
        returned = self.manager.return_to_queue(interrupted)
        self.downloads_table.add_tasks(returned)
        self._held[:0] = [task.task_id for task in returned]
        if goes_on:
            self._continue_held()
            return
        self.explorer_tree.update_counts(self.downloads_table.tasks)
        self._update_command_buttons()
        self._show_status_message(tr("main.continue.later", count=len(self._held)))

    def _continue_held(self) -> None:
        held, self._held = self._held, []
        self._enqueue(held, tr("main.queue.starting", count=len(held)))

    def report_history_recovery(self) -> None:
        """Tell the user that the history file was damaged or lost and what replaced it."""
        database = self.manager.db
        if database.recovery is None:
            return
        if database.recovery is DatabaseRecovery.STARTED_EMPTY:
            key = "main.recovery.empty"
        elif database.damaged_copy is None:
            key = "main.recovery.lost"
        else:
            key = "main.recovery.from_backup"
        messages.warning(
            self, tr("main.recovery.title"), tr(key, path=database.damaged_copy or "")
        )

    def report_ytdlp_update_failure(self) -> None:
        """Tell the user if a yt-dlp update failed to load and was switched off at startup."""
        loaded = ytdlp_update.loaded_update_version()
        logger.info("yt-dlp in use: %s", f"update {loaded}" if loaded else "bundled version")
        failed = ytdlp_update.failed_update_version()
        if failed is None:
            return
        logger.error("yt-dlp update %s failed to load; the bundled version is in use.", failed)
        messages.warning(
            self,
            tr("components.failed_update_title"),
            tr("components.failed_update_text", version=failed),
        )

    def announce_new_version(self, version: str) -> None:
        """Show and speak that a newer version exists, without interrupting the user."""
        text = tr("main.update.available", version=version)
        self.lbl_update.setText(text)
        self.btn_update_now.setAccessibleDescription(text)
        self.update_bar.setVisible(True)
        announce(self, text)

    def check_updates_at_start(self) -> None:
        """Report a version that is already known, else ask the site once a day.

        Runs in the background. Without a connection it stays silent and tries again at the
        next start; the menu command reports errors.
        """
        if not updates_available() or not self.manager.settings.check_updates:
            return
        known = known_newer_version(self.manager.db)
        if known is not None:
            self.announce_new_version(known)
        elif start_check_due(self.manager.db, datetime.now(UTC)):
            config = self.manager.config
            worker = ComponentTaskWorker(
                lambda _progress, monitor: AppUpdater(config=config, monitor=monitor).check()
            )
            worker.finished_ok.connect(self._on_start_check_done)
            self._update_worker = worker
            worker.start()

    def _on_start_check_done(self, offer: object) -> None:
        self._update_worker = None
        version = offer.version if isinstance(offer, AppUpdateInfo) else None
        remember_check(self.manager.db, version, datetime.now(UTC))
        if version is not None:
            self.announce_new_version(version)

    def open_app_update(self) -> None:
        """Check for a new program version and install it."""
        if self.is_downloading:
            messages.info(self, tr("settings.busy_title"), tr("app_update.busy_text"))
            return
        # The command and the button both ask for a check, so it starts at once
        dialog = AppUpdateDialog(self.manager.config, self, check_now=True)
        messages.run_dialog(dialog)
        if dialog.checked:
            remember_check(self.manager.db, dialog.found_version, datetime.now(UTC))
            if dialog.found_version is None:
                self.update_bar.setVisible(False)
        if dialog.installer_started:
            # The installer replaces the program's files and starts the new version itself
            self.close()

    def open_help(self) -> None:
        """Open the user guide (F1)."""
        open_help(self, TOPIC_START)

    def open_about(self) -> None:
        """Show the About window."""
        messages.run_dialog(AboutDialog(self))

    def _on_tree_filter_changed(self, raw_key: str) -> None:
        try:
            key = TreeFilterKey(raw_key)
        except ValueError:
            key = TreeFilterKey.ALL
        self.downloads_table.set_filter(key)

    def _on_folder_opened(self, folder_path: str) -> None:
        self._show_status_message(tr("main.folder_opened", path=folder_path))

    def _on_task_selected(self, task_id: str) -> None:
        del task_id
        self._show_details()

    def _on_table_pause_requested(self, task_id: str) -> None:
        if self.is_downloading and task_id == self._active_task_id:
            self.toggle_pause_active()

    def open_task_file(self, task_id: str) -> None:
        """Open a completed downloaded file with its default Windows application."""
        task = self.downloads_table.get_task(task_id) or self.manager.get_task(task_id)
        if task is None:
            return
        is_finished = task.status in {TaskStatus.COMPLETED, TaskStatus.SKIPPED}
        has_file = task.target_path is not None and task.target_path.is_file()
        if task.target_path is None or not (is_finished or has_file):
            self._show_status_message(tr("main.no_file"))
            return
        if not has_file:
            messages.warning(
                self,
                tr("main.file_missing_title"),
                tr("main.file_missing_text", path=task.target_path),
            )
            return
        if can_run_code(task.target_path):
            confirmed = messages.confirm_destructive(
                self,
                tr("main.risky_title"),
                tr(
                    "main.risky_text",
                    name=task.target_path.name,
                    source=task.site_key or tr("main.unknown_source"),
                ),
                confirm_label=tr("table.menu.open"),
                keep_label=tr("settings.cancel"),
            )
            if not confirmed:
                return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(task.target_path.resolve())))
        self._show_status_message(tr("main.file_opened", name=task.target_path.name))

    def reveal_task_folder(self, task_id: str) -> None:
        """Open the folder containing the downloaded file in Windows Explorer."""
        task = self.downloads_table.get_task(task_id) or self.manager.get_task(task_id)
        if task is None or task.target_path is None:
            return
        folder = task.target_path.parent
        if open_folder_in_explorer(folder):
            self._show_status_message(tr("main.folder_opened", path=folder))
        else:
            self._report_missing_folder(str(folder))

    def _report_missing_folder(self, path: str) -> None:
        messages.warning(
            self, tr("main.folder_missing_title"), tr("main.folder_missing_text", path=path)
        )

    def retry_task_by_id(self, task_id: str) -> None:
        """Download a finished or failed task from the history table once more."""
        task = self.downloads_table.get_task(task_id) or self.manager.get_task(task_id)
        if task is not None:
            self._continue_task(task)

    def _continue_task(
        self, task: DownloadTask, *, link: str | None = None, folder: Path | None = None
    ) -> None:
        """Start a download that uses the row of a task and what it has already downloaded."""
        self.start_single_download(self._request_again(task, link=link, folder=folder))

    def continue_with_new_link(self, task_id: str) -> None:
        """Ask for another link to a partly downloaded file and go on with it."""
        task = self.downloads_table.get_task(task_id)
        if self.is_downloading or task is None:
            return
        dialog = NewLinkDialog(task, self.manager.saved_bytes(task_id), parent=self)
        if messages.run_dialog(dialog) == NewLinkDialog.DialogCode.Accepted:
            self._continue_task(task, link=dialog.link)

    def save_task_elsewhere(self, task_id: str) -> None:
        """Ask for a folder and move there a file that did not get into its own."""
        task = self.downloads_table.get_task(task_id)
        if self.is_downloading or task is None:
            return
        start = get_category_root_dir(self.manager.paths, task.category)
        chosen = QFileDialog.getExistingDirectory(
            self,
            tr("main.save_elsewhere_title", name=task.filename),
            str(start if start.is_dir() else Path.home()),
        )
        if not chosen:
            return
        try:
            folder = validate_download_folder(
                Path(chosen), data_dir=self.manager.paths.data_dir
            )
        except SettingsError as exc:
            messages.warning(self, tr("settings.folder.invalid_title"), str(exc))
            return
        self._continue_task(task, folder=folder)

    def copy_task_sha256(self, task_id: str) -> None:
        """Copy the verified SHA-256 hash of a completed file to the clipboard."""
        task = self.downloads_table.get_task(task_id) or self.manager.get_task(task_id)
        clipboard = QApplication.clipboard()
        if task is None or not task.sha256 or clipboard is None:
            return
        clipboard.setText(task.sha256)
        self._show_status_message(tr("main.sha_copied"))

    def copy_task_url(self, task_id: str) -> None:
        """Copy the source URL of a task to the clipboard."""
        task = self.downloads_table.get_task(task_id) or self.manager.get_task(task_id)
        clipboard = QApplication.clipboard()
        if task is None or clipboard is None:
            return
        clipboard.setText(task.url)
        self._show_status_message(tr("main.url_copied"))

    def delete_task_by_id(self, task_id: str) -> None:
        """Remove a non-active task entry from SQLite history (keeps files on disk)."""
        if self.is_downloading and task_id == self._active_task_id:
            return
        task = self.downloads_table.get_task(task_id) or self.manager.get_task(task_id)
        name = (task.filename or task.url) if task is not None else task_id
        saved = self.manager.saved_bytes(task_id)
        if not messages.confirm_destructive(
            self,
            tr("main.delete_title"),
            tr("main.delete_text_saved", name=name, size=format_bytes(saved))
            if saved
            else tr("main.delete_text", name=name),
            confirm_label=tr("table.menu.delete"),
            keep_label=tr("settings.cancel"),
            icon=messages.Icon.Question,
        ):
            return
        if task_id == self._active_task_id and self._active_worker is not None:
            return  # Its turn came while the question was open
        self._forget_waiting([task_id])
        try:
            self.manager.delete_task(task_id)
        except sqlite3.Error as exc:
            self._report_unchanged(tr("main.history_failed_title"), exc)
            return
        self.refresh_history()
        self._show_status_message(tr("main.deleted_saved" if saved else "main.deleted"))

    def clear_finished_history(self) -> None:
        """Clear all completed, skipped, cancelled, and failed rows from SQLite."""
        if self.is_downloading:
            return
        saved = self.manager.saved_bytes()
        if not messages.confirm_destructive(
            self,
            tr("main.clear_title"),
            tr("main.clear_text_saved", size=format_bytes(saved))
            if saved
            else tr("main.clear_text"),
            confirm_label=tr("main.clear_title"),
            keep_label=tr("settings.cancel"),
            icon=messages.Icon.Question,
        ):
            return
        try:
            removed = self.manager.clear_finished()
        except sqlite3.Error as exc:
            self._report_unchanged(tr("main.history_failed_title"), exc)
            return
        self.refresh_history()
        self._show_status_message(tr("main.cleared", count=removed))

    def _report_unchanged(self, title: str, exc: sqlite3.Error) -> None:
        """Tell why the history or the settings could not be changed."""
        logger.error("The history file was not changed: %s", exc)
        messages.critical(self, title, describe_error(exc))

    def closeEvent(self, event: QCloseEvent) -> None:
        """Ensure active background workers stop safely before closing the window."""
        if self._update_worker is not None:
            self._update_worker.finished_ok.disconnect(self._on_start_check_done)
            self._update_worker.cancel()
            self._update_worker = None
        save_place(self, self.manager.db, _GEOMETRY_KEY)
        if self._active_worker is None and self._gets_files and not self._confirm_exit():
            event.ignore()
            return
        if self._active_worker is not None and self._active_worker.isRunning():
            if not self._confirm_exit():
                event.ignore()
                return
            if self._active_worker is None:
                # The download finished while the question was open
                self._end(event)
                return

            self._pending_restart = False
            self._pending_close = True
            self._switch_commands_off()
            self._show_status_message(tr("main.closing"))
            # Keep partial data so "Скачать заново" can resume after the next launch
            self._active_worker.cancel(wipe=False)
            request = self._active_request
            file = request.browser_file if request is not None else None
            if file is not None and file.is_active:
                file.discard()  # The browser could not be told while the window waits below

            if self._active_worker.wait(2500):
                self._keep_for_next_start()
                self._end(event)
            else:
                event.ignore()
            return

        self._end(event)

    @property
    def _gets_files(self) -> bool:
        """Tell if the browser still gets a file for a row that waits."""
        files = (request.browser_file for request in self._requests.values())
        return any(file is not None and file.is_active for file in files)

    def _confirm_exit(self) -> bool:
        return messages.confirm_destructive(
            self,
            tr("main.busy_title"),
            tr("main.close_busy_text"),
            confirm_label=tr("main.close_busy_yes"),
            keep_label=tr("main.confirm_keep"),
        )

    def _end(self, event: QCloseEvent) -> None:
        self._drop_link_check()
        for request in self._requests.values():
            if request.browser_file is not None:
                request.browser_file.keep()
        if self._browser is not None:
            self._browser.close()
        for browser in list(self._former_browsers):
            browser.stop_files()
            self._forget_browser(browser)
        self._login.close()
        self._taskbar.release()
        self._awake.hold(False)
        if self._owns_manager:
            self.manager.close()
        event.accept()

    def _keep_for_next_start(self) -> None:
        """Let the download that the exit has stopped wait in its place of the queue."""
        request, task_id = self._active_request, self._active_task_id
        task = self.manager.get_task(task_id) if task_id else None
        if task is None or request is None or self._was_cancelled or request.folder is not None:
            return
        # A new link that has not been checked yet is not in the history
        is_same_link = task.url == complete_url(request.url.strip())
        if task.status is TaskStatus.CANCELLED and is_same_link:
            self.manager.return_to_queue([task.task_id])


def _install_crash_handlers() -> None:
    """Log unexpected exceptions and show them instead of letting Qt abort silently."""

    def _report(
        exc_type: type[BaseException],
        exc_value: BaseException,
        exc_tb: TracebackType | None,
    ) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        logger.critical(
            "Unhandled exception:\n%s",
            "".join(traceback.format_exception(exc_type, exc_value, exc_tb)),
        )
        on_ui_thread = threading.current_thread() is threading.main_thread()
        if QApplication.instance() is not None and on_ui_thread:
            messages.critical(
                None,
                tr("main.crash_title"),
                tr("main.crash_text", error=f"{exc_type.__name__}: {exc_value}"),
            )

    def _thread_hook(args: threading.ExceptHookArgs) -> None:
        if args.exc_value is not None:
            _report(args.exc_type, args.exc_value, args.exc_traceback)

    sys.excepthook = _report
    threading.excepthook = _thread_hook


def _acquire_single_instance_lock() -> QLockFile | None:
    """Return a held lock, or None when another UniLoad Pro instance already runs.

    Raises OSError if the lock file cannot be made at all.

    Two instances would share one database and staging folder: the second one would mark
    the first one's running downloads as interrupted at startup.
    """
    path = get_local_data_dir() / _LOCK_FILE_NAME
    lock = QLockFile(str(path))
    lock.setStaleLockTime(0)  # Stale only if the owning process is gone (crash)
    if lock.tryLock(100):
        return lock
    if lock.error() is QLockFile.LockError.LockFailedError and not lock.getLockInfo()[0]:
        # A power cut leaves the file empty, and Qt cannot tell that its owner is gone.
        # Windows does not delete the file of a program that runs.
        with suppress(OSError):
            path.unlink()
        if lock.tryLock(100):
            return lock
    if lock.error() is not QLockFile.LockError.LockFailedError:
        raise PermissionError(tr("main.data_folder_failed", path=path.parent))
    return None


def install_qt_translator(app: QApplication, language: str) -> QTranslator | None:
    """Translate Qt's own texts (Yes/No buttons, file dialogs) into the interface language."""
    if language == "en":
        return None
    translator = QTranslator(app)
    folder = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    if translator.load(f"qtbase_{language}", folder):
        app.installTranslator(translator)
        return translator
    logger.warning("Qt translation qtbase_%s not found in %s.", language, folder)
    return None


def resolve_interface_language(manager: DownloadManager) -> str:
    """Return the stored language.

    On the first launch store the language chosen in the installer, or else the Windows
    display language.
    """
    stored = manager.settings.language
    if stored is not None:
        return set_language(stored)
    from_installer = installer_language()
    source = "the installer" if from_installer else "Windows"
    detected = set_language(from_installer or detect_windows_language())
    try:
        manager.apply_settings(dataclasses.replace(manager.settings, language=detected))
    except sqlite3.Error as exc:  # The next start chooses it again
        logger.warning("The interface language was not stored: %s", exc)
    logger.info("First launch: interface language set to %s from %s.", detected, source)
    return detected


def _open_manager(app: QApplication) -> DownloadManager | None:
    """Open the history and settings; if that fails, tell why the program does not start."""
    try:
        return DownloadManager()
    except (sqlite3.Error, OSError) as exc:
        logger.exception("The program cannot start.")
        install_qt_translator(app, active_language())
        messages.critical(None, APP_NAME, tr("main.start_failed", reason=describe_error(exc)))
        return None


def _relaunch_application() -> None:
    """Start a fresh copy of the program (used after the interface language changes)."""
    if getattr(sys, "frozen", False):
        command = [sys.executable, *sys.argv[1:]]
    else:
        command = [sys.executable, *sys.argv]
    try:
        # Fixed argv of this very program, no shell
        subprocess.Popen(command, close_fds=True)  # nosec B603
    except OSError as exc:
        logger.error("Could not restart UniLoad Pro: %s", exc)


def run_v13_ui() -> int:
    """Launch the isolated UniLoad Pro v13 Explorer-style UI."""
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    apply_app_icon(app)
    apply_app_theme(app)
    # Until the stored choice is read, speak the language of Windows
    set_language(detect_windows_language())

    try:
        instance_lock = _acquire_single_instance_lock()
    except OSError as exc:
        logger.error("The lock file cannot be made: %s", exc)
        install_qt_translator(app, active_language())
        messages.critical(None, APP_NAME, tr("main.start_failed", reason=str(exc)))
        return 1
    if instance_lock is None:
        install_qt_translator(app, active_language())
        messages.warning(None, APP_NAME, tr("main.already_running"))
        return 1

    _install_crash_handlers()
    restart = False
    try:
        opened = _open_manager(app)
        if opened is None:
            return 1
        with opened as manager:
            language = resolve_interface_language(manager)
            apply_app_theme(app, manager.settings.theme)
            follow_windows_theme(app)
            # The translator is parented to the application, so it lives as long as it does
            install_qt_translator(app, language)
            window = UniLoadV13Window(manager, owns_manager=False)
            window.show()
            threading.Thread(target=remove_old_installers, daemon=True).start()
            QTimer.singleShot(0, window.report_start)
            # A little later, so that a screen reader has finished with the new window
            QTimer.singleShot(_START_CHECK_DELAY_MS, window.check_updates_at_start)
            exit_code = app.exec()
            restart = window.restart_requested
            # Link probes started from the "new download" dialog may still be running
            if not wait_for_running_workers(timeout_ms=3000):
                logger.warning("Link inspection still running at exit; forcing shutdown.")
                manager.close()
                instance_lock.unlock()
                if restart:
                    _relaunch_application()
                os._exit(exit_code)
            return exit_code
    finally:
        instance_lock.unlock()
        # Only after the lock is released, or the new copy would find itself "already running"
        if restart:
            _relaunch_application()


if __name__ == "__main__":
    sys.exit(run_v13_ui())

"""Settings window: a section list on the left and the section's page on the right.

The dialog only edits a copy of AppSettings; the main window applies the result through
DownloadManager.apply_settings. New sections (language, theme, engines) plug in as pages.
"""

from __future__ import annotations

import dataclasses
import os
from collections.abc import Callable
from pathlib import Path
from typing import Final

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from uniload_core.config import (
    DEFAULT_THREADS,
    MAX_MEDIA_FRAGMENT_THREADS,
    MAX_THREADS,
    MIN_THREADS,
    THREADS_WARNING_THRESHOLD,
)
from uniload_core.i18n import (
    LANGUAGE_NATIVE_NAMES,
    active_language,
    supported_languages,
    tr,
)
from uniload_core.models import MediaCategory
from uniload_core.settings import (
    THEME_MODES,
    AppSettings,
    SettingsError,
    normalize_theme,
    validate_download_folder,
)
from uniload_core.storage import AppPaths, get_category_root_dir
from uniload_core.web_address import SEARCH_ENGINES, normalize_home_page
from uniload_ui import messages
from uniload_ui.help_window import (
    SETTINGS_TOPICS,
    TOPIC_BROWSER_SETTINGS,
    install_help_key,
)
from uniload_ui.theme import apply_windows_frame, scaled
from uniload_ui.widgets import ChoiceBox, FlowLayout, fit_dialog, scroll_page

_FOLDER_TEXT_KEYS: dict[MediaCategory, str] = {
    MediaCategory.VIDEO: "video",
    MediaCategory.AUDIO: "music",
    MediaCategory.FILE: "files",
}


# The place of a page in the list of sections
SECTION_BROWSER: Final[int] = SETTINGS_TOPICS.index(TOPIC_BROWSER_SETTINGS)


def _same_folder(first: Path, second: Path) -> bool:
    """Compare two folder paths the way Windows does (case-insensitive, normalised)."""
    return os.path.normcase(os.path.normpath(first)) == os.path.normcase(
        os.path.normpath(second)
    )


class _FolderRow:
    """Widgets and pending value for one download folder (None = Windows default)."""

    def __init__(
        self,
        dialog: SettingsDialog,
        grid: QGridLayout,
        row: int,
        category: MediaCategory,
        current: Path | None,
    ) -> None:
        self._dialog = dialog
        self.category = category
        self.value: Path | None = current
        text_key = _FOLDER_TEXT_KEYS[category]
        self._name = tr(f"settings.folder.{text_key}.name")
        self._default_hint = tr(f"settings.folder.default_hint.{text_key}")

        label = QLabel(tr(f"settings.folder.{text_key}"))
        self.path_edit = QLineEdit()
        self.path_edit.setReadOnly(True)
        self.path_edit.setAccessibleName(tr("settings.folder.path_accessible", name=self._name))
        label.setBuddy(self.path_edit)

        self.btn_browse = QPushButton(tr("settings.folder.browse"))
        # Three equal buttons on the page: the name keeps the visible text and adds the folder
        self.btn_browse.setAccessibleName(
            f"{self.btn_browse.text()} "
            + tr("settings.folder.browse_accessible", name=self._name)
        )
        self.btn_browse.clicked.connect(self._browse)

        self.btn_reset = QPushButton(tr("settings.reset_default"))
        self.btn_reset.setAccessibleName(
            tr("settings.folder.reset_accessible", name=self._name)
        )
        self.btn_reset.clicked.connect(self._reset)

        self.hint = QLabel()
        self.hint.setObjectName("MutedText")
        self.hint.setWordWrap(True)

        # Label on its own line so the path field gets the full width
        base = row * 3
        grid.addWidget(label, base, 0, 1, 3)
        grid.addWidget(self.path_edit, base + 1, 0)
        grid.addWidget(self.btn_browse, base + 1, 1)
        grid.addWidget(self.btn_reset, base + 1, 2)
        grid.addWidget(self.hint, base + 2, 0, 1, 3)
        self.refresh()

    def effective_path(self) -> Path:
        """Return the folder downloads of this category will go to."""
        if self.value is not None:
            return self.value
        return get_category_root_dir(self._dialog.default_paths, self.category)

    def refresh(self) -> None:
        self.path_edit.setText(str(self.effective_path()))
        hint = self._default_hint if self.value is None else tr("settings.folder.custom_hint")
        self.hint.setText(hint)
        self.path_edit.setAccessibleDescription(hint)
        self.btn_reset.setEnabled(self.value is not None)

    def _browse(self) -> None:
        start = self.effective_path()
        chosen = QFileDialog.getExistingDirectory(
            self._dialog,
            tr("settings.folder.pick_title", name=self._name),
            str(start if start.is_dir() else Path.home()),
        )
        if not chosen:
            return
        try:
            resolved = validate_download_folder(
                Path(chosen), data_dir=self._dialog.default_paths.data_dir
            )
        except SettingsError as exc:
            messages.warning(self._dialog, tr("settings.folder.invalid_title"), str(exc))
            return
        default_root = get_category_root_dir(self._dialog.default_paths, self.category)
        # Picking the Windows default again keeps following it if Windows moves it later
        self.value = None if _same_folder(resolved, default_root) else resolved
        self.refresh()

    def _reset(self) -> None:
        self.value = None
        self.refresh()
        self.btn_browse.setFocus()


class SettingsDialog(QDialog):
    """Modal settings editor returning a new AppSettings on acceptance."""

    def __init__(
        self,
        settings: AppSettings,
        *,
        default_paths: AppPaths,
        clear_browser: Callable[[QWidget], None] | None = None,
        section: int = 0,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._original = settings
        self._clear_browser = clear_browser
        self.default_paths = default_paths
        self._result: AppSettings | None = None

        self.setWindowTitle(tr("settings.title"))
        self.setModal(True)
        self._build_ui()
        self.section_list.setCurrentRow(section)
        fit_dialog(self, 760, 500)
        install_help_key(self, lambda: SETTINGS_TOPICS[max(0, self.section_list.currentRow())])
        apply_windows_frame(self)

    @property
    def result_settings(self) -> AppSettings | None:
        """Return the edited settings after OK, or None when cancelled."""
        return self._result

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(14)

        body = QHBoxLayout()
        body.setSpacing(14)

        self.section_list = QListWidget()
        self.section_list.setObjectName("SettingsSections")
        self.section_list.setAccessibleName(tr("settings.sections.accessible"))
        self.section_list.setFixedWidth(scaled(170))
        body.addWidget(self.section_list)

        self.pages = QStackedWidget()
        body.addWidget(self.pages, 1)
        root.addLayout(body, 1)

        self._add_page(tr("settings.section.language"), self._build_language_page())
        self._add_page(tr("settings.section.appearance"), self._build_appearance_page())
        self._add_page(tr("settings.section.downloads"), self._build_downloads_page())
        self._add_page(tr("settings.section.folders"), self._build_folders_page())
        self._add_page(tr("settings.section.browser"), self._build_browser_page())
        self._add_page(tr("settings.section.updates"), self._build_updates_page())
        self.section_list.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.section_list.setCurrentRow(0)

        footer = QHBoxLayout()
        footer.addStretch(1)
        self.btn_ok = QPushButton(tr("settings.ok"))
        self.btn_ok.setObjectName("PrimaryButton")
        self.btn_ok.setDefault(True)
        self.btn_ok.clicked.connect(self._accept)
        self.btn_cancel = QPushButton(tr("settings.cancel"))
        self.btn_cancel.clicked.connect(self.reject)
        footer.addWidget(self.btn_ok)
        footer.addWidget(self.btn_cancel)
        root.addLayout(footer)

        self.setTabOrder(self.section_list, self.combo_language)
        self.setTabOrder(self.combo_language, self.combo_theme)
        self.setTabOrder(self.combo_theme, self.spin_threads)
        self.setTabOrder(self.spin_threads, self.btn_threads_default)
        last: QWidget = self.btn_threads_default
        for folder_row in self.folder_rows:
            self.setTabOrder(last, folder_row.path_edit)
            self.setTabOrder(folder_row.path_edit, folder_row.btn_browse)
            self.setTabOrder(folder_row.btn_browse, folder_row.btn_reset)
            last = folder_row.btn_reset
        for widget in (
            self.edit_home_page,
            self.combo_search,
            self.check_shares_login,
            self.check_saves_passwords,
            self.btn_clear_browser,
            self.check_updates,
        ):
            self.setTabOrder(last, widget)
            last = widget
        self.setTabOrder(self.check_updates, self.btn_ok)
        self.setTabOrder(self.btn_ok, self.btn_cancel)

    def _add_page(self, title: str, page: QWidget) -> None:
        self.section_list.addItem(title)
        self.pages.addWidget(scroll_page(page))

    @staticmethod
    def _page_frame() -> tuple[QFrame, QVBoxLayout]:
        frame = QFrame()
        frame.setObjectName("CardSurface")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        return frame, layout

    def _build_language_page(self) -> QWidget:
        frame, layout = self._page_frame()

        heading = QLabel(tr("settings.section.language"))
        heading.setObjectName("SectionHeading")
        layout.addWidget(heading)

        row = QHBoxLayout()
        label = QLabel(tr("settings.language.label"))
        self.combo_language = ChoiceBox()
        self.combo_language.setAccessibleName(tr("settings.language.accessible"))
        label.setBuddy(self.combo_language)
        current = self._original.language or active_language()
        for code in supported_languages():
            self.combo_language.addItem(LANGUAGE_NATIVE_NAMES[code], code)
            if code == current:
                self.combo_language.setCurrentIndex(self.combo_language.count() - 1)
        row.addWidget(label)
        row.addWidget(self.combo_language)
        row.addStretch(1)
        layout.addLayout(row)

        hint = QLabel(tr("settings.language.hint"))
        hint.setObjectName("MutedText")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addStretch(1)
        return frame

    def _build_appearance_page(self) -> QWidget:
        frame, layout = self._page_frame()

        heading = QLabel(tr("settings.section.appearance"))
        heading.setObjectName("SectionHeading")
        layout.addWidget(heading)

        row = QHBoxLayout()
        label = QLabel(tr("settings.theme.label"))
        self.combo_theme = ChoiceBox()
        self.combo_theme.setAccessibleName(tr("settings.theme.accessible"))
        label.setBuddy(self.combo_theme)
        for mode in THEME_MODES:
            self.combo_theme.addItem(tr(f"settings.theme.{mode}"), mode)
        self.combo_theme.setCurrentIndex(
            max(0, self.combo_theme.findData(normalize_theme(self._original.theme)))
        )
        row.addWidget(label)
        row.addWidget(self.combo_theme)
        row.addStretch(1)
        layout.addLayout(row)

        hint = QLabel(tr("settings.theme.hint"))
        hint.setObjectName("MutedText")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addStretch(1)
        return frame

    def _build_downloads_page(self) -> QWidget:
        frame, layout = self._page_frame()

        heading = QLabel(tr("settings.section.downloads"))
        heading.setObjectName("SectionHeading")
        layout.addWidget(heading)

        row = FlowLayout()  # Wraps when large text does not fit on one line
        label = QLabel(tr("settings.threads.label"))
        self.spin_threads = QSpinBox()
        self.spin_threads.setRange(MIN_THREADS, MAX_THREADS)
        self.spin_threads.setValue(self._original.threads)
        self.spin_threads.setAccessibleName(
            tr("settings.threads.accessible", min=MIN_THREADS, max=MAX_THREADS)
        )
        label.setBuddy(self.spin_threads)
        self.btn_threads_default = QPushButton(tr("settings.reset_default"))
        self.btn_threads_default.setAccessibleName(tr("settings.threads.reset_accessible"))
        self.btn_threads_default.clicked.connect(
            lambda: self.spin_threads.setValue(DEFAULT_THREADS)
        )
        row.addWidget(label)
        row.addWidget(self.spin_threads)
        row.addWidget(self.btn_threads_default)
        layout.addLayout(row)

        hint = QLabel(tr("settings.threads.hint", default=DEFAULT_THREADS))
        hint.setObjectName("MutedText")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.lbl_threads_warning = QLabel(
            tr(
                "settings.threads.warning",
                threshold=THREADS_WARNING_THRESHOLD,
                media_max=MAX_MEDIA_FRAGMENT_THREADS,
            )
        )
        self.lbl_threads_warning.setObjectName("WarningText")
        self.lbl_threads_warning.setWordWrap(True)
        layout.addWidget(self.lbl_threads_warning)

        single = QLabel(tr("settings.threads.single_thread_sites"))
        single.setObjectName("MutedText")
        single.setWordWrap(True)
        layout.addWidget(single)
        layout.addStretch(1)

        self.spin_threads.valueChanged.connect(self._update_threads_warning)
        self._update_threads_warning(self.spin_threads.value())
        return frame

    def _update_threads_warning(self, value: int) -> None:
        high = value > THREADS_WARNING_THRESHOLD
        self.lbl_threads_warning.setVisible(high)
        # Screen readers announce the description with the field, so the warning is heard
        self.spin_threads.setAccessibleDescription(
            self.lbl_threads_warning.text() if high else ""
        )

    def _build_folders_page(self) -> QWidget:
        frame, layout = self._page_frame()

        heading = QLabel(tr("settings.section.folders"))
        heading.setObjectName("SectionHeading")
        layout.addWidget(heading)

        intro = QLabel(tr("settings.folders.intro"))
        intro.setObjectName("MutedText")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(0, 1)
        self.folder_rows: list[_FolderRow] = [
            _FolderRow(self, grid, idx, category, self._original.folder_for(category))
            for idx, category in enumerate(
                (MediaCategory.VIDEO, MediaCategory.AUDIO, MediaCategory.FILE)
            )
        ]
        layout.addLayout(grid)
        layout.addStretch(1)
        return frame

    def _build_browser_page(self) -> QWidget:
        frame, layout = self._page_frame()

        heading = QLabel(tr("settings.section.browser"))
        heading.setObjectName("SectionHeading")
        layout.addWidget(heading)

        label = QLabel(tr("settings.browser.home"))
        self.edit_home_page = QLineEdit(self._original.home_page)
        self.edit_home_page.setAccessibleDescription(tr("settings.browser.home.hint"))
        label.setBuddy(self.edit_home_page)
        layout.addWidget(label)
        layout.addWidget(self.edit_home_page)
        self._add_hint(layout, tr("settings.browser.home.hint"))

        row = FlowLayout()
        label = QLabel(tr("settings.browser.search"))
        self.combo_search = ChoiceBox()
        self.combo_search.setAccessibleName(tr("settings.browser.search.accessible"))
        label.setBuddy(self.combo_search)
        for engine in SEARCH_ENGINES:
            self.combo_search.addItem(tr(f"settings.browser.search.{engine}"), engine)
        self.combo_search.setCurrentIndex(
            max(0, self.combo_search.findData(self._original.search_engine))
        )
        row.addWidget(label)
        row.addWidget(self.combo_search)
        layout.addLayout(row)

        self.check_shares_login = QCheckBox(tr("settings.browser.login"))
        self.check_shares_login.setChecked(self._original.shares_login)
        self.check_shares_login.setAccessibleDescription(tr("settings.browser.login.hint"))
        layout.addWidget(self.check_shares_login)
        self._add_hint(layout, tr("settings.browser.login.hint"))

        self.check_saves_passwords = QCheckBox(tr("settings.browser.passwords"))
        self.check_saves_passwords.setChecked(self._original.saves_passwords)
        layout.addWidget(self.check_saves_passwords)

        row = FlowLayout()
        self.btn_clear_browser = QPushButton(tr("settings.browser.clear"))
        self.btn_clear_browser.setEnabled(self._clear_browser is not None)
        self.btn_clear_browser.clicked.connect(self._on_clear_browser)
        row.addWidget(self.btn_clear_browser)
        layout.addLayout(row)
        layout.addStretch(1)
        return frame

    @staticmethod
    def _add_hint(layout: QVBoxLayout, text: str) -> None:
        hint = QLabel(text)
        hint.setObjectName("MutedText")
        hint.setWordWrap(True)
        layout.addWidget(hint)

    def _on_clear_browser(self) -> None:
        if self._clear_browser is not None:
            self._clear_browser(self)

    def _build_updates_page(self) -> QWidget:
        frame, layout = self._page_frame()

        heading = QLabel(tr("settings.section.updates"))
        heading.setObjectName("SectionHeading")
        layout.addWidget(heading)

        self.check_updates = QCheckBox(tr("settings.updates.check_at_start"))
        self.check_updates.setChecked(self._original.check_updates)
        self.check_updates.setAccessibleDescription(tr("settings.updates.hint"))
        layout.addWidget(self.check_updates)

        hint = QLabel(tr("settings.updates.hint"))
        hint.setObjectName("MutedText")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addStretch(1)
        return frame

    def _folder_value(self, category: MediaCategory) -> Path | None:
        for folder_row in self.folder_rows:
            if folder_row.category == category:
                return folder_row.value
        return None

    def _accept(self) -> None:
        home_page = normalize_home_page(self.edit_home_page.text())
        if home_page is None:
            self.section_list.setCurrentRow(SECTION_BROWSER)
            messages.warning(self, self.windowTitle(), tr("settings.browser.home.wrong"))
            self.edit_home_page.setFocus()
            self.edit_home_page.selectAll()
            return
        self._result = dataclasses.replace(
            self._original,
            threads=self.spin_threads.value(),
            language=str(self.combo_language.currentData()),
            check_updates=self.check_updates.isChecked(),
            theme=normalize_theme(str(self.combo_theme.currentData())),
            video_dir=self._folder_value(MediaCategory.VIDEO),
            music_dir=self._folder_value(MediaCategory.AUDIO),
            files_dir=self._folder_value(MediaCategory.FILE),
            home_page=home_page,
            search_engine=str(self.combo_search.currentData()),
            shares_login=self.check_shares_login.isChecked(),
            saves_passwords=self.check_saves_passwords.isChecked(),
        )
        self.accept()

"""About window: version, developer, what is new in this release, and third-party notices."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from uniload_core.config import (
    APP_COPYRIGHT_YEAR,
    APP_FULL_VERSION,
    APP_NAME,
    APP_VERSION_NUMBER,
)
from uniload_core.i18n import tr
from uniload_ui import messages
from uniload_ui.explorer_tree import open_folder_in_explorer
from uniload_ui.help_window import TOPIC_ABOUT, install_help_key
from uniload_ui.theme import app_icon, apply_windows_frame, scaled
from uniload_ui.widgets import FlowLayout, fit_dialog, scroll_page


def release_series(version: str) -> str:
    """Return the "major.minor" part used to name a release (14.0.0 -> 14.0)."""
    return ".".join(version.split(".")[:2])


def find_licenses_dir() -> Path:
    """Return the licenses folder next to the EXE, or in the project when run from source."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "licenses"
    return Path(__file__).resolve().parent.parent / "licenses"


class AboutDialog(QDialog):
    """Modal "About" window."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("about.title"))
        self.setModal(True)
        self._build_ui()
        fit_dialog(self, 560, 560)
        messages.force_plain_text_labels(self)
        install_help_key(self, TOPIC_ABOUT)
        apply_windows_frame(self)

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 20, 22, 20)
        outer.setSpacing(12)
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        developer = tr("about.developer_name")

        header = QHBoxLayout()
        header.setSpacing(14)
        self.logo = QLabel()
        self.logo.setPixmap(app_icon().pixmap(56, 56))
        self.logo.setAccessibleName(APP_NAME)
        header.addWidget(self.logo)
        title = QLabel(APP_NAME)
        title.setObjectName("DialogTitle")
        header.addWidget(title, 1)
        root.addLayout(header)

        self.lbl_version = QLabel(tr("about.version", version=APP_FULL_VERSION))
        root.addWidget(self.lbl_version)
        root.addWidget(QLabel(tr("about.developer", developer=developer)))

        copyright_label = QLabel(
            tr("about.copyright", year=APP_COPYRIGHT_YEAR, developer=developer)
        )
        copyright_label.setObjectName("MutedText")
        root.addWidget(copyright_label)

        news_heading = QLabel(
            tr("about.whats_new_heading", version=release_series(APP_VERSION_NUMBER))
        )
        news_heading.setObjectName("SectionHeading")
        root.addWidget(news_heading)

        self.whats_new = QPlainTextEdit()
        self.whats_new.setReadOnly(True)
        self.whats_new.setTabChangesFocus(True)
        self.whats_new.setPlainText(tr("about.whats_new_body"))
        self.whats_new.setAccessibleName(tr("about.whats_new_accessible"))
        news_heading.setBuddy(self.whats_new)
        self.whats_new.setMinimumHeight(scaled(110))
        root.addWidget(self.whats_new, 1)

        third_heading = QLabel(tr("about.third_party_heading"))
        third_heading.setObjectName("SectionHeading")
        root.addWidget(third_heading)

        third_body = QLabel(tr("about.third_party_body"))
        third_body.setObjectName("MutedText")
        third_body.setWordWrap(True)
        root.addWidget(third_body)
        outer.addWidget(scroll_page(page), 1)

        footer = FlowLayout(trailing_from=1)
        self.btn_licenses = QPushButton(tr("about.open_licenses"))
        self.btn_licenses.clicked.connect(self._open_licenses)
        footer.addWidget(self.btn_licenses)
        self.btn_close = QPushButton(tr("about.close"))
        self.btn_close.setObjectName("PrimaryButton")
        self.btn_close.setDefault(True)
        self.btn_close.clicked.connect(self.accept)
        footer.addWidget(self.btn_close)
        outer.addLayout(footer)

        self.setTabOrder(self.whats_new, self.btn_licenses)
        self.setTabOrder(self.btn_licenses, self.btn_close)

    def _open_licenses(self) -> None:
        folder = find_licenses_dir()
        if not folder.is_dir() or not open_folder_in_explorer(folder):
            messages.warning(
                self,
                tr("about.licenses_missing_title"),
                tr("about.licenses_missing", path=folder),
            )

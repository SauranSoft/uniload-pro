"""Window that asks for a new link to a file whose first part is already downloaded."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from uniload_core.i18n import tr
from uniload_core.models import DownloadTask
from uniload_ui.help_window import TOPIC_RESUME, install_help_key
from uniload_ui.icons import on_accent_icon
from uniload_ui.messages import force_plain_text_labels
from uniload_ui.theme import apply_windows_frame
from uniload_ui.widgets import ElidedLabel, fit_dialog
from uniload_ui.workers import format_bytes


class NewLinkDialog(QDialog):
    """Links of file hosts expire; with a new one the download goes on from where it stopped."""

    def __init__(
        self, task: DownloadTask, saved_bytes: int, *, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("new_link.title"))
        self.setModal(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 20)
        root.setSpacing(12)
        name = tr("new_link.file", name=task.filename or task.url)
        root.addWidget(ElidedLabel(name))
        explanation = tr(
            "new_link.text",
            downloaded=format_bytes(saved_bytes),
            total=format_bytes(task.total_bytes),
        )
        text = QLabel(explanation)
        text.setWordWrap(True)
        root.addWidget(text)

        label = QLabel(tr("new_link.label"))
        root.addWidget(label)
        self.link_input = QLineEdit()
        self.link_input.setPlaceholderText("https://...")
        # The focus starts here, and a screen reader does not read the texts above by itself
        self.link_input.setAccessibleDescription(f"{name}\n{explanation}")
        label.setBuddy(self.link_input)
        root.addWidget(self.link_input)
        root.addStretch(1)

        footer = QHBoxLayout()
        footer.setSpacing(10)
        footer.addStretch(1)
        self.btn_continue = QPushButton(tr("new_link.continue"))
        self.btn_continue.setObjectName("PrimaryButton")
        self.btn_continue.setIcon(on_accent_icon("download"))
        self.btn_continue.setDefault(True)
        self.btn_continue.clicked.connect(self.accept)
        footer.addWidget(self.btn_continue)
        btn_cancel = QPushButton(tr("settings.cancel"))
        btn_cancel.clicked.connect(self.reject)
        footer.addWidget(btn_cancel)
        root.addLayout(footer)

        self.link_input.textChanged.connect(self._on_link_changed)
        self._on_link_changed(self.link)
        copied = QApplication.clipboard().text().strip()
        if copied.lower().startswith(("http://", "https://")) and copied != task.url:
            self.link_input.setText(copied)
            self.link_input.selectAll()

        fit_dialog(self, 560, 240)
        # The name of the file comes from a server
        force_plain_text_labels(self)
        install_help_key(self, TOPIC_RESUME)
        apply_windows_frame(self)

    @property
    def link(self) -> str:
        """Return the link that the user has entered."""
        return self.link_input.text().strip()

    def _on_link_changed(self, _text: str) -> None:
        self.btn_continue.setEnabled(bool(self.link))

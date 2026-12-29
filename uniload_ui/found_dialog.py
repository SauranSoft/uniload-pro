"""The list that the download button of the browser opens."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from uniload_core.i18n import tr
from uniload_core.media_find import FoundMedia
from uniload_ui.media_watch import describe_media
from uniload_ui.theme import apply_windows_frame
from uniload_ui.widgets import fit_dialog


class FoundDialog(QDialog):
    """Lets the user choose one of the recordings of a page."""

    def __init__(self, items: list[FoundMedia], title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._items = items
        self.setWindowTitle(tr("browser.found.title"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        label = QLabel(tr("browser.found.label"))
        layout.addWidget(label)
        self.list = QListWidget()
        self.list.setAccessibleName(tr("browser.found.label"))
        self.list.setWordWrap(True)
        self.list.setTextElideMode(Qt.TextElideMode.ElideNone)
        label.setBuddy(self.list)
        for item in items:
            QListWidgetItem(describe_media(item, title), self.list)
        self.list.setCurrentRow(0)
        self.list.itemDoubleClicked.connect(lambda _item: self.accept())
        layout.addWidget(self.list, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_download = QPushButton(tr("browser.download"))
        self.btn_download.setObjectName("PrimaryButton")
        self.btn_download.setDefault(True)
        self.btn_download.clicked.connect(self.accept)
        row.addWidget(self.btn_download)
        self.btn_cancel = QPushButton(tr("settings.cancel"))
        self.btn_cancel.clicked.connect(self.reject)
        row.addWidget(self.btn_cancel)
        layout.addLayout(row)
        fit_dialog(self, 640, 360)
        apply_windows_frame(self)
        self.list.setFocus()

    @property
    def chosen(self) -> FoundMedia | None:
        row = self.list.currentRow()
        return self._items[row] if 0 <= row < len(self._items) else None

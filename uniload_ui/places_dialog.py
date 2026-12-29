"""The lists of bookmarks and of visited pages."""

from __future__ import annotations

import urllib.parse
from typing import Final

from PySide6.QtCore import QDateTime, QLocale, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from uniload_core.i18n import active_language, tr
from uniload_core.places import Place, Places
from uniload_ui import messages
from uniload_ui.help_window import TOPIC_BROWSER, install_help_key
from uniload_ui.theme import apply_windows_frame
from uniload_ui.widgets import announce, fit_dialog

_SHOWN: Final[int] = 1000


def _describe(place: Place, *, with_time: bool) -> str:
    """Return the title, the site and the time: a screen reader starts with the main thing."""
    host = urllib.parse.urlsplit(place.address).hostname or place.address
    title = " ".join(place.title.split())
    parts = [title, host] if title and title != host else [host]
    if with_time:
        when = QDateTime.fromSecsSinceEpoch(int(place.saved_at.timestamp()))
        parts.append(QLocale(active_language()).toString(when, QLocale.FormatType.ShortFormat))
    return ", ".join(parts)


class PlacesDialog(QDialog):
    """Opens or deletes one of the saved pages."""

    def __init__(self, places: Places, *, is_history: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._places = places
        self._is_history = is_history
        self._items = places.visits() if is_history else places.bookmarks()
        title = tr("browser.history" if is_history else "browser.bookmarks")
        self.setWindowTitle(title)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("browser.places.search"))
        self.search.setAccessibleName(tr("browser.places.search"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _text: self._fill())
        layout.addWidget(self.search)
        self.list = QListWidget()
        self.list.setAccessibleName(title)
        self.list.setWordWrap(True)
        self.list.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.list.itemDoubleClicked.connect(lambda _item: self.accept())
        layout.addWidget(self.list, 1)
        self.lbl_empty = QLabel(tr("browser.places.empty"))
        self.lbl_empty.setObjectName("MutedText")
        layout.addWidget(self.lbl_empty)

        row = QHBoxLayout()
        self.btn_open = QPushButton(tr("browser.places.open"))
        self.btn_open.setObjectName("PrimaryButton")
        self.btn_open.setDefault(True)
        self.btn_open.clicked.connect(self.accept)
        self.btn_delete = QPushButton(tr("browser.places.delete"))
        self.btn_delete.setAutoDefault(False)
        self.btn_delete.clicked.connect(self._delete)
        self.btn_delete_all = QPushButton(tr("browser.places.delete_all"))
        self.btn_delete_all.setAutoDefault(False)
        self.btn_delete_all.clicked.connect(self._delete_all)
        self.btn_delete_all.setVisible(is_history)
        self.btn_close = QPushButton(tr("about.close"))
        self.btn_close.setAutoDefault(False)
        self.btn_close.clicked.connect(self.reject)
        row.addWidget(self.btn_open)
        row.addWidget(self.btn_delete)
        row.addWidget(self.btn_delete_all)
        row.addStretch(1)
        row.addWidget(self.btn_close)
        layout.addLayout(row)

        delete = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.list)
        delete.setContext(Qt.ShortcutContext.WidgetShortcut)
        delete.activated.connect(self._delete)
        self._fill()
        fit_dialog(self, 720, 480)
        install_help_key(self, TOPIC_BROWSER)
        apply_windows_frame(self)
        (self.list if self._items else self.btn_close).setFocus()

    @property
    def chosen(self) -> str | None:
        """The address of the selected page."""
        item = self.list.currentItem()
        return str(item.data(Qt.ItemDataRole.UserRole)) if item is not None else None

    def _fill(self, row: int = 0) -> None:
        text = self.search.text()
        found = [place for place in self._items if place.matches(text)][:_SHOWN]
        self.list.clear()
        for place in found:
            item = QListWidgetItem(_describe(place, with_time=self._is_history), self.list)
            item.setData(Qt.ItemDataRole.UserRole, place.address)
            item.setToolTip("")
        self.list.setCurrentRow(min(row, len(found) - 1))
        self.lbl_empty.setVisible(not found)
        for button in (self.btn_open, self.btn_delete):
            button.setEnabled(bool(found))
        self.btn_delete_all.setEnabled(bool(self._items))

    def _delete(self) -> None:
        address = self.chosen
        if address is None:
            return
        remove = self._places.remove_visit if self._is_history else self._places.remove_bookmark
        if not remove(address):
            messages.warning(self, self.windowTitle(), tr("browser.places.not_deleted"))
            return
        self._items = [place for place in self._items if place.address != address]
        announce(self, tr("browser.places.deleted"))
        self._fill(self.list.currentRow())
        # A button that goes grey while it has the keyboard would lose it
        (self.list if self.list.count() else self.btn_close).setFocus()

    def _delete_all(self) -> None:
        if not messages.confirm_destructive(
            self,
            self.windowTitle(),
            tr("browser.places.delete_all.question"),
            confirm_label=tr("browser.places.delete_all"),
            keep_label=tr("settings.cancel"),
        ):
            return
        if not self._places.clear_visits():
            messages.warning(self, self.windowTitle(), tr("browser.places.not_deleted"))
        self._items = self._places.visits()
        self._fill()
        (self.list if self._items else self.btn_close).setFocus()

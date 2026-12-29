"""Asks what the browser shall forget, and erases it."""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from PySide6.QtCore import QTimer
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from uniload_core.i18n import tr
from uniload_core.places import Places
from uniload_ui import messages
from uniload_ui.browser_page import BrowserData
from uniload_ui.help_window import TOPIC_BROWSER_SETTINGS, install_help_key
from uniload_ui.theme import apply_windows_frame
from uniload_ui.widgets import announce, fit_dialog

type Erase = Callable[[frozenset[BrowserData], Callable[[bool], None]], None]

# The engine may stop without an answer
_ANSWER_MS: Final[int] = 60_000


class BrowserDataDialog(QDialog):
    """Whatever costs the user a login is off at first."""

    def __init__(self, places: Places, erase: Erase, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._places = places
        self._erase = erase
        self._is_busy = False
        self.setWindowTitle(tr("browser.clear.title"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        label = QLabel(tr("browser.clear.label"))
        label.setWordWrap(True)
        layout.addWidget(label)
        self.boxes: dict[BrowserData, QCheckBox] = {}
        for kind in BrowserData:
            box = QCheckBox(tr(f"browser.clear.{kind.value}"))
            box.setChecked(kind in {BrowserData.HISTORY, BrowserData.CACHE})
            box.toggled.connect(lambda _on: self._show_state())
            layout.addWidget(box)
            self.boxes[kind] = box
        hint = QLabel(tr("browser.clear.hint"))
        hint.setObjectName("MutedText")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.boxes[BrowserData.SITES].setAccessibleDescription(hint.text())
        layout.addStretch(1)
        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_clear = QPushButton(tr("browser.clear.button"))
        self.btn_clear.setObjectName("PrimaryButton")
        self.btn_clear.clicked.connect(self._clear)
        self.btn_cancel = QPushButton(tr("settings.cancel"))
        self.btn_cancel.setDefault(True)
        self.btn_cancel.clicked.connect(self.reject)
        row.addWidget(self.btn_clear)
        row.addWidget(self.btn_cancel)
        layout.addLayout(row)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(_ANSWER_MS)
        self._timer.timeout.connect(lambda: self._finish(False))
        fit_dialog(self, 520, 320)
        install_help_key(self, TOPIC_BROWSER_SETTINGS)
        apply_windows_frame(self)

    def _chosen(self) -> frozenset[BrowserData]:
        return frozenset(kind for kind, box in self.boxes.items() if box.isChecked())

    def _show_state(self) -> None:
        self.btn_clear.setEnabled(not self._is_busy and bool(self._chosen()))

    def _clear(self) -> None:
        kinds = self._chosen()
        self._is_busy = True
        self._show_state()
        self.btn_cancel.setEnabled(False)
        announce(self, tr("browser.clear.working"))
        self._timer.start()
        is_list_clear = BrowserData.HISTORY not in kinds or self._places.clear_visits()
        self._erase(kinds, lambda is_done: self._finish(is_done and is_list_clear))

    def _finish(self, is_done: bool) -> None:
        if not self._is_busy:
            return
        self._is_busy = False
        self._timer.stop()
        self.btn_cancel.setEnabled(True)
        self._show_state()
        if is_done:
            messages.info(self, self.windowTitle(), tr("browser.clear.done"))
            self.accept()
        else:
            messages.warning(self, self.windowTitle(), tr("browser.clear.failed"))

    def reject(self) -> None:
        if not self._is_busy:
            super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self._is_busy:
            event.ignore()
            return
        super().closeEvent(event)

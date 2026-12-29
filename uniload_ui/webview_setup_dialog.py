"""Offers the browser engine of Microsoft to a computer that does not have it."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from uniload_core.i18n import tr
from uniload_core.transfer import TransferMonitor
from uniload_core.webview_setup import install_webview
from uniload_ui import messages
from uniload_ui.theme import apply_windows_frame
from uniload_ui.widgets import TaskProgressRow, announce, fit_dialog
from uniload_ui.workers import ComponentTaskWorker


class WebViewSetupDialog(QDialog):
    """Accepted when the engine is installed."""

    def __init__(self, data_dir: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._data_dir = data_dir
        self._worker: ComponentTaskWorker | None = None
        self.setWindowTitle(tr("browser.setup.title"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        self.lbl_text = QLabel(tr("browser.setup.text"))
        self.lbl_text.setWordWrap(True)
        layout.addWidget(self.lbl_text)
        self.lbl_progress = QLabel("")
        self.lbl_progress.setObjectName("MutedText")
        self.lbl_progress.setWordWrap(True)
        layout.addWidget(self.lbl_progress)
        layout.addStretch(1)
        self.progress_row = TaskProgressRow()
        self.progress_row.cancel_requested.connect(self._cancel)
        layout.addWidget(self.progress_row)
        row = QHBoxLayout()
        row.addStretch(1)
        self.btn_install = QPushButton(tr("browser.setup.install"))
        self.btn_install.setObjectName("PrimaryButton")
        self.btn_install.setDefault(True)
        self.btn_install.setAccessibleDescription(self.lbl_text.text())
        self.btn_install.clicked.connect(self._install)
        self.btn_close = QPushButton(tr("about.close"))
        self.btn_close.clicked.connect(self.reject)
        row.addWidget(self.btn_install)
        row.addWidget(self.btn_close)
        layout.addLayout(row)
        fit_dialog(self, 560, 280)
        messages.force_plain_text_labels(self)
        apply_windows_frame(self)
        self.btn_install.setFocus()

    def _install(self) -> None:
        data_dir = self._data_dir

        def action(progress: Callable[[str], None], monitor: TransferMonitor) -> object:
            install_webview(data_dir, progress, monitor)
            return None

        worker = ComponentTaskWorker(action)
        worker.progress.connect(self._show_progress)
        worker.percent.connect(self.progress_row.set_percent)
        worker.finalizing.connect(self.progress_row.lock_cancel)
        worker.finished_ok.connect(lambda _result: self._finish(None))
        worker.failed.connect(self._finish)
        worker.cancelled.connect(lambda: self._finish(""))
        self._worker = worker
        self._set_busy(True)
        worker.start()

    def _set_busy(self, is_busy: bool) -> None:
        self.progress_row.set_active(is_busy)
        self.btn_install.setEnabled(not is_busy)
        self.btn_close.setEnabled(not is_busy)

    def _show_progress(self, text: str) -> None:
        self.lbl_progress.setText(text)
        announce(self, text)

    def _cancel(self) -> None:
        if self._worker is not None and self._worker.cancel():
            self._show_progress(tr("task.cancelling"))

    def _finish(self, error: str | None) -> None:
        """No error is None; an empty one means that the user has cancelled."""
        self._worker = None
        self._set_busy(False)
        if error is None:
            self.accept()
            return
        self.btn_install.setFocus()
        self._show_progress(error or tr("task.cancelled"))
        if error:
            messages.warning(self, self.windowTitle(), error)

    def reject(self) -> None:
        if self._worker is None:
            super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self._worker is not None:
            event.ignore()
            return
        super().closeEvent(event)

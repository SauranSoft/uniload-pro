"""Program update window: check the signed manifest, download and verify the installer, run it."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QDialog,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from uniload_core.app_update import AppUpdateInfo, AppUpdater, start_installer
from uniload_core.config import APP_VERSION_NUMBER, CoreConfig
from uniload_core.i18n import active_language, tr
from uniload_core.transfer import TransferMonitor
from uniload_ui import messages
from uniload_ui.help_window import install_help_key
from uniload_ui.theme import apply_windows_frame
from uniload_ui.widgets import FlowLayout, TaskProgressRow, announce, fit_dialog, scroll_page
from uniload_ui.workers import ComponentAction, ComponentTaskWorker

TOPIC_UPDATES = "updates"


class AppUpdateDialog(QDialog):
    """Modal window; it closes the program once the installer has been started."""

    def __init__(
        self, config: CoreConfig, parent: QWidget | None = None, *, check_now: bool = False
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._worker: ComponentTaskWorker | None = None
        self._offer: AppUpdateInfo | None = None
        self._installer: Path | None = None
        self.installer_started = False
        self.checked = False  # The update site has answered; found_version is its answer
        self.setWindowTitle(tr("app_update.title"))
        self.setModal(True)
        self._build_ui()
        fit_dialog(self, 600, 460)
        messages.force_plain_text_labels(self)
        install_help_key(self, TOPIC_UPDATES)
        apply_windows_frame(self)
        if check_now:
            QTimer.singleShot(0, self._check)

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 20, 22, 20)
        outer.setSpacing(12)
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        title = QLabel(tr("app_update.title"))
        title.setObjectName("DialogTitle")
        root.addWidget(title)

        self.lbl_current = QLabel(tr("app_update.current", version=APP_VERSION_NUMBER))
        root.addWidget(self.lbl_current)

        intro = QLabel(tr("app_update.intro"))
        intro.setObjectName("MutedText")
        intro.setWordWrap(True)
        root.addWidget(intro)

        self.lbl_status = QLabel("")
        self.lbl_status.setWordWrap(True)
        root.addWidget(self.lbl_status)

        self.notes = QPlainTextEdit()
        self.notes.setReadOnly(True)
        self.notes.setAccessibleName(tr("app_update.notes_accessible"))
        self.notes.setVisible(False)
        root.addWidget(self.notes, 1)
        root.addStretch(0)
        outer.addWidget(scroll_page(page), 1)

        self.progress_row = TaskProgressRow()
        self.progress_row.cancel_requested.connect(self._cancel_task)
        outer.addWidget(self.progress_row)

        buttons = FlowLayout(trailing_from=2)
        self.btn_check = QPushButton(tr("app_update.check"))
        self.btn_check.setObjectName("PrimaryButton")
        self.btn_check.clicked.connect(self._check)
        self.btn_install = QPushButton(tr("app_update.install"))
        self.btn_install.setObjectName("PrimaryButton")
        self.btn_install.clicked.connect(self._download_and_install)
        self.btn_install.setVisible(False)
        self.btn_close = QPushButton(tr("about.close"))
        self.btn_close.clicked.connect(self.reject)
        buttons.addWidget(self.btn_check)
        buttons.addWidget(self.btn_install)
        buttons.addWidget(self.btn_close)
        outer.addLayout(buttons)

    @property
    def found_version(self) -> str | None:
        """Newer version offered by the update site, if any."""
        return self._offer.version if self._offer is not None else None

    # --- Background work ------------------------------------------------------------------

    @property
    def is_busy(self) -> bool:
        return self._worker is not None and self._worker.isRunning()

    def _set_busy(self, busy: bool) -> None:
        for button in (self.btn_check, self.btn_install, self.btn_close):
            button.setEnabled(not busy)
        self.progress_row.set_active(busy)

    def _run(
        self,
        action: ComponentAction,
        on_done: Callable[[object], None],
    ) -> None:
        if self.is_busy:
            return
        worker = ComponentTaskWorker(action)
        worker.progress.connect(self.lbl_status.setText)
        worker.finished_ok.connect(lambda result: self._finish(result, on_done))
        worker.failed.connect(self._fail)
        worker.cancelled.connect(self._cancelled)
        worker.percent.connect(self.progress_row.set_percent)
        worker.finalizing.connect(self.progress_row.lock_cancel)
        self._worker = worker
        self._set_busy(True)
        self.btn_close.setAccessibleDescription("")
        self.lbl_status.setText(tr("components.working"))
        worker.start()

    def _finish(self, result: object, on_done: Callable[[object], None]) -> None:
        self._worker = None
        self._set_busy(False)
        on_done(result)

    def _cancel_task(self) -> None:
        if self._worker is not None and self._worker.cancel():
            self.lbl_status.setText(tr("task.cancelling"))

    def _cancelled(self) -> None:
        self._worker = None
        self._set_busy(False)
        self.lbl_status.setText(tr("task.cancelled"))
        announce(self, tr("task.cancelled"))

    def _fail(self, error: str) -> None:
        self._worker = None
        self._set_busy(False)
        self.lbl_status.setText(error)
        messages.critical(self, tr("components.error_title"), error)

    def _updater(
        self, progress: Callable[[str], None], monitor: TransferMonitor
    ) -> AppUpdater:
        return AppUpdater(config=self._config, progress_callback=progress, monitor=monitor)

    # --- Steps ----------------------------------------------------------------------------

    def _check(self) -> None:
        self._run(
            lambda progress, monitor: self._updater(progress, monitor).check(), self._show_offer
        )

    def _report(self, text: str, button: QPushButton) -> None:
        """Show an answer and make sure it is heard.

        The focused button carries it as its description, for screen readers that do not
        speak announcements.
        """
        self.lbl_status.setText(text)
        button.setAccessibleDescription(text)
        button.setFocus()
        announce(self, text)

    def _show_offer(self, offer: object) -> None:
        self.checked = True
        if not isinstance(offer, AppUpdateInfo):
            self._offer = None
            self.btn_install.setVisible(False)
            self.notes.setVisible(False)
            self._report(
                tr("app_update.up_to_date", version=APP_VERSION_NUMBER), self.btn_close
            )
            return
        self._offer = offer
        size_mb = f"{offer.installer_size / (1024 * 1024):.1f}"
        notes = offer.notes_for(active_language())
        self.notes.setPlainText(notes)
        self.notes.setVisible(bool(notes))
        self.btn_install.setVisible(True)
        self._report(
            tr("app_update.available", version=offer.version, size=size_mb), self.btn_install
        )

    def _download_and_install(self) -> None:
        offer = self._offer
        if offer is None:
            return
        self._run(
            lambda progress, monitor: self._updater(progress, monitor).download(offer),
            self._install,
        )

    def _install(self, installer: object) -> None:
        if not isinstance(installer, Path) or self._offer is None:
            return
        self._installer = installer
        if not messages.ask_yes_no(
            self,
            tr("app_update.title"),
            tr("app_update.confirm", version=self._offer.version),
            default_yes=True,
        ):
            self.lbl_status.setText(tr("app_update.ready_later"))
            return
        try:
            start_installer(installer, active_language())
        except RuntimeError as exc:
            self._fail(str(exc))
            return
        self.installer_started = True
        self.accept()

    # --- Closing --------------------------------------------------------------------------

    def reject(self) -> None:
        if self.is_busy:
            return
        super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.is_busy:
            event.ignore()
            return
        super().closeEvent(event)

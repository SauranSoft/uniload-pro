"""Components window: yt-dlp, FFmpeg and Deno versions, update, reinstall and rollback."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from uniload_core import ytdlp_update
from uniload_core.config import DENO_PINNED_VERSION, FFMPEG_PINNED_VERSION
from uniload_core.i18n import tr
from uniload_core.manager import DownloadManager
from uniload_core.storage import get_local_data_dir
from uniload_core.transfer import TransferMonitor
from uniload_core.ytdlp_update import UpdateResult, YtDlpUpdater
from uniload_ui import messages
from uniload_ui.help_window import TOPIC_COMPONENTS, install_help_key
from uniload_ui.theme import apply_windows_frame, scaled
from uniload_ui.widgets import TaskProgressRow, announce, fit_dialog, scroll_page
from uniload_ui.workers import ComponentAction, ComponentTaskWorker

logger = logging.getLogger(__name__)

_FFMPEG: Final[str] = "FFmpeg"
_DENO: Final[str] = "Deno"
_PATH_WIDTH: Final[int] = 560


def bundled_ytdlp_version() -> str:
    """Return the version of the yt-dlp loaded in this process."""
    import yt_dlp.version  # noqa: PLC0415 - already loaded by the engines

    return str(yt_dlp.version.__version__)


@dataclass(frozen=True, slots=True)
class _Row:
    status: QLabel
    buttons: tuple[QPushButton, ...]


class ComponentsDialog(QDialog):
    """Modal window; actions apply immediately, so it has only a Close button."""

    def __init__(self, manager: DownloadManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._manager = manager
        self._worker: ComponentTaskWorker | None = None
        self.restart_requested = False
        self.setWindowTitle(tr("components.title"))
        self.setModal(True)
        self._build_ui()
        self.refresh()
        fit_dialog(self, 680, 600)
        messages.force_plain_text_labels(self)
        install_help_key(self, TOPIC_COMPONENTS)
        apply_windows_frame(self)

    # --- Layout ---------------------------------------------------------------------------

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 20, 22, 20)
        outer.setSpacing(12)
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        title = QLabel(tr("components.title"))
        title.setObjectName("DialogTitle")
        root.addWidget(title)

        intro = QLabel(tr("components.intro"))
        intro.setObjectName("MutedText")
        intro.setWordWrap(True)
        root.addWidget(intro)

        card = QFrame()
        card.setObjectName("CardSurface")
        blocks = QVBoxLayout(card)
        blocks.setContentsMargins(16, 14, 16, 14)
        blocks.setSpacing(16)

        self.btn_ytdlp_update = QPushButton(tr("components.check_update"))
        self.btn_ytdlp_update.setObjectName("PrimaryButton")
        self.btn_ytdlp_update.clicked.connect(self._update_ytdlp)
        self.btn_ytdlp_reset = QPushButton(tr("components.reset"))
        self.btn_ytdlp_reset.clicked.connect(self._reset_ytdlp)
        self.ytdlp_row = self._add_row(
            blocks, tr("components.ytdlp.name"), (self.btn_ytdlp_update, self.btn_ytdlp_reset)
        )

        self.btn_ffmpeg = QPushButton(tr("components.reinstall"))
        self.btn_ffmpeg.clicked.connect(lambda: self._reinstall(_FFMPEG))
        self.ffmpeg_row = self._add_row(blocks, tr("components.ffmpeg.name"), (self.btn_ffmpeg,))

        self.btn_deno = QPushButton(tr("components.reinstall"))
        self.btn_deno.clicked.connect(lambda: self._reinstall(_DENO))
        self.deno_row = self._add_row(blocks, tr("components.deno.name"), (self.btn_deno,))
        root.addWidget(card)

        self.lbl_progress = QLabel("")
        self.lbl_progress.setObjectName("MutedText")
        self.lbl_progress.setWordWrap(True)
        self.lbl_progress.setAccessibleName(tr("components.progress_accessible"))
        root.addStretch(1)
        outer.addWidget(scroll_page(page), 1)
        # Outside the scrolled part, so progress and Cancel are always in view
        outer.addWidget(self.lbl_progress)
        self.progress_row = TaskProgressRow()
        self.progress_row.cancel_requested.connect(self._cancel_task)
        outer.addWidget(self.progress_row)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self.btn_close = QPushButton(tr("about.close"))
        self.btn_close.clicked.connect(self.reject)
        bottom.addWidget(self.btn_close)
        outer.addLayout(bottom)

    def _add_row(
        self, blocks: QVBoxLayout, name: str, buttons: tuple[QPushButton, ...]
    ) -> _Row:
        """One component: name, then its status, then its buttons on their own line."""
        box = QVBoxLayout()
        box.setSpacing(4)
        heading = QLabel(name)
        heading.setObjectName("SectionHeading")
        status = QLabel("")
        status.setObjectName("MutedText")
        status.setWordWrap(True)
        box.addWidget(heading)
        box.addWidget(status)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        for button in buttons:
            button.setAccessibleDescription(name)
            actions.addWidget(button)
        actions.addStretch(1)
        box.addSpacing(4)
        box.addLayout(actions)
        blocks.addLayout(box)
        return _Row(status=status, buttons=buttons)

    # --- State ----------------------------------------------------------------------------

    def refresh(self) -> None:
        """Show the current version and source of each component."""
        loaded = ytdlp_update.loaded_update_version()
        active = ytdlp_update.active_update_version()
        current = bundled_ytdlp_version()
        lines = [
            tr("components.version_updated", version=current)
            if loaded
            else tr("components.version_bundled", version=current)
        ]
        if active and active != loaded:
            lines.append(tr("components.pending_restart", version=active))
        elif loaded and not active:
            lines.append(tr("components.pending_bundled"))
        self.ytdlp_row.status.setText("\n".join(lines))
        self.btn_ytdlp_reset.setEnabled(active is not None)

        status = self._manager.inspect_components()
        self.ffmpeg_row.status.setText(
            self._describe(status.ffmpeg_version, status.ffmpeg_path, "ffmpeg")
        )
        self.ffmpeg_row.status.setToolTip(str(status.ffmpeg_path or ""))
        self.deno_row.status.setToolTip(str(status.deno_path or ""))
        self.btn_ffmpeg.setText(
            tr("components.reinstall") if status.ffmpeg_path else tr("components.install")
        )
        self.deno_row.status.setText(self._describe(status.deno_version, status.deno_path, "deno"))
        self.btn_deno.setText(
            tr("components.reinstall") if status.deno_path else tr("components.install")
        )

    def _describe(self, version: str | None, path: Path | None, key: str) -> str:
        if version is not None:
            return tr("components.managed", version=version)
        if path is not None:
            # A long path is shortened in the middle; the full one is in the tooltip
            shown = self.fontMetrics().elidedText(
                str(path), Qt.TextElideMode.ElideMiddle, scaled(_PATH_WIDTH)
            )
            return tr("components.found", path=shown)
        return tr(f"components.missing.{key}")

    @property
    def is_busy(self) -> bool:
        return self._worker is not None and self._worker.isRunning()

    def _set_busy(self, busy: bool) -> None:
        for button in (
            self.btn_ytdlp_update,
            self.btn_ytdlp_reset,
            self.btn_ffmpeg,
            self.btn_deno,
            self.btn_close,
        ):
            button.setEnabled(not busy)
        self.progress_row.set_active(busy)
        if not busy:
            self.refresh()
            self.btn_close.setFocus()

    def _run(
        self,
        action: ComponentAction,
        on_done: Callable[[object], None],
    ) -> None:
        if self.is_busy:
            return
        worker = ComponentTaskWorker(action)
        worker.progress.connect(self.lbl_progress.setText)
        worker.finished_ok.connect(lambda result: self._finish(result, on_done))
        worker.failed.connect(self._fail)
        worker.cancelled.connect(self._cancelled)
        worker.percent.connect(self.progress_row.set_percent)
        worker.finalizing.connect(self.progress_row.lock_cancel)
        self._worker = worker
        self._set_busy(True)
        self.lbl_progress.setText(tr("components.working"))
        worker.start()

    def _finish(self, result: object, on_done: Callable[[object], None]) -> None:
        self._worker = None
        self._set_busy(False)
        on_done(result)

    def _cancel_task(self) -> None:
        if self._worker is not None and self._worker.cancel():
            self.lbl_progress.setText(tr("task.cancelling"))

    def _cancelled(self) -> None:
        self._worker = None
        self._set_busy(False)
        self.lbl_progress.setText(tr("task.cancelled"))
        announce(self, tr("task.cancelled"))

    def _fail(self, error: str) -> None:
        self._worker = None
        self._set_busy(False)
        self.lbl_progress.setText(error)
        messages.critical(self, tr("components.error_title"), error)

    # --- Actions --------------------------------------------------------------------------

    def _update_ytdlp(self) -> None:
        current = bundled_ytdlp_version()
        config = self._manager.config

        def action(progress: Callable[[str], None], monitor: TransferMonitor) -> object:
            return YtDlpUpdater(
                data_dir=get_local_data_dir(),
                config=config,
                progress_callback=progress,
                current_version=current,
                monitor=monitor,
            ).update()

        self._run(action, self._ytdlp_updated)

    def _ytdlp_updated(self, result: object) -> None:
        if not isinstance(result, UpdateResult):
            return
        if not result.installed:
            text = tr("components.up_to_date", version=result.latest)
            self.lbl_progress.setText(text)
            messages.info(self, tr("components.title"), text)
            return
        text = tr("components.updated", version=result.latest)
        self.lbl_progress.setText(text)
        self._offer_restart(tr("components.updated_restart_text", version=result.latest))

    def _reset_ytdlp(self) -> None:
        updater = YtDlpUpdater(data_dir=get_local_data_dir(), current_version="")
        if not updater.reset_to_bundled():
            return
        self.refresh()
        if ytdlp_update.loaded_update_version() is not None:
            self._offer_restart(tr("components.reset_restart_text"))

    def _reinstall(self, name: str) -> None:
        manager = self._manager
        if name == _FFMPEG:

            def action(progress: Callable[[str], None], monitor: TransferMonitor) -> object:
                manager.reinstall_ffmpeg(progress, monitor)
                return FFMPEG_PINNED_VERSION
        else:

            def action(progress: Callable[[str], None], monitor: TransferMonitor) -> object:
                manager.reinstall_deno(progress, monitor)
                return DENO_PINNED_VERSION

        def done(version: object) -> None:
            text = tr("components.reinstalled", name=name, version=version)
            self.lbl_progress.setText(text)
            messages.info(self, tr("components.title"), text)

        self._run(action, done)

    def _offer_restart(self, text: str) -> None:
        if messages.ask_yes_no(
            self, tr("settings.language.restart_title"), text, default_yes=True
        ):
            self.restart_requested = True
            self.accept()

    # --- Closing --------------------------------------------------------------------------

    def reject(self) -> None:
        """Do not close while an install is running: it would be cut off half way."""
        if self.is_busy:
            return
        super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.is_busy:
            event.ignore()
            return
        super().closeEvent(event)

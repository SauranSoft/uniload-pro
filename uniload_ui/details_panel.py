"""Two-tier bottom progress strip with expandable Details drawer for UniLoad Pro v13.0."""

from __future__ import annotations

from PySide6.QtCore import QSize, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from uniload_core.engines import format_eta, format_speed
from uniload_core.i18n import tr
from uniload_core.models import DownloadTask, EngineKind, ProgressSnapshot, TaskStatus
from uniload_core.security import sanitize_url_for_log
from uniload_ui.icons import icon
from uniload_ui.messages import force_plain_text_labels
from uniload_ui.theme import (
    active_palette,
    create_mono_font,
    progress_bar_qss_for_status,
    scaled,
    status_display_label,
    theme_notifier,
)
from uniload_ui.widgets import ElidedLabel, describe_button, scroll_page
from uniload_ui.workers import format_bytes


class DetailsPanel(QFrame):
    """Compact progress bar strip with filename, live speed, and collapsible details drawer."""

    open_folder_clicked = Signal(str)
    copy_sha256_clicked = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("BottomStrip")
        self._current_task: DownloadTask | None = None
        # What the colours currently show, to repaint them after a theme change
        self._bar_status: TaskStatus | None = None
        self._shows_error = False
        theme_notifier().changed.connect(self._apply_colors)
        self._mono_font = create_mono_font(9)
        self._build_ui()
        self._apply_icons()
        # File names, titles and server errors are untrusted: show them literally
        force_plain_text_labels(self)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 10, 16, 10)
        root.setSpacing(10)

        # Tier 1: Always-clean compact progress strip
        strip_row = QHBoxLayout()
        strip_row.setSpacing(14)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        # Narrower only when large text leaves no room for the full width
        self.progress_bar.setMinimumWidth(scaled(70))
        self.progress_bar.setMaximumWidth(scaled(180))
        self.progress_bar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.progress_bar.setAccessibleName(tr("details.progress.accessible"))
        strip_row.addWidget(self.progress_bar, 1)

        self.lbl_summary = ElidedLabel(tr("details.ready_paste"))
        self.lbl_summary.setObjectName("SectionHeading")
        strip_row.addWidget(self.lbl_summary, 4)

        self.lbl_metrics = QLabel("—")
        self.lbl_metrics.setObjectName("MonoMetric")
        self.lbl_metrics.setFont(self._mono_font)
        strip_row.addWidget(self.lbl_metrics)

        self.btn_toggle = QPushButton(tr("details.more"))
        self.btn_toggle.setCheckable(True)
        self.btn_toggle.setChecked(False)
        describe_button(self.btn_toggle, tr("details.toggle.accessible"))
        self.btn_toggle.toggled.connect(self._on_toggle_drawer)
        strip_row.addWidget(self.btn_toggle)
        root.addLayout(strip_row)

        # Tier 2: Expandable detailed card (hidden by default for clean minimalism)
        card = QFrame()
        card.setObjectName("DetailsDrawer")
        # Scrolls when large text needs more room than the window has
        self.drawer = scroll_page(card)
        self.drawer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.drawer.setVisible(False)

        grid = QGridLayout(card)
        grid.setContentsMargins(14, 12, 14, 12)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(6)

        lbl_engine_k = QLabel(tr("details.engine"))
        lbl_engine_k.setObjectName("MutedText")
        self.val_engine = QLabel("—")
        grid.addWidget(lbl_engine_k, 0, 0)
        grid.addWidget(self.val_engine, 0, 1)

        lbl_size_k = QLabel(tr("details.size_source"))
        lbl_size_k.setObjectName("MutedText")
        self.val_size_source = QLabel("—")
        self.val_size_source.setFont(self._mono_font)
        grid.addWidget(lbl_size_k, 0, 2)
        grid.addWidget(self.val_size_source, 0, 3)

        lbl_path_k = QLabel(tr("details.path"))
        lbl_path_k.setObjectName("MutedText")
        self.val_path = QLabel("—")
        self.val_path.setWordWrap(True)
        grid.addWidget(lbl_path_k, 1, 0)
        grid.addWidget(self.val_path, 1, 1, 1, 2)

        self.btn_open_folder = QPushButton(tr("details.open_folder"))
        self.btn_open_folder.setEnabled(False)
        self.btn_open_folder.clicked.connect(self._emit_open_folder)
        grid.addWidget(self.btn_open_folder, 1, 3)

        lbl_sha_k = QLabel("SHA-256:")
        lbl_sha_k.setObjectName("MutedText")
        self.val_sha = QLabel("—")
        self.val_sha.setFont(self._mono_font)
        self.val_sha.setWordWrap(True)
        grid.addWidget(lbl_sha_k, 2, 0)
        grid.addWidget(self.val_sha, 2, 1, 1, 2)

        self.btn_copy_sha = QPushButton(tr("details.copy_sha"))
        self.btn_copy_sha.setEnabled(False)
        self.btn_copy_sha.clicked.connect(self._emit_copy_sha)
        grid.addWidget(self.btn_copy_sha, 2, 3)

        lbl_url_k = QLabel(tr("details.url_event"))
        lbl_url_k.setObjectName("MutedText")
        self.val_url_or_error = QLabel("—")
        self.val_url_or_error.setWordWrap(True)
        grid.addWidget(lbl_url_k, 3, 0)
        grid.addWidget(self.val_url_or_error, 3, 1, 1, 3)

        grid.setColumnStretch(1, 2)
        grid.setColumnStretch(2, 1)
        root.addWidget(self.drawer)

    def _on_toggle_drawer(self, expanded: bool) -> None:
        self.drawer.setVisible(expanded)
        self.btn_toggle.setText(tr("details.less") if expanded else tr("details.more"))
        self._apply_icons()

    def _set_bar_status(self, status: TaskStatus) -> None:
        if status == self._bar_status:
            return  # Restyling on every progress update is wasted work
        self._bar_status = status
        self.progress_bar.setStyleSheet(progress_bar_qss_for_status(status))

    def _apply_icons(self) -> None:
        """Icons for the drawer buttons, in the current theme's colours."""
        text = active_palette().text_primary
        expanded = self.btn_toggle.isChecked()
        self.btn_toggle.setIcon(icon("chevron_down" if expanded else "chevron_up", text))
        self.btn_open_folder.setIcon(icon("folder", text))
        self.btn_copy_sha.setIcon(icon("shield", text))
        size = QSize(scaled(16), scaled(16))
        for button in (self.btn_toggle, self.btn_open_folder, self.btn_copy_sha):
            button.setIconSize(size)

    def _apply_colors(self) -> None:
        """Apply theme colours to the widgets that carry their own style."""
        self._apply_icons()
        palette = active_palette()
        self.progress_bar.setStyleSheet(
            progress_bar_qss_for_status(self._bar_status or TaskStatus.PENDING)
        )
        color = palette.status_error if self._shows_error else palette.text_secondary
        self.val_url_or_error.setStyleSheet(f"color: {color};")

    def set_expanded(self, expanded: bool) -> None:
        """Programmatically expand or collapse the details drawer."""
        self.btn_toggle.setChecked(expanded)

    def show_task(self, task: DownloadTask | None) -> None:
        """Display metadata for the currently selected task from the table."""
        self._current_task = task
        if task is None:
            self.progress_bar.setValue(0)
            self._set_bar_status(TaskStatus.PENDING)
            self.lbl_summary.setText(tr("details.ready_select"))
            self.lbl_metrics.setText("—")
            self.val_engine.setText("—")
            self.val_size_source.setText("—")
            self.val_path.setText("—")
            self.val_sha.setText("—")
            self.val_url_or_error.setText("—")
            self.btn_open_folder.setEnabled(False)
            self.btn_copy_sha.setEnabled(False)
            return

        percent = 100 if task.status in {TaskStatus.COMPLETED, TaskStatus.SKIPPED} else 0
        if task.total_bytes and task.total_bytes > 0 and percent < 100:
            percent = max(0, min(100, int((task.downloaded_bytes * 100) / task.total_bytes)))

        self.progress_bar.setValue(percent)
        self._set_bar_status(task.status)

        name = task.filename or sanitize_url_for_log(task.url)
        self.lbl_summary.setText(f"{status_display_label(task.status)} · {name}")

        size_str = format_bytes(task.total_bytes or task.downloaded_bytes)
        self.lbl_metrics.setText(f"{size_str} | {percent}%")
        self._fill_drawer(
            task,
            status=task.status,
            size_text=size_str,
            path_text=str(task.target_path) if task.target_path else tr("details.path_pending"),
            sha_text=task.sha256 or tr("details.sha_later"),
        )

    def _fill_drawer(
        self,
        task: DownloadTask,
        *,
        status: TaskStatus,
        size_text: str,
        path_text: str,
        sha_text: str,
    ) -> None:
        """Fill every field from one task, so two downloads are never mixed in the drawer."""
        engine_label = (
            tr("details.engine.turbo")
            if task.engine == EngineKind.TURBO
            else tr("details.engine.media")
        )
        self.val_engine.setText(f"{engine_label} · {status_display_label(status)}")
        self.val_size_source.setText(f"{size_text} · {task.site_key or '—'}")
        self.val_path.setText(path_text)
        self.val_sha.setText(sha_text)

        # A retried task still carries the error of its previous attempt while it runs
        shows_error = bool(task.error_message) and status in {
            TaskStatus.FAILED,
            TaskStatus.CANCELLED,
        }
        # A finished playlist keeps the list of videos that could not be downloaded
        shows_note = bool(task.error_message) and status in {
            TaskStatus.COMPLETED,
            TaskStatus.SKIPPED,
        }
        self.val_url_or_error.setText(
            task.error_message or ""
            if shows_error or shows_note
            else sanitize_url_for_log(task.final_url or task.url)
        )
        if shows_error != self._shows_error:
            self._shows_error = shows_error
            self._apply_colors()

        self.btn_open_folder.setEnabled(task.target_path is not None)
        self.btn_copy_sha.setEnabled(bool(task.sha256))

    def apply_live_snapshot(self, snapshot: ProgressSnapshot, task: DownloadTask | None) -> None:
        """Update the bottom progress bar with live throughput, threads, and color."""
        if task is not None:
            self._current_task = task

        self.progress_bar.setValue(max(0, min(100, snapshot.percent)))
        self._set_bar_status(snapshot.status)
        self.lbl_summary.setText(snapshot.message)

        if snapshot.is_offline and snapshot.status != TaskStatus.PAUSED:
            self.lbl_metrics.setText(tr("table.offline"))
        elif snapshot.status == TaskStatus.DOWNLOADING:
            speed_str = format_speed(snapshot.speed_bps)
            eta_str = format_eta(snapshot.eta_seconds)
            threads = (
                tr("details.threads", threads=snapshot.active_threads)
                if snapshot.active_threads > 1
                else ""
            )
            self.lbl_metrics.setText(f"{speed_str} | {eta_str}{threads}")
        elif snapshot.status == TaskStatus.PAUSED:
            self.lbl_metrics.setText(tr("main.pause"))
        elif snapshot.status == TaskStatus.ASSEMBLING:
            self.lbl_metrics.setText(tr("details.verifying"))
        else:
            self.lbl_metrics.setText(f"{snapshot.percent}%")

        if task is not None:
            total = snapshot.total_bytes or task.total_bytes or snapshot.downloaded_bytes
            self._fill_drawer(
                task,
                status=snapshot.status,
                size_text=format_bytes(total or None),
                path_text=str(task.target_path) if task.target_path else tr("details.preparing"),
                sha_text=task.sha256 or tr("details.sha_computing"),
            )

    def _emit_open_folder(self) -> None:
        if self._current_task is not None:
            self.open_folder_clicked.emit(self._current_task.task_id)

    def _emit_copy_sha(self) -> None:
        if self._current_task is not None:
            self.copy_sha256_clicked.emit(self._current_task.task_id)

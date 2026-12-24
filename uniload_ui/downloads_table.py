"""Explorer-style downloads table with custom progress bar delegate and context menu."""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent, QPainter, QPen, QResizeEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLabel,
    QMenu,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from uniload_core.engines import format_eta, format_speed
from uniload_core.i18n import tr
from uniload_core.models import DownloadTask, ProgressSnapshot, SavedData, TaskStatus
from uniload_ui.explorer_tree import TreeFilterKey, task_matches_filter
from uniload_ui.icons import category_icon, icon, status_icon
from uniload_ui.theme import (
    active_palette,
    create_mono_font,
    progress_fill_color,
    scaled,
    status_accent_color,
    status_display_label,
    theme_notifier,
)
from uniload_ui.workers import format_bytes

COL_NAME: Final[int] = 0
COL_STATUS: Final[int] = 1
COL_PROGRESS: Final[int] = 2
COL_SIZE: Final[int] = 3
COL_SPEED: Final[int] = 4
COL_SOURCE: Final[int] = 5

_HEADER_KEYS: Final[tuple[str, ...]] = (
    "table.col.name",
    "table.col.status",
    "table.col.progress",
    "table.col.size",
    "table.col.speed",
    "table.col.source",
)

# The name column takes the spare width but never gets narrower than this (at 100 % text)
_MIN_NAME_WIDTH: Final[int] = 200

_ROLE_TASK_ID: Final[int] = int(Qt.ItemDataRole.UserRole)
_ROLE_PERCENT: Final[int] = int(Qt.ItemDataRole.UserRole) + 1
_ROLE_STATUS: Final[int] = int(Qt.ItemDataRole.UserRole) + 2

ACTIVE_STATUSES: Final[frozenset[TaskStatus]] = frozenset(
    {
        TaskStatus.PENDING,
        TaskStatus.INSPECTING,
        TaskStatus.DOWNLOADING,
        TaskStatus.PAUSED,
        TaskStatus.ASSEMBLING,
    }
)


def retry_label(saved: SavedData) -> str:
    """Name the command that goes on with an unfinished download."""
    finished = saved is SavedData.FINISHED
    return tr("table.menu.move_again" if finished else "table.menu.retry")


def _compute_task_percent(task: DownloadTask) -> int:
    """Compute bounded percentage 0..100 for a DownloadTask."""
    if task.status in {TaskStatus.COMPLETED, TaskStatus.SKIPPED}:
        return 100
    if task.total_bytes and task.total_bytes > 0:
        return max(0, min(100, int((task.downloaded_bytes * 100) / task.total_bytes)))
    return 0


class ProgressBarDelegate(QStyledItemDelegate):
    """Paints a rounded semantic progress bar while keeping text accessible to NVDA."""

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        painter.save()
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(option.rect, option.palette.highlight())

        raw_percent = index.data(_ROLE_PERCENT)
        percent = int(raw_percent) if isinstance(raw_percent, int) else 0
        percent = max(0, min(100, percent))

        raw_status = index.data(_ROLE_STATUS)
        try:
            status = TaskStatus(str(raw_status)) if raw_status else TaskStatus.PENDING
        except ValueError:
            status = TaskStatus.PENDING

        bar_rect = QRect(
            option.rect.left() + 8,
            option.rect.top() + 7,
            max(16, option.rect.width() - 16),
            max(12, option.rect.height() - 14),
        )

        palette = active_palette()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor(palette.border_strong), 1))
        painter.setBrush(QColor(palette.input))
        painter.drawRoundedRect(bar_rect, 5.0, 5.0)

        if percent > 0:
            fill_width = max(6, int((bar_rect.width() - 2) * (percent / 100.0)))
            fill_rect = QRect(
                bar_rect.left() + 1,
                bar_rect.top() + 1,
                min(bar_rect.width() - 2, fill_width),
                max(2, bar_rect.height() - 2),
            )
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(progress_fill_color(status)))
            painter.drawRoundedRect(fill_rect, 4.0, 4.0)

        painter.setPen(QColor(palette.text_primary))
        painter.setFont(create_mono_font(9, bold=True))
        painter.drawText(bar_rect, Qt.AlignmentFlag.AlignCenter, f"{percent}%")
        painter.restore()


class DownloadsTable(QTableWidget):
    """Main right-hand table listing persisted and active UniLoad Pro downloads."""

    task_selected = Signal(str)
    open_file_requested = Signal(str)
    reveal_folder_requested = Signal(str)
    pause_toggle_requested = Signal(str)
    retry_requested = Signal(str)
    save_elsewhere_requested = Signal(str)
    new_link_requested = Signal(str)
    copy_sha256_requested = Signal(str)
    copy_url_requested = Signal(str)
    delete_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(0, len(_HEADER_KEYS), parent)
        self._all_tasks: list[DownloadTask] = []
        self._task_map: dict[str, DownloadTask] = {}
        self._live_metrics: dict[str, str] = {}
        self._live_percent: dict[str, int] = {}
        self._row_by_task_id: dict[str, int] = {}
        self._active_filter: TreeFilterKey = TreeFilterKey.ALL
        self._mono_font = create_mono_font(9)
        # Set by the window: a second download cannot start while one is running
        self.busy = False
        # Set by the window: what an unfinished download has left
        self.saved_data: Callable[[str], SavedData] = lambda _task_id: SavedData.NONE

        self.setHorizontalHeaderLabels([tr(key) for key in _HEADER_KEYS])
        theme_notifier().changed.connect(self._on_theme_changed)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setShowGrid(False)
        self.setWordWrap(False)
        # Tab leaves the table; by default it walks the cells and never gets out
        self.setTabKeyNavigation(False)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.setAccessibleName(tr("table.accessible"))
        self.setAccessibleDescription(tr("table.description"))
        self.setIconSize(QSize(scaled(16), scaled(16)))

        vheader = self.verticalHeader()
        if vheader is not None:
            vheader.setVisible(False)
            vheader.setDefaultSectionSize(scaled(36))

        header = self.horizontalHeader()
        if header is not None:
            header.setStretchLastSection(False)
            header.setSectionResizeMode(COL_NAME, QHeaderView.ResizeMode.Fixed)
            header.setSectionResizeMode(COL_STATUS, QHeaderView.ResizeMode.ResizeToContents)
            header.setSectionResizeMode(COL_PROGRESS, QHeaderView.ResizeMode.Fixed)
            header.setSectionResizeMode(COL_SIZE, QHeaderView.ResizeMode.ResizeToContents)
            header.setSectionResizeMode(COL_SPEED, QHeaderView.ResizeMode.ResizeToContents)
            header.setSectionResizeMode(COL_SOURCE, QHeaderView.ResizeMode.ResizeToContents)
            self.setColumnWidth(COL_PROGRESS, scaled(130))
            header.sectionResized.connect(self._on_section_resized)

        self.setItemDelegateForColumn(COL_PROGRESS, ProgressBarDelegate(self))

        self.lbl_empty = QLabel(self.viewport())
        self.lbl_empty.setObjectName("MutedText")
        self.lbl_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_empty.setWordWrap(True)
        self.lbl_empty.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._update_empty_hint()

        self.itemSelectionChanged.connect(self._on_selection_changed)
        self.cellDoubleClicked.connect(self._on_cell_double_clicked)
        self.customContextMenuRequested.connect(self._on_context_menu)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit_name_column()
        self._place_empty_hint()

    def _on_section_resized(self, column: int, _old: int, _new: int) -> None:
        if column != COL_NAME:
            self._fit_name_column()

    def _fit_name_column(self) -> None:
        """Give the name column the spare width; when there is none, the table scrolls."""
        others = sum(self.columnWidth(c) for c in range(self.columnCount()) if c != COL_NAME)
        spare = self.viewport().width() - others
        self.setColumnWidth(COL_NAME, max(scaled(_MIN_NAME_WIDTH), spare))

    def _place_empty_hint(self) -> None:
        margin = scaled(24)
        self.lbl_empty.setGeometry(self.viewport().rect().adjusted(margin, 0, -margin, 0))

    def _update_empty_hint(self) -> None:
        """Say what to do next when the list has no rows."""
        empty = self.rowCount() == 0
        hint = tr(
            "table.empty.filter"
            if self._all_tasks or self._active_filter != TreeFilterKey.ALL
            else "table.empty.all"
        )
        self.lbl_empty.setText(hint)
        self.lbl_empty.setVisible(empty)
        self._place_empty_hint()
        # Screen readers read the description when focus enters the empty table
        self.setAccessibleDescription(hint if empty else tr("table.description"))

    @property
    def selected_task_id(self) -> str | None:
        """Return task_id of the currently selected row, or None."""
        row = self.currentRow()
        if row < 0:
            return None
        item = self.item(row, COL_NAME)
        if item is None:
            return None
        raw = item.data(_ROLE_TASK_ID)
        return str(raw) if isinstance(raw, str) else None

    def get_task(self, task_id: str) -> DownloadTask | None:
        """Return the cached DownloadTask by ID."""
        return self._task_map.get(task_id)

    def set_filter(self, filter_key: TreeFilterKey) -> None:
        """Switch active category/status filter and rebuild visible rows."""
        self._active_filter = filter_key
        self._rebuild_rows(preserve_task_id=self.selected_task_id)

    def set_tasks(self, tasks: list[DownloadTask], *, select_task_id: str | None = None) -> None:
        """Replace task dataset from SQLite and refresh visible table rows."""
        preserved = select_task_id or self.selected_task_id
        self._all_tasks = list(tasks)
        self._task_map = {t.task_id: t for t in self._all_tasks}
        self._rebuild_rows(preserve_task_id=preserved)

    def apply_live_snapshot(self, snapshot: ProgressSnapshot, task: DownloadTask | None) -> None:
        """Update a running task row in-place without rebuilding the entire table."""
        tid = snapshot.task_id
        self._live_percent[tid] = max(0, min(100, snapshot.percent))

        if snapshot.status == TaskStatus.DOWNLOADING:
            speed_str = format_speed(snapshot.speed_bps)
            eta_str = format_eta(snapshot.eta_seconds)
            threads = (
                tr("table.threads_short", threads=snapshot.active_threads)
                if snapshot.active_threads > 1
                else ""
            )
            self._live_metrics[tid] = f"{speed_str} · {eta_str}{threads}"
        elif snapshot.status == TaskStatus.PAUSED:
            self._live_metrics[tid] = tr("table.paused")
        elif snapshot.status == TaskStatus.ASSEMBLING:
            self._live_metrics[tid] = tr("table.assembling")
        else:
            self._live_metrics[tid] = "—"

        if task is not None:
            task.status = snapshot.status
            task.downloaded_bytes = snapshot.downloaded_bytes
            if snapshot.total_bytes:
                task.total_bytes = snapshot.total_bytes
            if tid not in self._task_map:
                self._all_tasks.insert(0, task)
                self._task_map[tid] = task
                self._rebuild_rows(preserve_task_id=self.selected_task_id or tid)
                return

        row = self._row_by_task_id.get(tid)
        if row is None or task is None:
            return
        self._populate_row(row, task)

    def _rebuild_rows(self, *, preserve_task_id: str | None) -> None:
        """Render rows matching the active tree filter while keeping selection stable."""
        visible = [t for t in self._all_tasks if task_matches_filter(t, self._active_filter)]

        self.setUpdatesEnabled(False)
        try:
            self.setRowCount(len(visible))
            self._row_by_task_id.clear()
            restore_row: int | None = None

            for row_idx, task in enumerate(visible):
                self._row_by_task_id[task.task_id] = row_idx
                self._populate_row(row_idx, task)
                if preserve_task_id and task.task_id == preserve_task_id:
                    restore_row = row_idx

            if restore_row is not None:
                self.selectRow(restore_row)
            elif visible:
                self.selectRow(0)
        finally:
            self.setUpdatesEnabled(True)
        self._update_empty_hint()

        selected = self.selected_task_id
        self.task_selected.emit(selected or "")

    def _on_theme_changed(self) -> None:
        """Recolour status text and progress bars after the theme changes."""
        for row in range(self.rowCount()):
            status_item = self.item(row, COL_STATUS)
            progress_item = self.item(row, COL_PROGRESS)
            if status_item is None or progress_item is None:
                continue
            try:
                status = TaskStatus(str(progress_item.data(_ROLE_STATUS)))
            except ValueError:
                continue
            status_item.setForeground(QColor(status_accent_color(status)))
            status_item.setIcon(status_icon(status))
            name_item = self.item(row, COL_NAME)
            task = self._task_map.get(str(name_item.data(_ROLE_TASK_ID))) if name_item else None
            if name_item is not None and task is not None:
                name_item.setIcon(category_icon(task.category))
        self.viewport().update()

    def _populate_row(self, row: int, task: DownloadTask) -> None:
        """Populate or refresh all 6 columns for a single DownloadTask."""
        display_name = task.filename or task.url
        name_item = QTableWidgetItem(category_icon(task.category), display_name)
        name_item.setData(_ROLE_TASK_ID, task.task_id)
        name_item.setToolTip(str(task.target_path or task.url))

        status_item = QTableWidgetItem(status_icon(task.status), status_display_label(task.status))
        status_item.setForeground(QColor(status_accent_color(task.status)))

        percent = self._live_percent.get(task.task_id, _compute_task_percent(task))
        if task.status in {TaskStatus.COMPLETED, TaskStatus.SKIPPED}:
            percent = 100
        progress_item = QTableWidgetItem(f"{percent}%")
        progress_item.setData(_ROLE_PERCENT, percent)
        progress_item.setData(_ROLE_STATUS, task.status.value)

        size_text = (
            format_bytes(task.total_bytes)
            if task.total_bytes
            else (format_bytes(task.downloaded_bytes) if task.downloaded_bytes > 0 else "—")
        )
        size_item = QTableWidgetItem(size_text)
        size_item.setFont(self._mono_font)
        align_right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        size_item.setTextAlignment(align_right)

        speed_text = self._live_metrics.get(task.task_id, "—")
        if task.status not in ACTIVE_STATUSES:
            speed_text = "—"
        speed_item = QTableWidgetItem(speed_text)
        speed_item.setFont(self._mono_font)

        source_item = QTableWidgetItem(task.site_key or "—")

        self.setItem(row, COL_NAME, name_item)
        self.setItem(row, COL_STATUS, status_item)
        self.setItem(row, COL_PROGRESS, progress_item)
        self.setItem(row, COL_SIZE, size_item)
        self.setItem(row, COL_SPEED, speed_item)
        self.setItem(row, COL_SOURCE, source_item)

    def keyPressEvent(self, e: QKeyEvent) -> None:
        """Support full keyboard shortcuts: Enter, Space, Delete, Shift+F10/Menu."""

        tid = self.selected_task_id
        key = e.key()
        if tid:
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.open_file_requested.emit(tid)
                return
            if key == Qt.Key.Key_Space:
                self.pause_toggle_requested.emit(tid)
                return
            if key == Qt.Key.Key_Delete:
                self.delete_requested.emit(tid)
                return
            if key == Qt.Key.Key_Menu or (
                key == Qt.Key.Key_F10
                and bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            ):
                row = self.currentRow()
                model = self.model()
                rect = (
                    self.visualRect(model.index(row, COL_NAME))
                    if row >= 0 and model is not None
                    else QRect()
                )
                self._on_context_menu(rect.center())
                return

        super().keyPressEvent(e)

    def _on_selection_changed(self) -> None:
        self.task_selected.emit(self.selected_task_id or "")

    def _on_cell_double_clicked(self, row: int, column: int) -> None:
        del column
        item = self.item(row, COL_NAME)
        if item is None:
            return
        raw = item.data(_ROLE_TASK_ID)
        if isinstance(raw, str):
            self.open_file_requested.emit(raw)

    def _on_context_menu(self, pos: QPoint) -> None:
        tid = self.selected_task_id
        if not tid:
            return
        task = self._task_map.get(tid)
        if task is None:
            return

        task_id: str = tid
        has_file = task.target_path is not None and task.target_path.is_file()
        is_active = task.status in ACTIVE_STATUSES

        menu = QMenu(self)

        act_open = menu.addAction(icon("file"), tr("table.menu.open"))
        if act_open is not None:
            act_open.setEnabled(has_file)
            act_open.triggered.connect(lambda: self.open_file_requested.emit(task_id))

        act_reveal = menu.addAction(icon("folder"), tr("table.menu.reveal"))
        if act_reveal is not None:
            act_reveal.setEnabled(task.target_path is not None)
            act_reveal.triggered.connect(lambda: self.reveal_folder_requested.emit(task_id))

        menu.addSeparator()

        if is_active:
            pause_label = (
                tr("main.resume") if task.status == TaskStatus.PAUSED else tr("main.pause")
            )
            paused = task.status == TaskStatus.PAUSED
            act_pause = menu.addAction(icon("play" if paused else "pause"), pause_label)
            if act_pause is not None:
                act_pause.triggered.connect(lambda: self.pause_toggle_requested.emit(task_id))

        can_start = not is_active and not self.busy
        saved = SavedData.NONE if is_active else self.saved_data(task_id)
        act_retry = menu.addAction(icon("restart"), retry_label(saved))
        if act_retry is not None:
            act_retry.setEnabled(can_start)
            act_retry.triggered.connect(lambda: self.retry_requested.emit(task_id))

        if saved is SavedData.FINISHED:
            act_save = menu.addAction(icon("folder"), tr("table.menu.save_elsewhere"))
            if act_save is not None:
                act_save.setEnabled(can_start)
                act_save.triggered.connect(lambda: self.save_elsewhere_requested.emit(task_id))
        if saved is SavedData.PART:
            act_link = menu.addAction(icon("link"), tr("table.menu.new_link"))
            if act_link is not None:
                act_link.setEnabled(can_start)
                act_link.triggered.connect(lambda: self.new_link_requested.emit(task_id))

        menu.addSeparator()

        act_sha = menu.addAction(icon("shield"), tr("table.menu.copy_sha"))
        if act_sha is not None:
            act_sha.setEnabled(bool(task.sha256))
            act_sha.triggered.connect(lambda: self.copy_sha256_requested.emit(task_id))

        act_url = menu.addAction(icon("link"), tr("table.menu.copy_url"))
        if act_url is not None:
            act_url.triggered.connect(lambda: self.copy_url_requested.emit(task_id))

        menu.addSeparator()

        act_delete = menu.addAction(icon("trash"), tr("table.menu.delete") + "…")
        if act_delete is not None:
            act_delete.setEnabled(not is_active)
            act_delete.triggered.connect(lambda: self.delete_requested.emit(task_id))

        viewport = self.viewport()
        global_pos = viewport.mapToGlobal(pos) if viewport is not None else self.mapToGlobal(pos)
        menu.exec(global_pos)

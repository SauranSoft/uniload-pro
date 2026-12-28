"""Explorer-style downloads table with custom progress bar delegate and context menu."""

from __future__ import annotations

import re
from bisect import bisect_left
from collections.abc import Callable, Iterable
from itertools import groupby
from typing import Final, NamedTuple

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
from uniload_core.models import (
    DownloadTask,
    MediaCategory,
    ProgressSnapshot,
    SavedData,
    TaskStatus,
)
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

# The speed changes all the time and only a running download has one
SORT_COLUMNS: Final[tuple[int, ...]] = (
    COL_NAME, COL_STATUS, COL_PROGRESS, COL_SIZE, COL_SOURCE,
)

# These columns are as wide as their longest text
_CONTENT_COLUMNS: Final[tuple[int, ...]] = (COL_STATUS, COL_SIZE, COL_SPEED, COL_SOURCE)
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


def column_title(column: int) -> str:
    """Name a column of the list."""
    return tr(_HEADER_KEYS[column])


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


def _natural_key(text: str) -> list[tuple[int, int, str]]:
    """Order names as Explorer does: file2 comes before file10."""
    pieces = re.split(r"([0-9]+)", text.casefold())
    return [(0, int(p), "") if i % 2 else (1, 0, p) for i, p in enumerate(pieces) if p]


def _longest_in_order(places: list[int]) -> set[int]:
    """Return the most of these places that already stand in ascending order."""
    ends: list[int] = []  # The smallest end of an ascending run of each length
    lengths = []
    for place in places:
        length = bisect_left(ends, place)
        ends[length : length + 1] = [place]
        lengths.append(length)
    wanted, chosen = len(ends) - 1, set()
    for place, length in zip(reversed(places), reversed(lengths), strict=True):
        if length == wanted:
            chosen.add(place)
            wanted -= 1
    return chosen


def _take_over(task: DownloadTask, snapshot: ProgressSnapshot) -> None:
    """Bring a record up to date with the last news about its download."""
    task.status = snapshot.status
    if snapshot.status in ACTIVE_STATUSES:
        # The last snapshot of a failed download has no numbers; the history has them
        task.downloaded_bytes = snapshot.downloaded_bytes
    if snapshot.total_bytes:
        task.total_bytes = snapshot.total_bytes


def _live_text(snapshot: ProgressSnapshot) -> str:
    """Describe a running download in the speed column."""
    if snapshot.is_offline and snapshot.status is not TaskStatus.PAUSED:
        return tr("table.offline")
    if snapshot.status is TaskStatus.DOWNLOADING:
        threads = (
            tr("table.threads_short", threads=snapshot.active_threads)
            if snapshot.active_threads > 1
            else ""
        )
        speed = format_speed(snapshot.speed_bps)
        return f"{speed} · {format_eta(snapshot.eta_seconds)}{threads}"
    if snapshot.status is TaskStatus.PAUSED:
        return tr("table.paused")
    if snapshot.status is TaskStatus.ASSEMBLING:
        return tr("table.assembling")
    return "—"


def _runs(flags: Iterable[bool]) -> list[tuple[int, int]]:
    """Return the first place and the length of every unbroken run of true values."""
    runs = []
    for flag, group in groupby(enumerate(flags), key=lambda pair: pair[1]):
        if flag:
            places = [place for place, _flag in group]
            runs.append((places[0], len(places)))
    return runs


class _Row(NamedTuple):
    """What one row of the table shows."""

    name: str
    hint: str
    category: MediaCategory
    status: TaskStatus
    percent: int
    size: str
    speed: str
    source: str

    def cells(self) -> tuple[tuple[object, ...], ...]:
        """Return what each cell shows, to find the cells that have to change."""
        return (
            (self.name, self.hint, self.category),
            (self.status,),
            (self.percent, self.status),
            (self.size,),
            (self.speed,),
            (self.source,),
        )

    def fill(self, column: int, item: QTableWidgetItem) -> None:
        """Write one cell."""
        if column == COL_NAME:
            item.setText(self.name)
            item.setToolTip(self.hint)
            item.setIcon(category_icon(self.category))
        elif column == COL_STATUS:
            item.setText(status_display_label(self.status))
            item.setIcon(status_icon(self.status))
            item.setForeground(QColor(status_accent_color(self.status)))
        elif column == COL_PROGRESS:
            item.setText(f"{self.percent}%")
            item.setData(_ROLE_PERCENT, self.percent)
            item.setData(_ROLE_STATUS, self.status.value)
        elif column == COL_SIZE:
            item.setText(self.size)
        elif column == COL_SPEED:
            item.setText(self.speed)
        else:
            item.setText(self.source)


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
    sort_changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(0, len(_HEADER_KEYS), parent)
        self._all_tasks: list[DownloadTask] = []
        self._task_map: dict[str, DownloadTask] = {}
        # The last news about running downloads
        self._live: dict[str, ProgressSnapshot] = {}
        # The tasks of the rows from top to bottom, and what the rows show
        self._row_ids: list[str] = []
        self._shown: dict[str, _Row] = {}
        self._changing_rows = False
        self._active_filter: TreeFilterKey = TreeFilterKey.ALL
        # Column and whether it is descending; None: in the order of adding, newest first
        self._sort: tuple[int, bool] | None = None
        self._mono_font = create_mono_font(9)
        # Set by the window: some commands are not for the queue and wait until it is done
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
            # ResizeToContents would measure all the rows after every changed cell
            header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
            self.setColumnWidth(COL_PROGRESS, scaled(130))
            header.sectionResized.connect(self._on_section_resized)
            header.setSectionsClickable(True)
            header.sectionClicked.connect(self._on_header_clicked)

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

    def _fit_content_columns(self) -> None:
        """Make the other columns as wide as their longest text."""
        for column in _CONTENT_COLUMNS:
            self.resizeColumnToContents(column)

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
        """Show another part of the list."""
        self._active_filter = filter_key
        self._show_rows(new_filter=True)

    def select_task(self, task_id: str) -> None:
        """Make the row of a download the current one, if the filter shows it."""
        if task_id in self._shown and task_id != self.selected_task_id:
            column = max(COL_NAME, self.currentColumn())
            self.setCurrentCell(self._row_ids.index(task_id), column)

    @property
    def sort_order(self) -> tuple[int, bool] | None:
        """Return the column of the sorting and whether it is descending."""
        return self._sort

    def set_sort_order(self, order: tuple[int, bool] | None) -> None:
        """Sort the list by a column; None brings back the order of adding."""
        self._sort = order
        header = self.horizontalHeader()
        header.setSortIndicatorShown(order is not None)
        if order is not None:
            is_descending = order[1]
            header.setSortIndicator(
                order[0],
                Qt.SortOrder.DescendingOrder if is_descending else Qt.SortOrder.AscendingOrder,
            )
        for column, key in enumerate(_HEADER_KEYS):
            spoken = self.sort_text() if order and order[0] == column else tr(key)
            item = self.horizontalHeaderItem(column)
            if item is not None:
                item.setData(Qt.ItemDataRole.AccessibleTextRole, spoken)
        self._show_rows()
        self.scrollTo(self.currentIndex())
        self.sort_changed.emit()

    def sort_text(self) -> str:
        """Name the sorting for a screen reader."""
        if self._sort is None:
            return tr("table.sort.added")
        column, is_descending = self._sort
        direction = tr("table.sort.descending" if is_descending else "table.sort.ascending")
        return f"{tr(_HEADER_KEYS[column])}, {direction}"

    def _on_header_clicked(self, column: int) -> None:
        """Ascending, then descending, then the order of adding again."""
        if column not in SORT_COLUMNS:
            return
        if self._sort == (column, False):
            self.set_sort_order((column, True))
        elif self._sort == (column, True):
            self.set_sort_order(None)
        else:
            self.set_sort_order((column, False))

    def _in_order(self, tasks: list[DownloadTask]) -> list[DownloadTask]:
        if self._sort is None:
            return tasks
        column, is_descending = self._sort

        def key(task: DownloadTask) -> object:
            row = self._describe(task)
            if column == COL_PROGRESS:
                return row.percent
            if column == COL_SIZE:
                return task.total_bytes or task.downloaded_bytes
            if column == COL_STATUS:
                return status_display_label(row.status).casefold()
            return _natural_key(row.name if column == COL_NAME else row.source)

        return sorted(tasks, key=key, reverse=is_descending)  # type: ignore[arg-type]

    @property
    def tasks(self) -> list[DownloadTask]:
        """Return all the downloads, also those that the filter hides."""
        return self._all_tasks

    def add_tasks(self, tasks: list[DownloadTask]) -> None:
        """Put new downloads at the top; known ones take the places of their older records."""
        newer = {task.task_id: task for task in tasks}
        known = [newer.pop(task.task_id, task) for task in self._all_tasks]
        added = sorted(newer.values(), key=lambda task: task.created_at, reverse=True)
        self.set_tasks([*added, *known])

    def set_tasks(self, tasks: list[DownloadTask], *, select_task_id: str | None = None) -> None:
        """Show the history as it is now; the user stays at the same row."""
        self._all_tasks = list(tasks)
        self._task_map = {t.task_id: t for t in self._all_tasks}
        running = {t.task_id: t for t in self._all_tasks if t.status in ACTIVE_STATUSES}
        self._live = {tid: live for tid, live in self._live.items() if tid in running}
        for tid, live in self._live.items():
            # The history does not follow every step of a running download
            _take_over(running[tid], live)
        self._show_rows(select=select_task_id)

    def apply_live_snapshot(self, snapshot: ProgressSnapshot, task: DownloadTask | None) -> None:
        """Show the progress of a running download in its row.

        The task can be a newer record than the one in the list and takes its place.
        """
        tid = snapshot.task_id
        if snapshot.status in ACTIVE_STATUSES:
            self._live[tid] = snapshot
        else:
            self._live.pop(tid, None)
        if task is None:
            return

        _take_over(task, snapshot)
        self.put_task(task)

    def put_task(self, task: DownloadTask) -> None:
        """Show the newest record of one download."""
        tid = task.task_id
        if task.status not in ACTIVE_STATUSES:
            self._live.pop(tid, None)
        if tid not in self._task_map:
            self._all_tasks.insert(0, task)
        elif self._task_map[tid] is not task:
            self._all_tasks = [task if t.task_id == tid else t for t in self._all_tasks]
        self._task_map[tid] = task
        if task_matches_filter(task, self._active_filter) != (tid in self._shown):
            self._show_rows()
        elif tid in self._shown:
            self._write_row(self._row_ids.index(tid), task)

    def _show_rows(self, *, select: str | None = None, new_filter: bool = False) -> None:
        """Bring the rows in line with the list and leave alone all that has not changed.

        Rows are inserted and removed where the list has changed, so the current cell, the
        selection and the place on the screen stay with their rows.
        """
        visible = self._in_order(
            [t for t in self._all_tasks if task_matches_filter(t, self._active_filter)]
        )
        order = {task.task_id: row for row, task in enumerate(visible)}
        kept = [tid for tid in self._row_ids if tid in order]
        # Rows that change places because of the sorting are removed and inserted again
        in_place = _longest_in_order([order[tid] for tid in kept])
        kept = [tid for tid in kept if order[tid] in in_place]
        staying = set(kept)

        current, row = self.selected_task_id, self.currentRow()
        column = max(COL_NAME, self.currentColumn())
        nearby = [current]
        if current is not None and not new_filter:
            # After deleting, the next row is selected, or the last one
            nearby += self._row_ids[row + 1 :] + self._row_ids[:row][::-1]
        target = next((tid for tid in (select, *nearby, *order) if tid in order), None)

        top = self.rowAt(0)
        first_on_screen = None
        if top > 0 and not new_filter:
            first_on_screen = next((tid for tid in self._row_ids[top:] if tid in staying), None)

        self._changing_rows = True
        self.setUpdatesEnabled(False)
        try:
            if target is not None and target in staying and target != current:
                # Before the removing, or Qt would choose a neighbour of its own
                self.setCurrentCell(self._row_ids.index(target), column)
            model = self.model()
            for first, count in reversed(_runs(tid not in staying for tid in self._row_ids)):
                model.removeRows(first, count)
            for first, count in _runs(tid not in staying for tid in order):
                model.insertRows(first, count)
            self._row_ids = list(order)
            self._shown = {tid: self._shown[tid] for tid in kept}
            for place, task in enumerate(visible):
                self._write_row(place, task, fit=False)
            self._fit_content_columns()

            if first_on_screen is not None:
                self._move_view(order[first_on_screen] - top)
            if target is not None and target not in staying:
                self.setCurrentCell(order[target], column)
            if new_filter:
                self.scrollTo(self.currentIndex())
        finally:
            self.setUpdatesEnabled(True)
            self._changing_rows = False
        self._update_empty_hint()
        self._on_selection_changed()

    def _move_view(self, rows: int) -> None:
        """Scroll by a number of rows that were added or removed above the visible ones."""
        if rows == 0:
            return
        per_row = self.verticalScrollMode() is QAbstractItemView.ScrollMode.ScrollPerItem
        step = 1 if per_row else self.verticalHeader().defaultSectionSize()
        # The scroll bar has to know the new number of rows first
        self.executeDelayedItemsLayout()
        bar = self.verticalScrollBar()
        bar.setValue(bar.value() + rows * step)

    def _on_theme_changed(self) -> None:
        """Recolour status text and progress bars after the theme changes."""
        for row, tid in enumerate(self._row_ids):
            for column in (COL_NAME, COL_STATUS):
                item = self.item(row, column)
                if item is not None:
                    self._shown[tid].fill(column, item)
        self._fit_content_columns()
        self.viewport().update()

    def _describe(self, task: DownloadTask) -> _Row:
        """Return what the row of a task has to show."""
        live = self._live.get(task.task_id) if task.status in ACTIVE_STATUSES else None
        percent = _compute_task_percent(task) if live is None else live.percent
        size = task.total_bytes or task.downloaded_bytes
        return _Row(
            name=task.filename or task.url,
            hint=str(task.target_path or task.url),
            category=task.category,
            status=task.status,
            percent=max(0, min(100, percent)),
            size=format_bytes(size) if size > 0 else "—",
            speed="—" if live is None else _live_text(live),
            source=task.site_key or "—",
        )

    def _write_row(self, row: int, task: DownloadTask, *, fit: bool = True) -> None:
        """Show a task in its row, writing only the cells that differ."""
        new, old = self._describe(task), self._shown.get(task.task_id)
        if new == old:
            return
        self._shown[task.task_id] = new
        if old is None:
            for column in range(len(_HEADER_KEYS)):
                item = QTableWidgetItem()
                if column in {COL_SIZE, COL_SPEED}:
                    item.setFont(self._mono_font)
                if column == COL_SIZE:
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                elif column == COL_NAME:
                    item.setData(_ROLE_TASK_ID, task.task_id)
                new.fill(column, item)
                self.setItem(row, column, item)
            return
        for column, (now, before) in enumerate(zip(new.cells(), old.cells(), strict=True)):
            cell = self.item(row, column)
            if now == before or cell is None:
                continue
            new.fill(column, cell)
            if fit and column in _CONTENT_COLUMNS:
                # Only wider: a column that follows every change of the speed flickers
                needed = self.sizeHintForIndex(self.model().index(row, column)).width()
                if needed > self.columnWidth(column):
                    self.setColumnWidth(column, needed)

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
        if not self._changing_rows:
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
        is_waiting = task.status is TaskStatus.PENDING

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

        if is_active and not is_waiting:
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
            act_retry.setEnabled(not is_active)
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
            act_delete.setEnabled(not is_active or is_waiting)
            act_delete.triggered.connect(lambda: self.delete_requested.emit(task_id))

        viewport = self.viewport()
        global_pos = viewport.mapToGlobal(pos) if viewport is not None else self.mapToGlobal(pos)
        menu.exec(global_pos)

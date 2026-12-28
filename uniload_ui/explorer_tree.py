"""Windows Explorer-style navigation tree with live counters and folder actions."""

from __future__ import annotations

import logging
from enum import StrEnum
from pathlib import Path
from typing import Final

from PySide6.QtCore import QPoint, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMenu, QTreeWidget, QTreeWidgetItem, QWidget

from uniload_core.i18n import tr
from uniload_core.models import DownloadTask, MediaCategory, TaskStatus
from uniload_core.storage import AppPaths, get_category_root_dir
from uniload_ui.icons import icon
from uniload_ui.theme import scaled, theme_notifier

logger = logging.getLogger(__name__)

_ACTIVE_STATUSES: Final[frozenset[TaskStatus]] = frozenset(
    {
        TaskStatus.PENDING,
        TaskStatus.INSPECTING,
        TaskStatus.DOWNLOADING,
        TaskStatus.PAUSED,
        TaskStatus.ASSEMBLING,
    }
)
_DONE_STATUSES: Final[frozenset[TaskStatus]] = frozenset(
    {
        TaskStatus.COMPLETED,
        TaskStatus.SKIPPED,
    }
)
_ERROR_STATUSES: Final[frozenset[TaskStatus]] = frozenset(
    {
        TaskStatus.FAILED,
        TaskStatus.CANCELLED,
    }
)


class TreeFilterKey(StrEnum):
    """Filter keys represented by selectable nodes in the Explorer navigation tree."""

    ALL = "all"
    ACTIVE = "active"
    COMPLETED = "completed"
    ERRORS = "errors"
    VIDEO = "video"
    AUDIO = "audio"
    FILES = "files"


_NODE_ICONS: dict[str, str] = {
    "all": "inbox",
    "active": "bolt",
    "completed": "check_circle",
    "errors": "alert",
    "video": "film",
    "audio": "headphones",
    "files": "package",
}


def _node_label(key: TreeFilterKey) -> str:
    """Return a tree node caption in the interface language."""
    return tr(f"tree.{key.name.lower()}")

_FOLDER_KEY_TO_CATEGORY: Final[dict[TreeFilterKey, MediaCategory]] = {
    TreeFilterKey.VIDEO: MediaCategory.VIDEO,
    TreeFilterKey.AUDIO: MediaCategory.AUDIO,
    TreeFilterKey.FILES: MediaCategory.FILE,
}


def task_matches_filter(task: DownloadTask, filter_key: TreeFilterKey) -> bool:
    """Return True if a DownloadTask belongs to the selected navigation tree filter."""
    if filter_key == TreeFilterKey.ALL:
        return True
    if filter_key == TreeFilterKey.ACTIVE:
        return task.status in _ACTIVE_STATUSES
    if filter_key == TreeFilterKey.COMPLETED:
        return task.status in _DONE_STATUSES
    if filter_key == TreeFilterKey.ERRORS:
        return task.status in _ERROR_STATUSES
    if filter_key == TreeFilterKey.VIDEO:
        return task.category == MediaCategory.VIDEO
    if filter_key == TreeFilterKey.AUDIO:
        return task.category == MediaCategory.AUDIO
    if filter_key == TreeFilterKey.FILES:
        return task.category == MediaCategory.FILE
    return True


def open_folder_in_explorer(folder_path: Path, *, create: bool = False) -> bool:
    """Open a folder in Windows Explorer safely, without a shell; False if it is not there.

    Only the program's own download folders are created: they may not have been used yet.
    """
    try:
        if create:
            folder_path.mkdir(parents=True, exist_ok=True)
        if not folder_path.is_dir():
            return False
    except OSError as exc:
        logger.info("The folder cannot be opened: %s", exc)
        return False
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder_path.resolve())))


class ExplorerTree(QTreeWidget):
    """Left-hand Windows Explorer-style tree filtering downloads by status and folder."""

    filter_changed = Signal(str)
    folder_opened = Signal(str)
    folder_missing = Signal(str)

    def __init__(self, paths: AppPaths, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._paths = paths
        self._nodes: dict[TreeFilterKey, QTreeWidgetItem] = {}

        self.setObjectName("ExplorerTree")
        self.setHeaderHidden(True)
        self.setIndentation(14)
        self.setAnimated(True)
        self.setUniformRowHeights(True)
        self.setRootIsDecorated(True)
        # The splitter lets people widen it; a small minimum leaves room for the table
        self.setMinimumWidth(scaled(170))
        self.setMaximumWidth(scaled(340))
        self.setAccessibleName(tr("tree.accessible"))
        self.setAccessibleDescription(tr("tree.description"))
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

        self.setIconSize(QSize(scaled(16), scaled(16)))
        self._populate_tree()
        self._apply_icons()
        theme_notifier().changed.connect(self._apply_icons)
        self.currentItemChanged.connect(self._on_current_item_changed)
        self.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.customContextMenuRequested.connect(self._on_context_menu)

    def _populate_tree(self) -> None:
        """Build the two Explorer groups: Overview and Windows Explorer Folders."""
        overview_group = QTreeWidgetItem(self, [tr("tree.overview")])
        overview_group.setFlags(Qt.ItemFlag.ItemIsEnabled)
        overview_group.setExpanded(True)

        for key in (
            TreeFilterKey.ALL,
            TreeFilterKey.ACTIVE,
            TreeFilterKey.COMPLETED,
            TreeFilterKey.ERRORS,
        ):
            item = QTreeWidgetItem(overview_group, [f"{_node_label(key)} (0)"])
            item.setData(0, Qt.ItemDataRole.UserRole, key.value)
            self._nodes[key] = item

        folders_group = QTreeWidgetItem(self, [tr("tree.folders")])
        folders_group.setFlags(Qt.ItemFlag.ItemIsEnabled)
        folders_group.setExpanded(True)

        for key in (
            TreeFilterKey.VIDEO,
            TreeFilterKey.AUDIO,
            TreeFilterKey.FILES,
        ):
            item = QTreeWidgetItem(folders_group, [f"{_node_label(key)} (0)"])
            item.setData(0, Qt.ItemDataRole.UserRole, key.value)
            cat = _FOLDER_KEY_TO_CATEGORY[key]
            folder_path = get_category_root_dir(self._paths, cat)
            item.setToolTip(0, tr("tree.folder_tooltip", path=folder_path))
            self._nodes[key] = item

        self.setCurrentItem(self._nodes[TreeFilterKey.ALL])

    def _apply_icons(self) -> None:
        """Give every filter node its icon in the current theme's colours."""
        for key, node in self._nodes.items():
            node.setIcon(0, icon(_NODE_ICONS.get(key.name.lower(), "inbox")))

    def set_paths(self, paths: AppPaths) -> None:
        """Follow new download folders after the user changes them in the settings."""
        self._paths = paths
        for key, category in _FOLDER_KEY_TO_CATEGORY.items():
            node = self._nodes.get(key)
            if node is not None:
                folder_path = get_category_root_dir(paths, category)
                node.setToolTip(0, tr("tree.folder_tooltip", path=folder_path))

    @property
    def current_filter(self) -> TreeFilterKey:
        """Return the currently selected TreeFilterKey."""
        item = self.currentItem()
        if item is None:
            return TreeFilterKey.ALL
        raw = item.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(raw, str):
            try:
                return TreeFilterKey(raw)
            except ValueError:
                return TreeFilterKey.ALL
        return TreeFilterKey.ALL

    def select_filter(self, key: TreeFilterKey) -> None:
        """Programmatically select a filter node in the tree."""
        node = self._nodes.get(key)
        if node is not None:
            self.setCurrentItem(node)

    def update_counts(self, tasks: list[DownloadTask]) -> None:
        """Refresh badge counters across all Overview and Explorer Folder nodes."""
        counts: dict[TreeFilterKey, int] = dict.fromkeys(TreeFilterKey, 0)
        counts[TreeFilterKey.ALL] = len(tasks)

        for task in tasks:
            if task.status in _ACTIVE_STATUSES:
                counts[TreeFilterKey.ACTIVE] += 1
            if task.status in _DONE_STATUSES:
                counts[TreeFilterKey.COMPLETED] += 1
            if task.status in _ERROR_STATUSES:
                counts[TreeFilterKey.ERRORS] += 1
            if task.category == MediaCategory.VIDEO:
                counts[TreeFilterKey.VIDEO] += 1
            elif task.category == MediaCategory.AUDIO:
                counts[TreeFilterKey.AUDIO] += 1
            else:
                counts[TreeFilterKey.FILES] += 1

        for key, item in self._nodes.items():
            item.setText(0, f"{_node_label(key)} ({counts[key]})")

    def _folder_for_item(self, item: QTreeWidgetItem | None) -> Path | None:
        if item is None:
            return None
        raw = item.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(raw, str):
            return None
        try:
            key = TreeFilterKey(raw)
        except ValueError:
            return None
        category = _FOLDER_KEY_TO_CATEGORY.get(key)
        if category is None:
            return None
        return get_category_root_dir(self._paths, category)

    def _on_current_item_changed(
        self,
        current: QTreeWidgetItem | None,
        previous: QTreeWidgetItem | None,
    ) -> None:
        del previous
        if current is None:
            return
        raw = current.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(raw, str):
            self.filter_changed.emit(raw)

    def _on_item_double_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        del column
        folder = self._folder_for_item(item)
        if folder is not None:
            self._open_and_emit(folder)

    def _on_context_menu(self, pos: QPoint) -> None:
        item = self.itemAt(pos)
        folder = self._folder_for_item(item)
        if folder is None:
            return

        target_folder: Path = folder
        menu = QMenu(self)
        action_open = menu.addAction(icon("folder"), tr("tree.open_folder"))
        if action_open is not None:
            action_open.triggered.connect(lambda: self._open_and_emit(target_folder))
        viewport = self.viewport()
        global_pos = viewport.mapToGlobal(pos) if viewport is not None else self.mapToGlobal(pos)
        menu.exec(global_pos)

    def _open_and_emit(self, folder: Path) -> None:
        is_open = open_folder_in_explorer(folder, create=True)
        (self.folder_opened if is_open else self.folder_missing).emit(str(folder))

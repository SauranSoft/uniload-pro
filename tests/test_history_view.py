"""The list of downloads: sorting, the place of the window, the taskbar, folders and disks."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

import uniload_ui.explorer_tree as tree_module
import uniload_ui.free_space as free_space_module
import uniload_ui.v13_app as app_module
from uniload_core import i18n
from uniload_core.i18n import tr
from uniload_core.manager import DownloadManager
from uniload_core.models import DownloadTask, ProgressSnapshot, TaskStatus
from uniload_ui.downloads_table import COL_NAME, COL_SIZE, COL_SPEED, _longest_in_order
from uniload_ui.taskbar import BarState
from uniload_ui.theme import THEME_DARK, apply_app_theme
from uniload_ui.v13_app import UniLoadV13Window


@pytest.fixture
def window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[UniLoadV13Window]:
    existing: object = QApplication.instance()
    app = existing if isinstance(existing, QApplication) else QApplication([])
    i18n.set_language("ru")
    apply_app_theme(app, THEME_DARK)
    monkeypatch.setattr(app_module, "play_ui_sound", lambda _name: None)
    with DownloadManager(base_data_dir=tmp_path) as manager:
        view = UniLoadV13Window(manager, owns_manager=False)
        yield view
        view.close()


def _fill(window: UniLoadV13Window, sizes: dict[str, int]) -> None:
    for place, (name, size) in enumerate(sizes.items()):
        window.manager.db.upsert_task(
            DownloadTask(
                url=f"https://example.com/{name}",
                filename=name,
                status=TaskStatus.COMPLETED,
                total_bytes=size,
                created_at=f"2026-01-01T00:00:{place:02}+00:00",
            )
        )
    window.refresh_history()


def _names(window: UniLoadV13Window) -> list[str]:
    table = window.downloads_table
    items = [table.item(row, COL_NAME) for row in range(table.rowCount())]
    return [item.text() for item in items if item is not None]


def test_the_list_is_sorted_with_the_mouse_and_the_keyboard(window: UniLoadV13Window) -> None:
    _fill(window, {"file10.zip": 5, "File2.zip": 900, "a.zip": 70})
    table = window.downloads_table
    header = table.horizontalHeader()
    by_age = ["a.zip", "File2.zip", "file10.zip"]
    assert _names(window) == by_age
    table.selectRow(1)
    chosen = table.selected_task_id

    header.sectionClicked.emit(COL_NAME)
    assert _names(window) == ["a.zip", "File2.zip", "file10.zip"]
    header.sectionClicked.emit(COL_NAME)
    assert _names(window) == ["file10.zip", "File2.zip", "a.zip"]
    assert header.sortIndicatorOrder() is Qt.SortOrder.DescendingOrder
    item = table.horizontalHeaderItem(COL_NAME)
    assert item is not None
    spoken = item.data(Qt.ItemDataRole.AccessibleTextRole)
    assert spoken == "Имя файла, по убыванию"
    assert spoken in window.statusBar().currentMessage()

    window.sort_actions[COL_SIZE].trigger()
    assert _names(window) == ["file10.zip", "a.zip", "File2.zip"]
    window.action_descending.trigger()
    assert _names(window) == ["File2.zip", "a.zip", "file10.zip"]
    window._sync_sort_menu()
    assert window.action_descending.isChecked() and window.sort_actions[COL_SIZE].isChecked()
    assert table.selected_task_id == chosen

    header.sectionClicked.emit(COL_SPEED)
    assert table.sort_order == (COL_SIZE, True)
    window.sort_actions[None].trigger()
    assert _names(window) == by_age
    assert not header.isSortIndicatorShown()


def test_a_new_download_takes_its_place_in_the_sorting(window: UniLoadV13Window) -> None:
    _fill(window, {"a": 1, "c": 1})
    window.downloads_table.set_sort_order((COL_NAME, False))
    window.downloads_table.add_tasks([DownloadTask(url="https://example.com/b", filename="b")])
    assert _names(window) == ["a", "b", "c"]


def test_only_rows_out_of_order_are_moved() -> None:
    assert _longest_in_order([]) == set()
    assert _longest_in_order([4, 0, 1, 2, 3]) == {0, 1, 2, 3}
    assert len(_longest_in_order([5, 1, 4, 2, 3])) == 3
    assert len(_longest_in_order([3, 2, 1])) == 1


def test_all_rows_of_a_long_history_are_shown(window: UniLoadV13Window) -> None:
    window.manager.enqueue([f"https://example.com/{n}" for n in range(700)])
    window.refresh_history()
    assert window.downloads_table.rowCount() == 700


def test_the_window_comes_back_to_its_place(window: UniLoadV13Window) -> None:
    window.resize(window.width(), window.minimumHeight() + 31)
    window.show()
    window.close()
    again = UniLoadV13Window(window.manager, owns_manager=False)
    # The screen of a test may be narrower than the window, so only the height is compared
    assert again.height() == window.height() == window.minimumHeight() + 31
    again.close()


def test_a_damaged_place_is_ignored(window: UniLoadV13Window) -> None:
    window.manager.db.set_setting(app_module._GEOMETRY_KEY, "что-то")
    again = UniLoadV13Window(window.manager, owns_manager=False)
    assert again.width() > 0
    again.close()


@pytest.mark.parametrize(
    ("status", "total", "expected"),
    [
        (TaskStatus.INSPECTING, None, BarState.BUSY),
        (TaskStatus.DOWNLOADING, None, BarState.BUSY),
        (TaskStatus.DOWNLOADING, 100, BarState.NORMAL),
        (TaskStatus.PAUSED, 100, BarState.PAUSED),
    ],
)
def test_the_taskbar_follows_the_download(
    window: UniLoadV13Window, status: TaskStatus, total: int | None, expected: BarState
) -> None:
    window._show_on_taskbar(
        ProgressSnapshot(task_id="x", status=status, message="", percent=40, total_bytes=total)
    )
    assert window._taskbar._shown[0] is expected


def test_a_missing_folder_is_not_created(
    window: UniLoadV13Window, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    texts: list[str] = []
    monkeypatch.setattr(
        app_module.messages, "warning", lambda _parent, _title, text: texts.append(text)
    )
    gone = tmp_path / "gone"
    task = DownloadTask(
        url="https://x.org/a", status=TaskStatus.COMPLETED, target_path=gone / "a.zip"
    )
    window.manager.db.upsert_task(task)
    window.refresh_history()
    window.reveal_task_folder(task.task_id)
    assert not gone.exists()
    assert texts == [tr("main.folder_missing_text", path=gone)]


def test_a_folder_that_cannot_be_created_is_no_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[object] = []
    monkeypatch.setattr(
        tree_module.QDesktopServices, "openUrl", lambda url: opened.append(url) or True
    )
    (tmp_path / "file").write_bytes(b"")
    blocked = tmp_path / "file" / "folder"
    assert not tree_module.open_folder_in_explorer(blocked, create=True)
    assert opened == []
    assert tree_module.open_folder_in_explorer(tmp_path / "new", create=True)
    assert len(opened) == 1


def test_a_slow_disk_does_not_stop_the_window(
    window: UniLoadV13Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    answer = threading.Event()

    class _Usage:
        free = 5 * 1024**3

    def slow_usage(_path: Path) -> _Usage:
        answer.wait(10)
        return _Usage()

    monkeypatch.setattr(free_space_module.shutil, "disk_usage", slow_usage)
    window.lbl_env_disk.setText("")
    started = time.monotonic()
    for _ in range(3):
        window._refresh_environment_status()
    assert time.monotonic() - started < 2
    answer.set()
    deadline = time.monotonic() + 5
    while not window.lbl_env_disk.text() and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert "5" in window.lbl_env_disk.text()

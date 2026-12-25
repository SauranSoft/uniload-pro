"""15.1: fixes from the second interface audit (WCAG 2.2 and Apple HIG)."""

from __future__ import annotations

import dataclasses
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtGui import QAccessible, QAccessibleAnnouncementEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QMessageBox,
    QScrollArea,
    QWidget,
)

import uniload_core.components as components_module
import uniload_ui.v13_app as app_module
from uniload_core import i18n
from uniload_core.app_update import AppUpdateInfo, AppUpdater
from uniload_core.manager import DownloadManager
from uniload_core.models import (
    DownloadTask,
    EngineKind,
    MediaCategory,
    MediaFormat,
    ProbeResult,
    ProgressSnapshot,
    TaskStatus,
)
from uniload_core.settings import THEME_DARK, THEME_LIGHT
from uniload_core.transfer import TransferCancelledError, TransferMonitor
from uniload_ui import add_dialog, theme, widgets, workers
from uniload_ui.about_dialog import AboutDialog
from uniload_ui.app_update_dialog import AppUpdateDialog
from uniload_ui.components_dialog import ComponentsDialog
from uniload_ui.explorer_tree import TreeFilterKey
from uniload_ui.new_link_dialog import NewLinkDialog
from uniload_ui.settings_dialog import SettingsDialog
from uniload_ui.theme import DARK, LIGHT, Palette, apply_app_theme
from uniload_ui.v13_app import UniLoadV13Window
from uniload_ui.workers import ComponentTaskWorker

MB = 1024 * 1024
VIDEO_URL = "https://youtube.com/watch?v=1"
LONG_TITLE = "Очень длинное название видео о путешествии по Казахстану от Алматы до Актау " * 2


@pytest.fixture
def qapp() -> Iterator[QApplication]:
    existing: object = QApplication.instance()
    app = existing if isinstance(existing, QApplication) else QApplication([])
    i18n.set_language("ru")
    apply_app_theme(app, THEME_DARK)
    yield app
    apply_app_theme(app, THEME_DARK)


@pytest.fixture
def manager(tmp_path: Path) -> Iterator[DownloadManager]:
    with DownloadManager(base_data_dir=tmp_path / "appdata") as value:
        yield value


@pytest.fixture
def window(qapp: QApplication, manager: DownloadManager) -> Iterator[UniLoadV13Window]:
    del qapp
    value = UniLoadV13Window(manager, owns_manager=False)
    yield value
    value._active_worker = None  # noqa: SLF001
    value.close()


@pytest.fixture
def inspections(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record link checks instead of going to the network."""
    started: list[str] = []

    class _NoNetwork(add_dialog.InspectWorker):
        def start(self, *_args: object) -> None:
            started.append(self._url)

    monkeypatch.setattr(add_dialog, "InspectWorker", _NoNetwork)
    return started


def _probe(title: str = "clip") -> ProbeResult:
    return ProbeResult(
        source_url=VIDEO_URL,
        final_url=VIDEO_URL,
        filename="clip.mp4",
        title=title,
        engine=EngineKind.MEDIA,
        category=MediaCategory.VIDEO,
        site_key="youtube.com",
        formats=[
            MediaFormat(format_id="313", label="2160p", category=MediaCategory.VIDEO, ext="mp4")
        ],
    )


def _task(name: str, status: TaskStatus, **extra: object) -> DownloadTask:
    values: dict[str, object] = {
        "url": f"https://example.com/{name}",
        "engine": EngineKind.TURBO,
        "category": MediaCategory.FILE,
        "status": status,
        "filename": name,
        "site_key": "example.com",
        **extra,
    }
    return DownloadTask(**values)  # type: ignore[arg-type]


class _FakeWorker:
    def __init__(self) -> None:
        self.is_paused = False
        self.cancelled: list[bool] = []

    def isRunning(self) -> bool:  # noqa: N802 - mirrors QThread
        return True

    def wait(self, *_args: object) -> bool:
        return True

    def cancel(self, *, wipe: bool) -> None:
        self.cancelled.append(wipe)


def _luminance(color: str) -> float:
    channels = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(first: str, second: str) -> float:
    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


# --- New download window ----------------------------------------------------------------


def test_enter_in_the_link_field_only_checks_the_link(
    qapp: QApplication, manager: DownloadManager, inspections: list[str]
) -> None:
    dialog = add_dialog.AddDownloadDialog(manager, initial_url=VIDEO_URL)
    dialog.show()
    dialog.activateWindow()
    dialog.url_input.setFocus()
    qapp.processEvents()
    QTest.keyClick(dialog.url_input, Qt.Key.Key_Return)
    qapp.processEvents()
    assert inspections == [VIDEO_URL]
    assert dialog.isVisible() and dialog.download_request is None
    dialog.close()


def test_changing_the_link_forgets_the_previous_check(
    qapp: QApplication, manager: DownloadManager, inspections: list[str]
) -> None:
    dialog = add_dialog.AddDownloadDialog(manager, initial_url=VIDEO_URL)
    dialog.show()
    dialog.start_inspection()
    dialog._on_probe_ready(dialog._inspect_seq, _probe())  # noqa: SLF001
    dialog.combo_format.setCurrentIndex(dialog.combo_format.count() - 1)
    assert dialog.info_card.isVisible() and dialog.media_box.isVisible()

    dialog.url_input.setText("https://vimeo.com/999")
    qapp.processEvents()
    assert not dialog.info_card.isVisible() and not dialog.media_box.isVisible()
    dialog._accept_download()  # noqa: SLF001
    request = dialog.download_request
    assert request is not None
    assert request.url == "https://vimeo.com/999"
    assert request.selected_format_id is None and request.probe is None
    assert inspections == [VIDEO_URL]


def test_late_answer_about_the_previous_link_is_ignored(
    qapp: QApplication, manager: DownloadManager, inspections: list[str]
) -> None:
    del qapp
    dialog = add_dialog.AddDownloadDialog(manager, initial_url=VIDEO_URL)
    dialog.show()
    dialog.start_inspection()
    asked = dialog._inspect_seq  # noqa: SLF001
    dialog.url_input.setText("https://vimeo.com/999")
    dialog._on_probe_ready(asked, _probe())  # noqa: SLF001
    assert not dialog.info_card.isVisible()
    assert dialog._probe is None  # noqa: SLF001
    assert dialog.btn_inspect.isEnabled()
    assert inspections == [VIDEO_URL]
    dialog.close()


def test_add_dialog_grows_so_that_a_long_title_is_not_cut(
    qapp: QApplication, manager: DownloadManager, inspections: list[str]
) -> None:
    dialog = add_dialog.AddDownloadDialog(manager, initial_url=VIDEO_URL)
    dialog.show()
    dialog.start_inspection()
    dialog._on_probe_ready(dialog._inspect_seq, _probe(LONG_TITLE))  # noqa: SLF001
    qapp.processEvents()
    for label in (dialog.lbl_name, dialog.lbl_folder, dialog.lbl_integrity):
        assert label.height() >= label.heightForWidth(label.width()), label.text()
    assert dialog._scroll.verticalScrollBar().maximum() == 0  # noqa: SLF001
    assert inspections
    dialog.close()


# --- Keyboard and screen reader -----------------------------------------------------------


def test_tab_leaves_the_downloads_table(
    qapp: QApplication, manager: DownloadManager, window: UniLoadV13Window
) -> None:
    for index in range(3):
        manager.db.upsert_task(_task(f"{index}.zip", TaskStatus.FAILED))
    window.refresh_history()
    window.show()
    window.activateWindow()
    table = window.downloads_table
    table.setFocus()
    table.setCurrentCell(0, 0)
    qapp.processEvents()
    QTest.keyClick(table, Qt.Key.Key_Tab)
    assert QApplication.focusWidget() is not table
    table.setFocus()
    QTest.keyClick(table, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)
    assert QApplication.focusWidget() is not table


def test_status_messages_reach_a_running_screen_reader(
    window: UniLoadV13Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[str] = []

    class _Accessible:
        @staticmethod
        def isActive() -> bool:  # noqa: N802
            return True

        @staticmethod
        def updateAccessibility(event: QAccessibleAnnouncementEvent) -> None:  # noqa: N802
            assert event.type() == QAccessible.Event.Announcement
            sent.append(event.message())

    monkeypatch.setattr(widgets, "QAccessible", _Accessible)
    window._show_status_message("Скопировано")  # noqa: SLF001
    assert sent == ["Скопировано"]


@pytest.mark.parametrize("code", ["ru", "kk", "en"])
def test_button_names_contain_the_visible_text(
    qapp: QApplication, manager: DownloadManager, code: str
) -> None:
    """WCAG 2.2, 2.5.3: voice control users say what they see."""
    del qapp
    i18n.set_language(code)
    main = UniLoadV13Window(manager, owns_manager=False)
    dialogs: list[QWidget] = [
        main,
        add_dialog.AddDownloadDialog(manager),
        SettingsDialog(manager.settings, default_paths=manager.default_paths),
        NewLinkDialog(_task("part.zip", TaskStatus.FAILED), 1),
        ComponentsDialog(manager),
        AboutDialog(),
    ]
    try:
        for dialog in dialogs:
            for button in dialog.findChildren(QAbstractButton):
                visible = button.text().replace("&", "").strip()
                interface = QAccessible.queryAccessibleInterface(button)
                spoken = interface.text(QAccessible.Text.Name)
                if visible:
                    assert visible.casefold() in spoken.casefold(), (visible, spoken)
    finally:
        i18n.set_language("ru")
        for dialog in dialogs:
            dialog.close()


# --- What the user sees --------------------------------------------------------------------


@pytest.mark.parametrize("palette", [LIGHT, DARK], ids=["light", "dark"])
def test_hovered_buttons_and_outlines_have_enough_contrast(palette: Palette) -> None:
    qss = theme.build_stylesheet("Segoe UI", "Consolas", palette)
    for name, fg, bg in (
        ("WarningButton", palette.warning_fg, palette.warning_hover),
        ("DangerButton", palette.danger_fg, palette.danger_hover),
    ):
        rule = qss.split(f"QPushButton#{name}:hover {{", 1)[1].split("}", 1)[0]
        assert f"background-color: {bg}" in rule and f" color: {fg}" in rule
        assert contrast(fg, bg) >= 4.5, name
    for surface in (palette.window, palette.sidebar, palette.surface, palette.input):
        assert contrast(palette.border_strong, surface) >= 3, surface


@pytest.mark.parametrize("palette", [LIGHT, DARK], ids=["light", "dark"])
def test_arrow_images_exist(palette: Palette) -> None:
    qss = theme.build_stylesheet("Segoe UI", "Consolas", palette)
    images = {part.split('"', 1)[0] for part in qss.split('image: url("')[1:]}
    assert len(images) == 3  # Two arrows of the palette and the check mark
    assert all(Path(image).is_file() for image in images)
    assert sum(palette.name in Path(image).name for image in images) == 2


def test_empty_list_says_what_to_do(manager: DownloadManager, window: UniLoadV13Window) -> None:
    table = window.downloads_table
    window.show()
    assert table.lbl_empty.isVisible()
    assert table.lbl_empty.text() == i18n.tr("table.empty.all")
    manager.db.upsert_task(_task("a.zip", TaskStatus.COMPLETED))
    window.refresh_history()
    assert not table.lbl_empty.isVisible()
    assert table.accessibleDescription() == i18n.tr("table.description")
    table.set_filter(TreeFilterKey.ERRORS)
    assert table.lbl_empty.isVisible()
    assert table.lbl_empty.text() == i18n.tr("table.empty.filter")


def test_details_panel_never_mixes_two_downloads(window: UniLoadV13Window) -> None:
    panel = window.details_panel
    panel.show_task(
        _task("broken.exe", TaskStatus.FAILED, error_message="HTTP 404", total_bytes=9 * MB)
    )
    assert panel.val_url_or_error.text() == "HTTP 404"

    live = _task("live.iso", TaskStatus.DOWNLOADING, total_bytes=700 * MB)
    snapshot = ProgressSnapshot(
        task_id=live.task_id,
        status=TaskStatus.DOWNLOADING,
        message="live.iso",
        percent=42,
        downloaded_bytes=300 * MB,
        total_bytes=700 * MB,
    )
    panel.apply_live_snapshot(snapshot, live)  # The drawer is closed at this moment
    panel.set_expanded(True)
    assert "live.iso" in panel.val_url_or_error.text()
    assert "700" in panel.val_size_source.text()
    assert i18n.tr("status.downloading") in panel.val_engine.text()


# --- Large text -------------------------------------------------------------------------


@pytest.mark.parametrize("scale", [1.0, 1.5, 2.25])
def test_large_text_is_not_cut_off(
    qapp: QApplication,
    manager: DownloadManager,
    monkeypatch: pytest.MonkeyPatch,
    scale: float,
) -> None:
    monkeypatch.setattr(theme, "windows_text_scale", lambda: scale)
    apply_app_theme(qapp, THEME_LIGHT)
    metrics = qapp.fontMetrics()
    assert metrics.horizontalAdvance("Ш") > metrics.horizontalAdvance("і"), "No fonts found"
    main = UniLoadV13Window(manager, owns_manager=False)
    dialogs: list[QWidget] = [
        main,
        SettingsDialog(manager.settings, default_paths=manager.default_paths),
        ComponentsDialog(manager),
        AppUpdateDialog(manager._config),  # noqa: SLF001
        AboutDialog(),
        NewLinkDialog(_task("part.zip", TaskStatus.FAILED), 1),
    ]
    try:
        for dialog in dialogs:
            dialog.show()
            qapp.processEvents()
            screen = dialog.screen().availableGeometry()
            if dialog is not main:
                assert dialog.width() <= screen.width() and dialog.height() <= screen.height()
            for button in dialog.findChildren(QAbstractButton):
                if button.isVisible() and button.text():
                    assert button.width() >= button.minimumSizeHint().width(), button.text()
                    assert button.height() >= button.minimumSizeHint().height(), button.text()
        assert all(d.findChildren(QScrollArea) for d in dialogs[1:-1])
    finally:
        for dialog in dialogs:
            dialog.close()
        monkeypatch.setattr(theme, "windows_text_scale", lambda: 1.0)


# --- Menu bar and questions -----------------------------------------------------------------


def test_entry_commands_are_in_the_menu_bar(
    manager: DownloadManager, window: UniLoadV13Window, tmp_path: Path
) -> None:
    done = tmp_path / "done.zip"
    done.write_bytes(b"x")
    manager.db.upsert_task(_task("done.zip", TaskStatus.COMPLETED, target_path=done))
    commands = (window.action_open, window.action_retry, window.action_delete)
    window.refresh_history()
    window.downloads_table.setCurrentCell(-1, -1)
    window._sync_menu_actions()  # noqa: SLF001
    assert not any(action.isEnabled() for action in commands)

    window.downloads_table.selectRow(0)
    window._sync_menu_actions()  # noqa: SLF001
    assert all(action.isEnabled() for action in commands)

    # A second download cannot start while one is running, so the command says so
    window._active_worker = _FakeWorker()  # type: ignore[assignment]  # noqa: SLF001
    window._update_command_buttons()  # noqa: SLF001
    window._sync_menu_actions()  # noqa: SLF001
    assert window.downloads_table.busy
    assert not window.action_retry.isEnabled()
    assert window.action_delete.isEnabled()


def test_questions_use_verbs_and_a_safe_default(
    manager: DownloadManager, window: UniLoadV13Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager.db.upsert_task(_task("a.zip", TaskStatus.FAILED))
    window.refresh_history()
    task_id = manager.db.list_tasks()[0].task_id
    seen: list[tuple[str, list[str]]] = []

    def fake_exec(box: QMessageBox) -> int:
        default = box.defaultButton()
        assert default is not None
        seen.append((default.text(), [b.text() for b in box.buttons()]))
        return 0

    monkeypatch.setattr(QMessageBox, "exec", fake_exec)
    window.delete_task_by_id(task_id)
    window.clear_finished_history()
    assert [default for default, _ in seen] == [i18n.tr("settings.cancel")] * 2
    assert i18n.tr("table.menu.delete") in seen[0][1]
    assert i18n.tr("main.clear_title") in seen[1][1]
    assert manager.db.get_task(task_id) is not None  # Nothing was confirmed


def test_closing_while_downloading_keeps_the_downloaded_part(
    window: UniLoadV13Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    worker = _FakeWorker()
    window._active_worker = worker  # type: ignore[assignment]  # noqa: SLF001
    window.show()
    texts: list[str] = []
    answer = {"value": False}

    def fake_confirm(_parent: object, _title: str, text: str, **_kw: object) -> bool:
        texts.append(text)
        return answer["value"]

    monkeypatch.setattr(app_module.messages, "confirm_destructive", fake_confirm)
    assert window.close() is False
    assert worker.cancelled == [] and "7 дней" in texts[0]
    answer["value"] = True
    assert window.close() is True
    assert worker.cancelled == [False]  # wipe=False: the part stays on the disk


# --- Progress and cancelling of updates -------------------------------------------------------


def test_monitor_reports_whole_percents_and_cancels() -> None:
    percents: list[int] = []
    monitor = TransferMonitor(on_percent=percents.append)
    for done in (0, 1, 5 * MB, 5 * MB + 1, 10 * MB):
        monitor.report(done, 10 * MB)
    monitor.report(5, None)  # The server did not tell the size
    assert percents == [0, 50, 100]
    assert monitor.cancel() is True
    with pytest.raises(TransferCancelledError):
        monitor.report(1, 10 * MB)
    with pytest.raises(TransferCancelledError):
        monitor.finalize()


def test_monitor_cannot_cancel_while_files_are_replaced() -> None:
    monitor = TransferMonitor()
    monitor.finalize()
    assert monitor.cancel() is False
    monitor.check()


def test_cancelled_component_download_keeps_the_working_copy(
    manager: DownloadManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def fake_download(
        _session: object, url: str, dest: Path, *, monitor: TransferMonitor, **_kw: object
    ) -> int:
        calls.append(url)
        dest.write_bytes(b"part")
        monitor.cancel()
        monitor.report(1, 10 * MB)
        return 1

    monkeypatch.setattr(components_module, "_stream_download_verified", fake_download)
    bin_dir = manager.paths.bin_dir
    bin_dir.mkdir(parents=True, exist_ok=True)
    working = bin_dir / "deno"
    working.write_bytes(b"working copy")
    with pytest.raises(TransferCancelledError):
        manager.reinstall_deno(None, TransferMonitor())
    assert len(calls) == 1  # The spare source is not tried after Cancel
    assert working.read_bytes() == b"working copy"
    assert list(bin_dir.glob(".*.zip")) == []


def test_cancelled_program_update_leaves_no_installer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_download(
        _session: object, _url: str, dest: Path, *, monitor: TransferMonitor, **_kw: object
    ) -> int:
        dest.write_bytes(b"part")
        monitor.cancel()
        monitor.check()
        return 4

    monkeypatch.setattr(components_module, "_stream_download_verified", fake_download)
    updater = AppUpdater(
        site_base="https://x.example.com", data_dir=tmp_path, monitor=TransferMonitor()
    )
    offer = AppUpdateInfo(
        version="99.0.0",
        published="",
        notes={},
        installer_url="https://x.example.com/setup.exe",
        installer_sha256="0" * 64,
        installer_size=4,
    )
    with pytest.raises(TransferCancelledError):
        updater.download(offer)
    assert list((tmp_path / "updates").iterdir()) == []


def test_components_window_shows_progress_and_cancels(
    qapp: QApplication, manager: DownloadManager
) -> None:
    dialog = ComponentsDialog(manager)
    dialog.show()
    assert not dialog.progress_row.isVisible()
    finished: list[object] = []

    def action(progress: Callable[[str], None], monitor: TransferMonitor) -> object:
        progress("downloading")
        monitor.report(5 * MB, 10 * MB)
        while True:
            time.sleep(0.005)
            monitor.check()

    dialog._run(action, finished.append)  # noqa: SLF001
    worker = dialog._worker  # noqa: SLF001
    assert isinstance(worker, ComponentTaskWorker)
    for _ in range(100):  # Up to 2 s on a busy machine
        if dialog.progress_row.bar.value() == 50:
            break
        QTest.qWait(20)
    assert dialog.progress_row.isVisible() and dialog.progress_row.bar.value() == 50
    dialog.progress_row.btn_cancel.click()
    assert worker.wait(3000)
    qapp.processEvents()
    assert finished == []
    assert not dialog.progress_row.isVisible()
    assert dialog.lbl_progress.text() == i18n.tr("task.cancelled")
    dialog.close()


# --- Keyboard: drop-down lists ------------------------------------------------------------


@pytest.mark.parametrize("key", [Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space])
def test_enter_opens_the_quality_list_and_does_not_start_the_download(
    qapp: QApplication, manager: DownloadManager, inspections: list[str], key: Qt.Key
) -> None:
    del inspections
    dialog = add_dialog.AddDownloadDialog(manager, initial_url=VIDEO_URL, auto_inspect=False)
    try:
        dialog.show()
        dialog._inspected_url = VIDEO_URL  # noqa: SLF001
        dialog._on_probe_ready(dialog._inspect_seq, _probe())  # noqa: SLF001
        combo = dialog.combo_format
        QTest.keyClick(combo, key)
        qapp.processEvents()
        assert combo.view().isVisible() and dialog.isVisible()
        # Choosing in the open list closes only the list
        QTest.keyClick(combo.view(), Qt.Key.Key_Down)
        QTest.keyClick(combo.view(), Qt.Key.Key_Return)
        qapp.processEvents()
        assert combo.currentData() == "313"
        assert not combo.view().isVisible()
        assert dialog.isVisible() and dialog.download_request is None
    finally:
        dialog.close()


def test_enter_on_lists_in_settings_keeps_the_window_open(
    qapp: QApplication, manager: DownloadManager
) -> None:
    dialog = SettingsDialog(manager.settings, default_paths=manager.default_paths)
    try:
        dialog.show()
        for combo in (dialog.combo_language, dialog.combo_theme):
            QTest.keyClick(combo, Qt.Key.Key_Return)
            qapp.processEvents()
            assert dialog.isVisible() and dialog.result_settings is None
            combo.hidePopup()
    finally:
        dialog.close()


# --- Program updates ----------------------------------------------------------------------


def _offer(version: str = "99.0.0") -> AppUpdateInfo:
    return AppUpdateInfo(
        version=version,
        published="",
        notes={"ru": "Новое"},
        installer_url="https://x.example.com/setup.exe",
        installer_sha256="0" * 64,
        installer_size=5 * MB,
    )


def _wait(condition: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        QTest.qWait(10)
    assert condition()


@pytest.mark.parametrize("offer", [None, _offer()], ids=["latest", "newer"])
def test_update_answer_reaches_the_screen_reader(
    qapp: QApplication,
    manager: DownloadManager,
    monkeypatch: pytest.MonkeyPatch,
    offer: AppUpdateInfo | None,
) -> None:
    del qapp
    monkeypatch.setattr(AppUpdater, "check", lambda _self: offer)
    dialog = AppUpdateDialog(manager.config, check_now=True)
    try:
        dialog.show()
        _wait(lambda: dialog.checked)
        label = QAccessible.queryAccessibleInterface(dialog.lbl_status)
        answer = dialog.lbl_status.text()
        # The reader used to say the fixed name "Progress" instead of the answer
        assert label.text(QAccessible.Text.Name) == answer
        assert (offer.version if offer else app_module.APP_FULL_VERSION) in answer
        button = dialog.btn_install if offer else dialog.btn_close
        assert button.accessibleDescription() == answer
        assert dialog.focusWidget() is button
        assert dialog.found_version == (offer.version if offer else None)
    finally:
        dialog.close()


def test_new_version_is_reported_at_start_without_taking_focus(
    qapp: QApplication,
    manager: DownloadManager,
    window: UniLoadV13Window,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[int] = []
    spoken: list[str] = []

    def check(_self: AppUpdater) -> AppUpdateInfo:
        calls.append(1)
        return _offer()

    monkeypatch.setattr(AppUpdater, "check", check)
    monkeypatch.setattr(app_module, "announce", lambda _widget, text: spoken.append(text))
    window.show()
    qapp.processEvents()
    focus = window.focusWidget()
    assert not window.update_bar.isVisible()
    window.check_updates_at_start()
    _wait(window.update_bar.isVisible)
    assert "99.0.0" in window.lbl_update.text() and spoken == [window.lbl_update.text()]
    assert window.focusWidget() is focus

    window.btn_update_later.click()
    assert not window.update_bar.isVisible()
    # The next start reports the known version at once, without asking the site again
    window.check_updates_at_start()
    assert window.update_bar.isVisible() and len(calls) == 1
    assert manager.db.get_setting("update_known_version") == "99.0.0"


def test_start_check_can_be_switched_off_and_is_silent_without_network(
    qapp: QApplication,
    manager: DownloadManager,
    window: UniLoadV13Window,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    del qapp
    calls: list[int] = []

    def fail(_self: AppUpdater) -> None:
        calls.append(1)
        raise RuntimeError("no network")

    monkeypatch.setattr(AppUpdater, "check", fail)
    manager.apply_settings(dataclasses.replace(manager.settings, check_updates=False))
    window.check_updates_at_start()
    assert calls == []
    manager.apply_settings(dataclasses.replace(manager.settings, check_updates=True))
    window.check_updates_at_start()
    _wait(lambda: not workers._RUNNING)  # noqa: SLF001
    assert calls == [1] and window.update_bar.isHidden()
    assert manager.db.get_setting("update_last_check") is None  # Tried again at the next start


# --- Background threads -------------------------------------------------------------------


def test_worker_dropped_by_its_window_lives_until_its_thread_ends(qapp: QApplication) -> None:
    """Dropping the last reference in the result handler used to abort the program."""
    del qapp
    done: list[int] = []
    holder: dict[str, ComponentTaskWorker] = {}
    # An event loop of its own: the pauses of _wait would take longer than the 150 threads
    loop = QEventLoop()
    limit = QTimer(loop)
    limit.setSingleShot(True)
    limit.timeout.connect(loop.quit)

    def finished(_result: object) -> None:
        holder.clear()
        done.append(1)
        if len(done) < 150:
            begin()
        else:
            loop.quit()

    def begin() -> None:
        worker = ComponentTaskWorker(lambda _progress, _monitor: 1)
        worker.finished_ok.connect(finished)
        holder["worker"] = worker
        worker.start()
        del worker

    begin()
    assert workers._RUNNING  # noqa: SLF001
    limit.start(20_000)
    loop.exec()
    assert len(done) == 150
    _wait(lambda: not workers._RUNNING)  # noqa: SLF001


def test_component_cancel_does_not_wait_for_a_silent_server(qapp: QApplication) -> None:
    del qapp
    release = threading.Event()
    installed: list[int] = []
    left: list[int] = []

    def action(_progress: Callable[[str], None], monitor: TransferMonitor) -> object:
        release.wait(20)
        try:
            monitor.finalize()
            installed.append(1)
        finally:
            left.append(1)
        return None

    worker = ComponentTaskWorker(action)
    cancelled: list[int] = []
    worker.cancelled.connect(lambda: cancelled.append(1))
    worker.start()
    started = time.monotonic()
    assert worker.cancel()
    _wait(lambda: bool(cancelled))
    assert time.monotonic() - started < 4
    release.set()
    _wait(lambda: bool(left))
    assert installed == []  # The action left behind may not install anything

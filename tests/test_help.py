"""14.4: the user guide in three languages and F1 in every window."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QWidget

from uniload_core import i18n
from uniload_core.config import MAX_THREADS, THREADS_WARNING_THRESHOLD
from uniload_core.manager import DownloadManager
from uniload_core.models import DownloadTask
from uniload_ui import help_window
from uniload_ui.help_window import (
    HELP_DIR,
    SETTINGS_TOPICS,
    TOPIC_ABOUT,
    TOPIC_ADD,
    TOPIC_BROWSER,
    TOPIC_COMPONENTS,
    TOPIC_RESUME,
    TOPIC_START,
    HelpError,
    HelpWindow,
    load_guide,
    parse_guide,
)

LANGUAGES = ("ru", "kk", "en")
PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def qapp() -> QApplication:
    app = QApplication.instance()
    return app if isinstance(app, QApplication) else QApplication([])


@pytest.fixture(autouse=True)
def _russian() -> None:
    i18n.set_language("ru")


def _ids(language: str) -> list[str]:
    return [topic.topic_id for topic in load_guide(language)]


@pytest.mark.parametrize("language", LANGUAGES)
def test_guide_exists_and_parses(language: str) -> None:
    topics = load_guide(language)
    assert len(topics) >= 12
    assert len({t.topic_id for t in topics}) == len(topics), "duplicate topic ids"
    for topic in topics:
        assert topic.title and len(topic.body) > 100, topic.topic_id


@pytest.mark.parametrize("language", ("kk", "en"))
def test_every_language_has_the_same_topics_in_order(language: str) -> None:
    assert _ids(language) == _ids("ru")


def test_windows_open_existing_topics() -> None:
    ids = set(_ids("ru"))
    windows = (TOPIC_START, TOPIC_ADD, TOPIC_RESUME, TOPIC_COMPONENTS, TOPIC_ABOUT, TOPIC_BROWSER)
    for topic in (*windows, *SETTINGS_TOPICS):
        assert topic in ids


@pytest.mark.parametrize("language", LANGUAGES)
def test_links_lead_to_existing_topics(language: str) -> None:
    ids = set(_ids(language))
    for topic in load_guide(language):
        for target in re.findall(r"\]\(#([a-z0-9-]+)\)", topic.body):
            assert target in ids, (topic.topic_id, target)


@pytest.mark.parametrize("language", LANGUAGES)
def test_guide_numbers_match_the_program(language: str) -> None:
    text = (HELP_DIR / f"{language}.md").read_text(encoding="utf-8")
    assert str(MAX_THREADS) in text
    assert str(THREADS_WARNING_THRESHOLD) in text
    for key in ("F1", "Ctrl+L", "Ctrl+N", "Ctrl+O", "Ctrl+I", "Ctrl+Shift+O", "F5"):
        assert key in text, key


@pytest.mark.parametrize("language", ("ru", "kk"))
def test_settings_topic_titles_name_the_real_pages(language: str) -> None:
    i18n.set_language(language)
    topics = {t.topic_id: t.title for t in load_guide(language)}
    for topic_id, page in zip(
        SETTINGS_TOPICS,
        ("language", "appearance", "downloads", "folders", "browser", "updates"),
        strict=True,
    ):
        assert i18n.tr(f"settings.section.{page}").lower() in topics[topic_id].lower()


def test_parse_rejects_topic_without_id() -> None:
    with pytest.raises(HelpError):
        parse_guide("# Help\n\n## Topic\n\nNo id here.\n")
    with pytest.raises(HelpError):
        parse_guide("No topics at all")


def test_build_bundles_the_guide() -> None:
    build = (PROJECT_ROOT / "scripts" / "build_exe.py").read_text(encoding="utf-8")
    assert "'uniload_ui' / 'help'" in build
    assert "uniload_ui/help" in build


def test_help_window_shows_topic_and_searches(qapp: QApplication) -> None:
    del qapp
    window = HelpWindow(load_guide("ru"))
    try:
        window.show_topic("components")
        assert window.current_topic_id == "components"
        assert "yt-dlp" in window.content.toPlainText()

        window.search.setText("плейлист")
        shown = [window.topic_list.item(i).text() for i in range(window.topic_list.count())]
        assert shown and len(shown) < len(load_guide("ru"))
        assert window.content.textCursor().selectedText().casefold() == "плейлист"

        window.search.setText("zzzz-nothing")
        assert window.topic_list.count() == 0
        assert not window.lbl_no_results.isHidden()

        window.show_topic("keys")  # Clears the search that hid it
        assert window.search.text() == ""
        assert window.current_topic_id == "keys"

        window._on_link(QUrl("#settings-folders"))
        assert window.current_topic_id == "settings-folders"
    finally:
        window.close()


def test_unknown_topic_falls_back_to_first(qapp: QApplication) -> None:
    del qapp
    window = HelpWindow(load_guide("en"))
    try:
        window.show_topic("no-such-topic")
        assert window.current_topic_id == TOPIC_START
    finally:
        window.close()


def _f1_shortcuts(widget: QWidget) -> list[QShortcut]:
    f1 = QKeySequence(QKeySequence.StandardKey.HelpContents)
    direct = widget.findChildren(QShortcut, options=Qt.FindChildOption.FindDirectChildrenOnly)
    return [sc for sc in direct if sc.key() == f1]


def test_f1_in_every_window(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del qapp
    from uniload_ui.about_dialog import AboutDialog  # noqa: PLC0415
    from uniload_ui.add_dialog import AddDownloadDialog  # noqa: PLC0415
    from uniload_ui.components_dialog import ComponentsDialog  # noqa: PLC0415
    from uniload_ui.new_link_dialog import NewLinkDialog  # noqa: PLC0415
    from uniload_ui.settings_dialog import SettingsDialog  # noqa: PLC0415
    from uniload_ui.v13_app import UniLoadV13Window  # noqa: PLC0415

    opened: list[tuple[str, str]] = []

    def record(parent: QWidget, topic_id: str = TOPIC_START) -> None:
        opened.append((type(parent).__name__, topic_id))

    # The windows import open_help by name, so patch it where each module looks it up
    monkeypatch.setattr(help_window, "open_help", record)
    import uniload_ui.v13_app as app_module  # noqa: PLC0415

    monkeypatch.setattr(app_module, "open_help", record)

    with DownloadManager(base_data_dir=tmp_path / "appdata") as manager:
        window = UniLoadV13Window(manager, owns_manager=False)
        settings = SettingsDialog(manager.settings, default_paths=manager.default_paths)
        dialogs: list[QWidget] = [
            settings,
            AddDownloadDialog(manager, parent=window),
            NewLinkDialog(DownloadTask(url="https://example.com/a.zip"), 1024),
            ComponentsDialog(manager),
            AboutDialog(),
        ]
        try:
            for widget in (window, *dialogs):
                shortcuts = _f1_shortcuts(widget)
                assert len(shortcuts) == 1, type(widget).__name__
                shortcuts[0].activated.emit()
            settings.section_list.setCurrentRow(3)
            _f1_shortcuts(settings)[0].activated.emit()
        finally:
            for widget in (*dialogs, window):
                widget.close()

    assert opened == [
        ("UniLoadV13Window", TOPIC_START),
        ("SettingsDialog", "settings-language"),
        ("AddDownloadDialog", TOPIC_ADD),
        ("NewLinkDialog", TOPIC_RESUME),
        ("ComponentsDialog", TOPIC_COMPONENTS),
        ("AboutDialog", TOPIC_ABOUT),
        ("SettingsDialog", "settings-folders"),
    ]
    assert window.action_help is not None


def test_menu_mnemonics_are_unique() -> None:
    for language in LANGUAGES:
        catalog = i18n.catalog(language)
        letters = [
            re.search(r"&(\w)", catalog[key]).group(1).casefold()  # type: ignore[union-attr]
            for key in ("menu.file", "menu.download", "menu.view", "menu.tools", "menu.help")
        ]
        assert len(set(letters)) == 5, (language, letters)

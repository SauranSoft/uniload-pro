"""Help window: the user guide in the interface language, with a topic list and search.

The guide lives in uniload_ui/help/{ru,kk,en}.md (bundled next to this module). Each topic is a
"## Title" heading followed by a "<!-- id: topic-id -->" line; ids are the same in every
language, so F1 in any window can open the topic about that window.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Final

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import (
    QDesktopServices,
    QGuiApplication,
    QKeySequence,
    QShortcut,
    QTextBlockFormat,
    QTextCursor,
    QTextDocument,
    QTextTable,
)
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from uniload_core.i18n import FALLBACK_LANGUAGE, active_language, tr
from uniload_ui import messages
from uniload_ui.theme import apply_windows_frame, scaled

logger = logging.getLogger(__name__)

HELP_DIR: Final[Path] = Path(__file__).resolve().parent / "help"

# Topics the program's windows open with F1
TOPIC_START: Final[str] = "start"
TOPIC_ADD: Final[str] = "add"
TOPIC_RESUME: Final[str] = "resume"
TOPIC_COMPONENTS: Final[str] = "components"
TOPIC_ABOUT: Final[str] = "about"
TOPIC_BROWSER: Final[str] = "browser"
TOPIC_BROWSER_SETTINGS: Final[str] = "settings-browser"
SETTINGS_TOPICS: Final[tuple[str, ...]] = (
    "settings-language",
    "settings-appearance",
    "settings-downloads",
    "settings-folders",
    TOPIC_BROWSER_SETTINGS,
    "settings-updates",
)

_LINE_HEIGHT_PERCENT: Final[float] = 125.0
_HEADING_RE: Final[re.Pattern[str]] = re.compile(r"^## (.+)$", re.MULTILINE)
_ID_RE: Final[re.Pattern[str]] = re.compile(r"^<!-- id: ([a-z0-9-]+) -->$")


@dataclass(frozen=True, slots=True)
class HelpTopic:
    """One topic of the guide."""

    topic_id: str
    title: str
    body: str  # Markdown without the heading

    def matches(self, query: str) -> bool:
        needle = query.casefold()
        return needle in self.title.casefold() or needle in self.body.casefold()


class HelpError(ValueError):
    """The guide file is missing or malformed."""


def parse_guide(text: str) -> list[HelpTopic]:
    """Split a guide into topics; raise HelpError if a topic has no valid id."""
    topics: list[HelpTopic] = []
    headings = list(_HEADING_RE.finditer(text))
    for index, match in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        lines = text[match.end() : end].strip().splitlines()
        id_match = _ID_RE.match(lines[0].strip()) if lines else None
        if id_match is None:
            raise HelpError(f"Help topic without id: {match.group(1)!r}")
        topics.append(
            HelpTopic(
                topic_id=id_match.group(1),
                title=match.group(1).strip(),
                body="\n".join(lines[1:]).strip(),
            )
        )
    if not topics:
        raise HelpError("Help file has no topics.")
    return topics


@cache
def load_guide(language: str) -> tuple[HelpTopic, ...]:
    """Return the guide for a language, falling back to English if its file is missing."""
    for code in (language, FALLBACK_LANGUAGE):
        path = HELP_DIR / f"{code}.md"
        try:
            return tuple(parse_guide(path.read_text(encoding="utf-8")))
        except OSError as exc:
            logger.error("Help file %s cannot be read: %s", path, exc)
    raise HelpError(tr("help.missing"))


def _polish_document(document: QTextDocument) -> None:
    """Give the rendered Markdown room to breathe: paragraph gaps, line height, cell padding.

    Qt's Markdown import puts no space between paragraphs, which makes long topics hard to
    read. Spacing is set per block after import, so the Markdown files stay plain.
    """
    cursor = QTextCursor(document)
    cursor.beginEditBlock()
    block = document.begin()
    while block.isValid():
        fmt = block.blockFormat()
        in_table = QTextCursor(block).currentTable() is not None
        if not in_table:
            fmt.setLineHeight(
                _LINE_HEIGHT_PERCENT, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value
            )
            if fmt.headingLevel() > 0:
                fmt.setBottomMargin(10)
            elif block.textList() is not None:
                last_item = block.next().textList() is not block.textList()
                fmt.setBottomMargin(10 if last_item else 3)
            else:
                fmt.setBottomMargin(10)
            QTextCursor(block).setBlockFormat(fmt)
        block = block.next()
    for frame in document.rootFrame().childFrames():
        if isinstance(frame, QTextTable):
            table_format = frame.format()
            table_format.setCellPadding(6)
            table_format.setBottomMargin(12)
            frame.setFormat(table_format)
    cursor.endEditBlock()


class HelpWindow(QDialog):
    """Topic list and search on the left, the selected topic on the right."""

    def __init__(self, topics: tuple[HelpTopic, ...], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._topics = topics
        self._by_id = {topic.topic_id: topic for topic in topics}
        self.setWindowTitle(tr("help.title"))
        self.setMinimumSize(640, 440)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self._build_ui()
        self._fill_list("")
        self._fit_to_screen()
        apply_windows_frame(self)

    def _fit_to_screen(self) -> None:
        """Take a comfortable size, but stay inside the screen the program is on."""
        owner = self.parentWidget()
        screen = owner.screen() if owner is not None else QGuiApplication.primaryScreen()
        if screen is None:
            self.resize(980, 680)
            return
        area = screen.availableGeometry()
        width = min(980, int(area.width() * 0.9))
        height = min(680, int(area.height() * 0.88))
        self.resize(max(width, self.minimumWidth()), max(height, self.minimumHeight()))
        frame = self.frameGeometry()
        frame.moveCenter(area.center())
        self.move(frame.topLeft())

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        body = QHBoxLayout()
        body.setSpacing(14)

        side = QVBoxLayout()
        side.setSpacing(8)
        search_label = QLabel(tr("help.search.label"))
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("help.search.placeholder"))
        self.search.setAccessibleName(tr("help.search.accessible"))
        self.search.setClearButtonEnabled(True)
        search_label.setBuddy(self.search)
        self.search.textChanged.connect(self._fill_list)
        self.search.returnPressed.connect(self._focus_content)
        side.addWidget(search_label)
        side.addWidget(self.search)

        self.topic_list = QListWidget()
        self.topic_list.setObjectName("SettingsSections")
        self.topic_list.setAccessibleName(tr("help.topics.accessible"))
        self.topic_list.setFixedWidth(scaled(250))
        self.topic_list.setWordWrap(True)
        self.topic_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.topic_list.currentItemChanged.connect(self._on_topic_changed)
        self.topic_list.itemActivated.connect(lambda _item: self._focus_content())
        side.addWidget(self.topic_list, 1)

        self.lbl_no_results = QLabel(tr("help.no_results"))
        self.lbl_no_results.setObjectName("MutedText")
        self.lbl_no_results.setWordWrap(True)
        self.lbl_no_results.setVisible(False)
        side.addWidget(self.lbl_no_results)
        body.addLayout(side)

        self.content = QTextBrowser()
        self.content.setAccessibleName(tr("help.content.accessible"))
        self.content.setOpenLinks(False)
        self.content.anchorClicked.connect(self._on_link)
        self.content.document().setDocumentMargin(14)
        body.addWidget(self.content, 1)
        root.addLayout(body, 1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        self.btn_close = QPushButton(tr("about.close"))
        self.btn_close.clicked.connect(self.close)
        footer.addWidget(self.btn_close)
        root.addLayout(footer)

        # Ctrl+F jumps to the search field, as in browsers and Windows apps
        find = QShortcut(QKeySequence(QKeySequence.StandardKey.Find), self)
        find.activated.connect(self._focus_search)

        self.setTabOrder(self.search, self.topic_list)
        self.setTabOrder(self.topic_list, self.content)
        self.setTabOrder(self.content, self.btn_close)

    # --- Topics ---------------------------------------------------------------------------

    def _fill_list(self, query: str) -> None:
        query = query.strip()
        selected = self.current_topic_id
        self.topic_list.blockSignals(True)
        self.topic_list.clear()
        for topic in self._topics:
            if query and not topic.matches(query):
                continue
            item = QListWidgetItem(topic.title)
            item.setData(Qt.ItemDataRole.UserRole, topic.topic_id)
            self.topic_list.addItem(item)
        self.topic_list.blockSignals(False)
        found = self.topic_list.count() > 0
        self.lbl_no_results.setVisible(not found)
        if not found:
            self.content.clear()
            return
        ids = [self._item_id(self.topic_list.item(i)) for i in range(self.topic_list.count())]
        self.topic_list.setCurrentRow(ids.index(selected) if selected in ids else 0)

    @staticmethod
    def _item_id(item: QListWidgetItem | None) -> str | None:
        if item is None:
            return None
        value = item.data(Qt.ItemDataRole.UserRole)
        return value if isinstance(value, str) else None

    @property
    def current_topic_id(self) -> str | None:
        return self._item_id(self.topic_list.currentItem())

    def _on_topic_changed(self, current: QListWidgetItem | None, _prev: object) -> None:
        topic_id = self._item_id(current)
        if topic_id is not None:
            self._render(self._by_id[topic_id])

    def _render(self, topic: HelpTopic) -> None:
        self.content.setMarkdown(f"# {topic.title}\n\n{topic.body}\n")
        _polish_document(self.content.document())
        self.content.verticalScrollBar().setValue(0)
        query = self.search.text().strip()
        if query:
            # Select the first match so it is visible and read out by screen readers
            self.content.find(query, QTextDocument.FindFlag(0))

    def show_topic(self, topic_id: str) -> None:
        """Select a topic, clearing a search that hides it."""
        if topic_id not in self._by_id:
            topic_id = self._topics[0].topic_id
        if self.search.text():
            self.search.clear()
        for row in range(self.topic_list.count()):
            if self._item_id(self.topic_list.item(row)) == topic_id:
                self.topic_list.setCurrentRow(row)
                break

    def _on_link(self, url: QUrl) -> None:
        if url.scheme() == "" and url.fragment():
            self.show_topic(url.fragment())
            self.content.setFocus()
        elif url.scheme() == "https":
            QDesktopServices.openUrl(url)

    def _focus_content(self) -> None:
        self.content.setFocus()

    def _focus_search(self) -> None:
        self.search.setFocus()
        self.search.selectAll()


_window: HelpWindow | None = None


def open_help(parent: QWidget, topic_id: str = TOPIC_START) -> None:
    """Show the guide at a topic.

    From a modal dialog the guide opens as its own modal window (other windows are blocked
    while a modal dialog is open). From the main window one shared window is reused.
    """
    global _window
    try:
        topics = load_guide(active_language())
    except HelpError as exc:
        messages.warning(parent, tr("help.title"), str(exc))
        return
    if isinstance(parent, QDialog) and parent.isModal():
        dialog = HelpWindow(topics, parent)
        dialog.show_topic(topic_id)
        dialog.content.setFocus()
        messages.run_dialog(dialog)
        return
    if _window is None or not isValid(_window) or _window.parent() is not parent:
        _window = HelpWindow(topics, parent)
    _window.show_topic(topic_id)
    _window.show()
    _window.raise_()
    _window.activateWindow()
    _window.content.setFocus()


def install_help_key(widget: QWidget, topic: str | object) -> QShortcut:
    """Bind F1 in a window to a help topic (a fixed id, or a callable returning one)."""
    shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.HelpContents), widget)
    shortcut.setContext(Qt.ShortcutContext.WindowShortcut)

    def _open() -> None:
        topic_id = topic() if callable(topic) else topic
        open_help(widget, str(topic_id))

    shortcut.activated.connect(_open)
    return shortcut

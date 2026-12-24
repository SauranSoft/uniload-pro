"""Shared widgets: wrapping rows, elided labels, scrollable dialog pages, spoken status."""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import (
    QAccessible,
    QAccessibleAnnouncementEvent,
    QGuiApplication,
    QIcon,
    QKeyEvent,
    QPainter,
    QPaintEvent,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLayoutItem,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QStyle,
    QStyleOptionFrame,
    QWidget,
)

from uniload_core.i18n import tr
from uniload_ui.theme import scaled

# Share of the screen a dialog may take before its content starts to scroll
_MAX_SCREEN_SHARE: Final[float] = 0.9


def announce(widget: QWidget, text: str) -> None:
    """Have a running screen reader speak a status that appears without moving focus.

    WCAG 2.2, 4.1.3 Status messages. Does nothing when no screen reader is running.
    """
    if text and QAccessible.isActive():
        QAccessible.updateAccessibility(QAccessibleAnnouncementEvent(widget, text))


def describe_button(button: QAbstractButton, description: str) -> None:
    """Explain a button to screen readers and keep its visible text as its name.

    A name that differs from the visible text breaks voice control: people say what they
    see (WCAG 2.2, 2.5.3 Label in Name).
    """
    button.setAccessibleName("")
    button.setAccessibleDescription(description)


class IconLineEdit(QLineEdit):
    """Input field with a decorative icon before the text.

    QLineEdit.addAction() would make the icon a button: a screen reader finds one without a
    name, and it does nothing. A painted icon is only seen.
    """

    _GAP: Final[int] = 8

    def __init__(self, image: QIcon, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._image = image
        self._side = scaled(16)
        self.setTextMargins(self._side + self._GAP, 0, 0, 0)

    def set_icon(self, image: QIcon) -> None:
        self._image = image
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        super().paintEvent(event)
        option = QStyleOptionFrame()
        self.initStyleOption(option)
        area = self.style().subElementRect(QStyle.SubElement.SE_LineEditContents, option, self)
        top = area.center().y() - self._side // 2
        painter = QPainter(self)
        self._image.paint(painter, QRect(area.left(), top, self._side, self._side))
        painter.end()


def fit_dialog(dialog: QDialog, width: int, height: int) -> None:
    """Size a dialog for the Windows text size, but keep it inside the screen."""
    owner = dialog.parentWidget()
    screen = owner.screen() if owner is not None else QGuiApplication.primaryScreen()
    want = QSize(scaled(width), scaled(height))
    if screen is not None:
        area = screen.availableGeometry().size() * _MAX_SCREEN_SHARE
        want = want.boundedTo(area)
    dialog.setMinimumSize(want.boundedTo(QSize(width, height)))
    dialog.resize(want)


def scroll_page(page: QWidget) -> QScrollArea:
    """Wrap a dialog page: large text scrolls instead of being squeezed and cut off."""
    area = QScrollArea()
    area.setObjectName("PageScroll")
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    # The controls inside take focus and scroll into view; the area is not a stop itself
    area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    area.setWidget(page)
    return area


class LinkEdit(QLineEdit):
    """Link field whose Enter key acts on the link only.

    QLineEdit passes Enter on to the dialog, which presses the default button: in the "New
    download" window that started the download before the quality could be chosen.
    """

    def keyPressEvent(self, event: QKeyEvent) -> None:
        super().keyPressEvent(event)
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept()


class ChoiceBox(QComboBox):
    """Drop-down list that Enter opens.

    QComboBox passes Enter on to the dialog, which presses its default button: choosing a
    quality with the keyboard started the download. Space, F4 and Alt+Down also open it.
    """

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.showPopup()
            event.accept()
            return
        super().keyPressEvent(event)


class ElidedLabel(QLabel):
    """One-line label that shortens long text with "…" instead of pushing its neighbours."""

    def setText(self, text: str) -> None:
        super().setText(text)
        self.setToolTip(text)

    def minimumSizeHint(self) -> QSize:
        return QSize(scaled(60), super().minimumSizeHint().height())

    def paintEvent(self, event: QPaintEvent) -> None:
        del event
        painter = QPainter(self)
        rect = self.contentsRect()
        text = self.fontMetrics().elidedText(
            self.text().replace("\n", " "), Qt.TextElideMode.ElideRight, rect.width()
        )
        self.style().drawItemText(
            painter,
            rect,
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
            self.palette(),
            self.isEnabled(),
            text,
            self.foregroundRole(),
        )


class FlowLayout(QLayout):
    """A row of widgets that wraps to more lines when the text is large.

    While everything fits on one line, widgets from index trailing_from on stay at the
    right edge.
    """

    def __init__(self, *, spacing: int = 10, trailing_from: int | None = None) -> None:
        super().__init__()
        self._items: list[QLayoutItem] = []
        self._trailing_from = trailing_from
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(spacing)

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem | None:
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._arrange(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._arrange(rect, apply=True)

    def sizeHint(self) -> QSize:
        hints = [item.sizeHint() for item in self._items if not item.isEmpty()]
        width = sum(h.width() for h in hints) + self.spacing() * max(0, len(hints) - 1)
        return QSize(width, max((h.height() for h in hints), default=0))

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        return size

    def _arrange(self, rect: QRect, *, apply: bool) -> int:
        """Place the widgets line by line, centred vertically; return the height used."""
        gap = self.spacing()
        spare = rect.width() - self.sizeHint().width()
        lines: list[list[tuple[int, QLayoutItem, QSize]]] = [[]]
        x = 0
        for index, item in enumerate(self._items):
            hint = item.sizeHint()
            if spare >= 0 and index == self._trailing_from:
                x += spare
            if item.isEmpty():
                continue  # A hidden widget takes no room
            if lines[-1] and x + hint.width() > rect.width():
                lines.append([])
                x = 0
            size = QSize(min(hint.width(), rect.width()), hint.height())
            lines[-1].append((x, item, size))
            x += hint.width() + gap
        y = 0
        for number, line in enumerate(lines):
            y += gap if number else 0
            height = max((size.height() for _, _, size in line), default=0)
            if apply:
                for left, item, size in line:
                    top = y + (height - size.height()) // 2
                    item.setGeometry(QRect(rect.topLeft() + QPoint(left, top), size))
            y += height
        return y


class TaskProgressRow(QWidget):
    """Progress bar with a Cancel button for installs and updates; hidden while idle."""

    cancel_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        self.bar = QProgressBar()
        self.bar.setAccessibleName(tr("components.progress_accessible"))
        row.addWidget(self.bar, 1)
        self.btn_cancel = QPushButton(tr("settings.cancel"))
        self.btn_cancel.setAutoDefault(False)
        self.btn_cancel.clicked.connect(self._on_cancel)
        row.addWidget(self.btn_cancel)
        self.set_active(False)

    def set_active(self, active: bool) -> None:
        """Show the row for a new task, or hide it when the task is over."""
        self.bar.setRange(0, 0)  # No size is known yet: an endless bar
        self.btn_cancel.setEnabled(active)
        self.setVisible(active)
        if active:
            self.btn_cancel.setFocus()

    def set_percent(self, percent: int) -> None:
        self.bar.setRange(0, 100)
        self.bar.setValue(percent)

    def lock_cancel(self) -> None:
        """Files are being put in place: stopping now would break them."""
        self.bar.setRange(0, 0)
        self.btn_cancel.setEnabled(False)

    def _on_cancel(self) -> None:
        self.btn_cancel.setEnabled(False)
        self.cancel_requested.emit()


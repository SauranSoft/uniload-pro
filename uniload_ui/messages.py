"""Plain-text message boxes and label hardening for text that may come from the network."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QMessageBox, QWidget

StandardButton = QMessageBox.StandardButton
Icon = QMessageBox.Icon


def show_message(
    parent: QWidget | None,
    icon: QMessageBox.Icon,
    title: str,
    text: str,
    buttons: StandardButton = StandardButton.Ok,
    default: StandardButton = StandardButton.NoButton,
) -> StandardButton:
    """Show a modal message box that never interprets text as HTML.

    QMessageBox's static helpers auto-detect rich text, so a file name, page title or
    server error containing markup would be rendered. This helper forces PlainText.
    """
    box = QMessageBox(parent)
    box.setIcon(icon)
    box.setWindowTitle(title)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(text)
    box.setStandardButtons(buttons)
    if default != StandardButton.NoButton:
        box.setDefaultButton(default)
    result = box.exec()
    return StandardButton(result)


def info(parent: QWidget | None, title: str, text: str) -> None:
    """Show a plain-text information box."""
    show_message(parent, QMessageBox.Icon.Information, title, text)


def warning(parent: QWidget | None, title: str, text: str) -> None:
    """Show a plain-text warning box."""
    show_message(parent, QMessageBox.Icon.Warning, title, text)


def critical(parent: QWidget | None, title: str, text: str) -> None:
    """Show a plain-text error box."""
    show_message(parent, QMessageBox.Icon.Critical, title, text)


def ask_yes_no(
    parent: QWidget | None,
    title: str,
    text: str,
    *,
    icon: QMessageBox.Icon = QMessageBox.Icon.Question,
    default_yes: bool = False,
) -> bool:
    """Ask a plain-text Yes/No question and return True for Yes."""
    answer = show_message(
        parent,
        icon,
        title,
        text,
        StandardButton.Yes | StandardButton.No,
        StandardButton.Yes if default_yes else StandardButton.No,
    )
    return answer == StandardButton.Yes


def force_plain_text_labels(root: QWidget) -> None:
    """Make every QLabel under root render its text literally (no auto rich text)."""
    for label in root.findChildren(QLabel):
        label.setTextFormat(Qt.TextFormat.PlainText)

"""Plain-text message boxes and label hardening for text that may come from the network."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLabel, QMessageBox, QWidget

StandardButton = QMessageBox.StandardButton
Icon = QMessageBox.Icon


def run_dialog(dialog: QDialog) -> int:
    """Show a modal window and free its memory after it is closed.

    A window with a parent would otherwise stay in memory until the program ends. Qt deletes
    it when the caller returns to the event loop, so its result can still be read.
    """
    try:
        return dialog.exec()
    finally:
        dialog.deleteLater()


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
    result = run_dialog(box)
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


def confirm_destructive(
    parent: QWidget | None,
    title: str,
    text: str,
    *,
    confirm_label: str,
    keep_label: str,
    icon: QMessageBox.Icon = QMessageBox.Icon.Warning,
) -> bool:
    """Ask before an action that deletes data; return True only if the user confirms.

    The buttons say what happens (Apple HIG, alerts.md: verbs, not Yes/No). The safe
    button is the default and also answers Esc, so Enter or Esc never deletes anything.
    """
    box = QMessageBox(parent)
    box.setIcon(icon)
    box.setWindowTitle(title)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(text)
    confirm = box.addButton(confirm_label, QMessageBox.ButtonRole.DestructiveRole)
    keep = box.addButton(keep_label, QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(keep)
    box.setEscapeButton(keep)
    run_dialog(box)
    return box.clickedButton() is confirm


def force_plain_text_labels(root: QWidget) -> None:
    """Make every QLabel under root render its text literally (no auto rich text)."""
    for label in root.findChildren(QLabel):
        label.setTextFormat(Qt.TextFormat.PlainText)

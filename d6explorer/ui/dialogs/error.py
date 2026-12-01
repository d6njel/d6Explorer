"""Fehlerdialoge."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from ...util.format import display_name

CHOICES = (("retry", "Wiederholen"), ("skip", "Überspringen"), ("skip_all", "Alle überspringen"),
           ("cancel", "Abbrechen"))


class ErrorDialog(QMessageBox):
    """Rückfrage bei einem Fehler während eines Vorgangs."""

    def __init__(self, parent, path: str, message: str):
        super().__init__(parent)
        self.setWindowTitle("Fehler")
        self.setIcon(QMessageBox.Icon.Warning)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setText(f"Problem mit „{display_name(os.path.basename(path) or path)}“")
        self.setInformativeText(f"{message}\n\n{display_name(path)}")
        self._buttons = {self.addButton(label, QMessageBox.ButtonRole.ActionRole): key for key, label in CHOICES}
        buttons = list(self._buttons)
        self.setDefaultButton(buttons[1])
        self.setEscapeButton(buttons[3])

    def choice(self) -> str:
        return self._buttons.get(self.clickedButton(), "cancel")


def report(parent, title: str, errors: list[str], details: str = "") -> QMessageBox:
    """Nicht blockierende Zusammenfassung nach einem Vorgang."""
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setTextFormat(Qt.TextFormat.PlainText)
    shown = "\n".join(errors[:12])
    if len(errors) > 12:
        shown += f"\n… und {len(errors) - 12} weitere"
    box.setText(title)
    box.setInformativeText(shown)
    if details:
        box.setDetailedText(details)
    box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    box.open()
    return box

"""Bestätigungsfragen; vorausgewählt ist immer "Abbrechen"."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox


def build(parent, text: str, detail: str = "", accept: str = "Fortfahren", destructive: bool = False):
    box = QMessageBox(parent)
    box.setWindowTitle("d6Explorer")
    box.setIcon(QMessageBox.Icon.Warning if destructive else QMessageBox.Icon.Question)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(text)
    box.setInformativeText(detail)
    role = QMessageBox.ButtonRole.DestructiveRole if destructive else QMessageBox.ButtonRole.AcceptRole
    yes = box.addButton(accept, role)
    cancel = box.addButton("Abbrechen", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    return box, yes


def ask(parent, text: str, detail: str = "", accept: str = "Fortfahren", destructive: bool = False) -> bool:
    box, yes = build(parent, text, detail, accept, destructive)
    box.exec()
    return box.clickedButton() is yes

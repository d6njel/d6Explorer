"""Passwortabfrage für Archive (maskiert; nichts wird gespeichert)."""
from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox, QLabel, QLineEdit, QVBoxLayout


class PasswordDialog(QDialog):
    def __init__(self, parent, subject: str, wrong: bool = False, prompt: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Passwort benötigt")
        self.setMinimumWidth(380)
        text = prompt or f"„{subject}“ ist mit einem Passwort geschützt."
        if wrong:
            text = "Das Passwort war falsch.\n" + text
        label = QLabel(text)
        label.setWordWrap(True)
        self.edit = QLineEdit()
        self.edit.setEchoMode(QLineEdit.EchoMode.Password)
        show = QCheckBox("Anzeigen")
        show.toggled.connect(lambda on: self.edit.setEchoMode(
            QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        buttons = QDialogButtonBox()
        buttons.addButton("OK", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Abbrechen", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        for widget in (label, self.edit, show, buttons):
            layout.addWidget(widget)
        self.edit.setFocus()

    def value(self) -> str | None:
        return self.edit.text() if self.result() == QDialog.DialogCode.Accepted else None

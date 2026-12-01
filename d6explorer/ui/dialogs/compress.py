"""Name, Format und optionales Passwort für ein neues Archiv."""
from __future__ import annotations

from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLineEdit

from ...core.archives import COMPRESS_FORMATS
from ...util import fsutil


class CompressDialog(QDialog):
    def __init__(self, parent, suggestion: str):
        super().__init__(parent)
        self.setWindowTitle("Komprimieren")
        self.setMinimumWidth(400)
        self.name = QLineEdit(suggestion)
        self.format = QComboBox()
        for fmt in COMPRESS_FORMATS:
            self.format.addItem(f".{fmt}", fmt)
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        form = QFormLayout(self)
        form.addRow("Name:", self.name)
        form.addRow("Format:", self.format)
        form.addRow("Passwort (optional):", self.password)
        buttons = QDialogButtonBox()
        self.ok_button = buttons.addButton("Erstellen", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Abbrechen", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.format.currentIndexChanged.connect(self._update)
        self.name.textChanged.connect(self._update)
        self.name.selectAll()
        self._update()

    def _update(self, *_args) -> None:
        protected = self.format.currentData() in ("zip", "7z")
        self.password.setEnabled(protected)
        self.password.setPlaceholderText("" if protected else "nur bei .zip und .7z")
        self.ok_button.setEnabled(fsutil.valid_filename(self.name.text()) is None)

    def values(self) -> tuple[str, str, str | None]:
        password = self.password.text() if self.password.isEnabled() else ""
        return self.name.text(), self.format.currentData(), password or None

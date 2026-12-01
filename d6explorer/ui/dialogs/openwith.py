"""Programm zum Öffnen auswählen."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QVBoxLayout)

from ...core import mime
from .. import icons


class OpenWithDialog(QDialog):
    def __init__(self, parent, mime_name: str, only_default: bool = False):
        super().__init__(parent)
        self.setWindowTitle("Standardprogramm wählen" if only_default else "Öffnen mit")
        self.resize(420, 480)
        self.mime_name = mime_name
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"Programm für: {mime.comment(mime_name)}"))
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Programm suchen")
        self.filter.textChanged.connect(self._apply_filter)
        layout.addWidget(self.filter)
        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(self.accept)
        layout.addWidget(self.list, 1)
        recommended = mime.apps_for(mime_name)
        known = {app.id for app in recommended}
        self._section("Empfohlen", recommended)
        self._section("Alle Programme", [a for a in mime.all_apps() if a.id not in known])
        for row in range(self.list.count()):
            if self.list.item(row).data(Qt.ItemDataRole.UserRole):
                self.list.setCurrentRow(row)
                break
        self.remember = QCheckBox("Als Standard für diesen Typ merken")
        self.remember.setChecked(only_default)
        self.remember.setVisible(not only_default)
        layout.addWidget(self.remember)
        buttons = QDialogButtonBox()
        buttons.addButton("Übernehmen" if only_default else "Öffnen", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Abbrechen", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _section(self, title: str, apps: list) -> None:
        if not apps:
            return
        header = QListWidgetItem(title)
        header.setFlags(Qt.ItemFlag.NoItemFlags)
        font = header.font()
        font.setBold(True)
        header.setFont(font)
        self.list.addItem(header)
        for app in apps:
            item = QListWidgetItem(icons.icon(app.icon or "application-x-executable", "application-x-executable"),
                                   app.name)
            item.setData(Qt.ItemDataRole.UserRole, app)
            self.list.addItem(item)

    def _apply_filter(self, text: str) -> None:
        for row in range(self.list.count()):
            item = self.list.item(row)
            app = item.data(Qt.ItemDataRole.UserRole)
            item.setHidden(bool(text) and (app is None or text.casefold() not in app.name.casefold()))

    def selected_app(self):
        item = self.list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item and not item.isHidden() else None

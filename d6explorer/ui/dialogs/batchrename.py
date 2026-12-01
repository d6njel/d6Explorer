"""Mehrere Elemente umbenennen, mit Live-Vorschau."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QSpinBox, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from ...core.batchrename import Rules, plan
from ...util.format import display_name, format_count


class BatchRenameDialog(QDialog):
    def __init__(self, parent, files: list[str]):
        super().__init__(parent)
        self.setWindowTitle(f"{format_count(len(files))} umbenennen")
        self.resize(720, 620)
        self.files = files
        self.entries: list = []

        self.search = QLineEdit()
        self.replace = QLineEdit()
        self.regex = QCheckBox("Regulärer Ausdruck")
        self.case_sensitive = QCheckBox("Groß/Klein beachten")
        self.pattern = QLineEdit()
        self.pattern.setPlaceholderText("z. B. Urlaub {n:03} oder {datum:%Y-%m-%d} {name}")
        self.start = QSpinBox()
        self.start.setRange(0, 999_999)
        self.start.setValue(1)
        self.step = QSpinBox()
        self.step.setRange(1, 1000)
        self.case = QComboBox()
        for label, key in (("Unverändert", ""), ("kleinbuchstaben", "lower"), ("GROSSBUCHSTABEN", "upper"),
                           ("Erster Buchstabe groß", "title")):
            self.case.addItem(label, key)
        self.prefix = QLineEdit()
        self.suffix = QLineEdit()
        self.keep_extension = QCheckBox("Endung unverändert lassen")
        self.keep_extension.setChecked(True)

        def row(*widgets):
            layout = QHBoxLayout()
            for widget in widgets:
                layout.addWidget(QLabel(widget) if isinstance(widget, str) else widget)
            return layout

        form = QFormLayout()
        form.addRow("Suchen:", row(self.search, "ersetzen durch", self.replace))
        form.addRow("", row(self.regex, self.case_sensitive))
        form.addRow("Muster:", self.pattern)
        hint = QLabel("Platzhalter: {name} {ext} {n} {n:03} {datum} {ordner}")
        hint.setEnabled(False)
        form.addRow("", hint)
        form.addRow("Nummerierung:", row("Start", self.start, "Schritt", self.step))
        form.addRow("Schreibweise:", self.case)
        form.addRow("Präfix / Suffix:", row(self.prefix, self.suffix))
        form.addRow("", self.keep_extension)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Bisher", "Neu", "Hinweis"])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)

        buttons = QDialogButtonBox()
        self.ok_button = buttons.addButton("Umbenennen", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Abbrechen", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.table, 1)
        layout.addWidget(buttons)

        for edit in (self.search, self.replace, self.pattern, self.prefix, self.suffix):
            edit.textChanged.connect(self.refresh)
        for check in (self.regex, self.case_sensitive, self.keep_extension):
            check.toggled.connect(self.refresh)
        for spin in (self.start, self.step):
            spin.valueChanged.connect(self.refresh)
        self.case.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def rules(self) -> Rules:
        return Rules(search=self.search.text(), replace=self.replace.text(), regex=self.regex.isChecked(),
                     case_sensitive=self.case_sensitive.isChecked(), pattern=self.pattern.text(),
                     start=self.start.value(), step=self.step.value(), case=self.case.currentData(),
                     prefix=self.prefix.text(), suffix=self.suffix.text(),
                     keep_extension=self.keep_extension.isChecked())

    def refresh(self, *_args) -> None:
        self.entries = plan(self.files, self.rules())
        self.table.setRowCount(len(self.entries))
        changes = errors = 0
        for row, (path, name, error) in enumerate(self.entries):
            old = os.path.basename(path)
            changes += name != old
            errors += bool(error)
            for column, text in enumerate((display_name(old), display_name(name), error or "")):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                if error:
                    item.setForeground(QColor("#DA4453"))
                elif column == 1 and name == old:
                    item.setForeground(self.palette().placeholderText())
                item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                self.table.setItem(row, column, item)
        self.ok_button.setEnabled(changes > 0 and errors == 0)

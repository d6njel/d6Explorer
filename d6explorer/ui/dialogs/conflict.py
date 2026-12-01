"""Dialog bei gleichnamigen Elementen."""
from __future__ import annotations

import os
import stat

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout)

from ...core import mime
from ...core.thumbnails import load_thumbnail
from ...util.format import display_name, format_datetime, format_size
from .. import icons


def _preview(path: str, info: os.stat_result):
    from PySide6.QtGui import QPixmap

    name = mime.mime_for(path, stat.S_ISDIR(info.st_mode))
    if name.startswith("image/") and stat.S_ISREG(info.st_mode) and info.st_size < 20_000_000:
        image = load_thumbnail(path, info.st_mtime, 128)
        if not image.isNull():
            return QPixmap.fromImage(image).scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatio,
                                                   Qt.TransformationMode.SmoothTransformation)
    if stat.S_ISDIR(info.st_mode):
        return icons.icon("folder").pixmap(QSize(64, 64))
    return icons.icon(mime.database().mimeTypeForName(name).iconName(), "text-x-generic").pixmap(QSize(64, 64))


class ConflictDialog(QDialog):
    def __init__(self, parent, data: dict):
        super().__init__(parent)
        self.setWindowTitle("Name bereits vorhanden")
        self.setMinimumWidth(520)
        self.action = "cancel"
        source, target = data["source"], data["target"]
        allowed = data["allowed"]
        name = display_name(os.path.basename(target))
        headline = QLabel(f"„{name}“ ist in „{display_name(os.path.basename(os.path.dirname(target)) or '/')}“ "
                          "bereits vorhanden.")
        headline.setWordWrap(True)
        headline.setTextFormat(Qt.TextFormat.PlainText)
        font = headline.font()
        font.setBold(True)
        headline.setFont(font)
        layout = QVBoxLayout(self)
        layout.addWidget(headline)

        try:
            source_info, target_info = os.lstat(source), os.lstat(target)
        except OSError:
            source_info = target_info = None
        if source_info is not None:
            newer = source_info.st_mtime - target_info.st_mtime
            for title, path, info, hint in (
                    ("Vorhandenes Element", target, target_info, "neuer" if newer < -1 else
                     "älter" if newer > 1 else ""),
                    ("Neues Element", source, source_info, "neuer" if newer > 1 else
                     "älter" if newer < -1 else "")):
                row = QHBoxLayout()
                picture = QLabel()
                picture.setFixedSize(64, 64)
                picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
                picture.setPixmap(_preview(path, info))
                size = "Ordner" if stat.S_ISDIR(info.st_mode) else format_size(info.st_size)
                text = QLabel(f"{title}\n{size}\nGeändert: {format_datetime(info.st_mtime)}"
                              + (f"  ({hint})" if hint else ""))
                row.addWidget(picture)
                row.addWidget(text, 1)
                layout.addLayout(row)

        keep = QHBoxLayout()
        keep.addWidget(QLabel("Neuer Name bei „Beide behalten“:"))
        self.name_edit = QLineEdit(display_name(data["suggestion"]))
        keep.addWidget(self.name_edit, 1)
        layout.addLayout(keep)
        self._suggestion = data["suggestion"]
        self.apply_all = QCheckBox("Für alle weiteren Konflikte übernehmen")
        self.apply_all.toggled.connect(self.name_edit.setDisabled)
        layout.addWidget(self.apply_all)

        buttons = QHBoxLayout()
        buttons.addStretch()
        self.buttons: dict[str, QPushButton] = {}
        for key, label in (("replace", "Ersetzen"), ("merge", "Zusammenführen"), ("skip", "Überspringen"),
                           ("keep_both", "Beide behalten"), ("cancel", "Abbrechen")):
            if key != "cancel" and key not in allowed:
                continue
            button = QPushButton(label)
            button.clicked.connect(lambda _c=False, key=key: self._choose(key))
            button.setAutoDefault(False)
            buttons.addWidget(button)
            self.buttons[key] = button
        # Enter darf nie etwas überschreiben.
        self.buttons["skip"].setDefault(True)
        layout.addLayout(buttons)

    def _choose(self, action: str) -> None:
        self.action = action
        self.accept()

    def reply(self) -> dict:
        action = self.action if self.result() == QDialog.DialogCode.Accepted else "cancel"
        name = self.name_edit.text()
        if name == display_name(self._suggestion):
            name = self._suggestion
        return {"action": action, "apply_all": self.apply_all.isChecked(), "name": name}

"""Eigenschaften einer oder mehrerer Dateien."""
from __future__ import annotations

import grp
import os
import shutil
import stat
import threading
import time

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QToolButton, QVBoxLayout, QWidget)

from ...core import mime, storage
from ...core.fileentry import FileEntry
from ...core.fileops import ChmodJob, RenameJob
from ...core.tags import ORDER as TAG_ORDER
from ...util import fsutil, helpers
from ...util.format import display_name, format_count, format_datetime, format_number, format_size
from .. import icons
from ...core import background
from ..filemodel import created_time, owner_name
from .openwith import OpenWithDialog

PERMISSIONS = (("Besitzer", (stat.S_IRUSR, stat.S_IWUSR, stat.S_IXUSR)),
               ("Gruppe", (stat.S_IRGRP, stat.S_IWGRP, stat.S_IXGRP)),
               ("Andere", (stat.S_IROTH, stat.S_IWOTH, stat.S_IXOTH)))


NETWORK_TIMEOUT = 30.0


def measure(paths: list[str], cancel: threading.Event, progress,
            timeout: float | None = None) -> tuple[int, int, int, bool]:
    """(Bytes, Dateien, Ordner, vollständig) rekursiv, ohne Verknüpfungen zu folgen."""
    size = files = folders = 0
    stack = list(paths)
    last = 0.0
    deadline = time.monotonic() + timeout if timeout else None
    complete = True
    while stack and not cancel.is_set():
        if deadline and time.monotonic() > deadline:
            complete = False
            break
        current = stack.pop()
        try:
            info = os.lstat(current)
        except OSError:
            continue
        if stat.S_ISDIR(info.st_mode):
            folders += 1
            try:
                with os.scandir(current) as iterator:
                    stack.extend(item.path for item in iterator)
            except OSError:
                pass
        else:
            files += 1
            size += info.st_size
        if time.monotonic() - last > 0.15:
            last = time.monotonic()
            progress(size, files, folders)
    # Die ausgewählten Ordner selbst nicht mitzählen.
    folders -= sum(1 for p in paths if os.path.isdir(p) and not os.path.islink(p))
    return size, files, max(0, folders), complete


class PropertiesDialog(QDialog):
    def __init__(self, ctx, window, files: list[str]):
        super().__init__(window)
        self.ctx = ctx
        self.window_ref = window
        self.entries = [FileEntry.from_path(p) for p in files]
        self.single = self.entries[0] if len(self.entries) == 1 else None
        self.cancel_event = threading.Event()
        self.permission_boxes: list[tuple[QCheckBox, int]] = []
        self.setWindowTitle("Eigenschaften")
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)
        head = QHBoxLayout()
        picture = QLabel()
        if self.single:
            specials = mime.special_folders()
            picture.setPixmap(icons.icon(mime.icon_name(self.single, specials), "text-x-generic")
                              .pixmap(QSize(64, 64)))
            self.name_edit = QLineEdit(display_name(self.single.name))
            self.name_edit.setReadOnly(not os.access(os.path.dirname(self.single.path), os.W_OK))
            title: QWidget = self.name_edit
        else:
            picture.setPixmap(icons.icon("document-multiple", "folder").pixmap(QSize(64, 64)))
            self.name_edit = None
            title = QLabel(format_count(len(self.entries)))
        head.addWidget(picture)
        head.addWidget(title, 1)
        layout.addLayout(head)

        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.size_label = QLabel("wird berechnet …")
        parent = os.path.dirname(files[0])
        if self.single:
            form.addRow("Typ:", self._text(mime.comment(mime.entry_mime(self.single))))
        form.addRow("Ort:", self._text(display_name(parent)))
        form.addRow("Größe:", self.size_label)
        if self.single:
            self._single_rows(form)
        self.drive_label = self._text(fsutil.mount_of(files[0]).mountpoint)
        form.addRow("Laufwerk:", self.drive_label)
        if ctx.tags is not None:
            form.addRow("Tags:", self._tag_row())
        layout.addLayout(form)
        if self.single and not self.single.is_symlink:
            layout.addWidget(self._permissions())

        buttons = QDialogButtonBox()
        buttons.addButton("OK", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Abbrechen", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.finished.connect(lambda _r: self.cancel_event.set())
        self._start_measuring(list(files))

    @staticmethod
    def _text(text: str) -> QLabel:
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return label

    def _single_rows(self, form: QFormLayout) -> None:
        entry = self.single
        if entry.is_symlink:
            form.addRow("Verknüpfung zu:", self._text(display_name(entry.link_target)))
        try:
            info = os.lstat(entry.path)
        except OSError:
            return
        form.addRow("Geändert:", self._text(format_datetime(info.st_mtime)))
        form.addRow("Zugriff:", self._text(format_datetime(info.st_atime)))
        born = created_time(entry)
        if born:
            form.addRow("Erstellt:", self._text(format_datetime(born)))
        try:
            group = grp.getgrgid(info.st_gid).gr_name
        except KeyError:
            group = str(info.st_gid)
        form.addRow("Besitzer / Gruppe:", self._text(f"{owner_name(info.st_uid)} / {group}"))
        if not entry.is_dir:
            name = mime.entry_mime(entry)
            row = QWidget()
            inner = QHBoxLayout(row)
            inner.setContentsMargins(0, 0, 0, 0)
            default = mime.default_app(name)
            self.default_label = QLabel(default.name if default else "Kein Programm festgelegt")
            change = QPushButton("Ändern …")
            change.clicked.connect(lambda: self._change_default(name))
            inner.addWidget(self.default_label, 1)
            inner.addWidget(change)
            form.addRow("Öffnen mit:", row)

    def _change_default(self, name: str) -> None:
        dialog = OpenWithDialog(self, name, only_default=True)
        if dialog.exec() and dialog.selected_app():
            app = dialog.selected_app()
            if not shutil.which("xdg-mime"):
                self.default_label.setText(helpers.install_hint("xdg-mime"))
                self.default_label.setWordWrap(True)
                return
            background.run(lambda: mime.set_default_app(app.id, name),
                                 lambda ok, _error: ok and self.default_label.setText(app.name))

    def _tag_row(self) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        files = [e.path for e in self.entries]
        found = self.ctx.tags.tags_for_many(files)
        labels = self.ctx.settings.get("tag_labels")
        self.tag_buttons = {}
        for color in TAG_ORDER:
            button = QToolButton()
            button.setAutoRaise(True)
            button.setCheckable(True)
            button.setChecked(all(color in found.get(p, ()) for p in files))
            button.setIcon(icons.tag_dot(color, 18, button.isChecked()))
            button.setIconSize(QSize(18, 18))
            button.setToolTip(labels[color])
            button.clicked.connect(lambda on, color=color, button=button: (
                button.setIcon(icons.tag_dot(color, 18, on)), self.window_ref.set_tag(files, color, on)))
            self.tag_buttons[color] = button
            layout.addWidget(button)
        layout.addStretch()
        return row

    def _permissions(self) -> QWidget:
        box = QWidget()
        grid = QGridLayout(box)
        for column, title in enumerate(("Rechte", "Lesen", "Schreiben", "Ausführen")):
            grid.addWidget(QLabel(title), 0, column)
        mode = os.lstat(self.single.path).st_mode
        own = self.single.uid == os.getuid()
        for row, (title, bits) in enumerate(PERMISSIONS, start=1):
            grid.addWidget(QLabel(title), row, 0)
            for column, bit in enumerate(bits, start=1):
                check = QCheckBox()
                check.setChecked(bool(mode & bit))
                check.setEnabled(own)
                grid.addWidget(check, row, column)
                self.permission_boxes.append((check, bit))
        return box

    def selected_mode(self) -> int:
        mode = stat.S_IMODE(os.lstat(self.single.path).st_mode)
        for check, bit in self.permission_boxes:
            mode = mode | bit if check.isChecked() else mode & ~bit
        return mode

    def _start_measuring(self, files: list[str]) -> None:
        """Größe und Belegung im Hintergrund; der Thread kennt den Dialog nicht."""
        sizes = background.channel(self._show_size)
        cancel = self.cancel_event

        def work():
            limit = NETWORK_TIMEOUT if fsutil.is_network_fs(files[0]) else None
            size, count, folders, complete = measure(
                files, cancel, lambda *progress: background.send(sizes, *progress, " …"), limit)
            if not cancel.is_set():
                suffix = "" if complete else " (mindestens; Netzlaufwerk zu langsam)"
                background.send(sizes, size, count, folders, suffix, final=True)

        background.run(lambda: storage.describe(files[0])["text"],
                       lambda text, _error: text and self._show_usage(text))
        threading.Thread(target=work, daemon=True, name="properties").start()

    def _show_size(self, size, files, folders, suffix: str) -> None:
        if self.single and not self.single.is_dir:
            self.size_label.setText(f"{format_size(size)} ({format_number(size)} Byte)")
            return
        text = (f"{format_size(size)} – {format_count(files, 'Datei', 'Dateien')}, "
                f"{format_count(folders, 'Ordner', 'Ordner')}")
        self.size_label.setText(text + suffix)

    def _show_usage(self, text: str) -> None:
        self.drive_label.setText(f"{self.drive_label.text()}\n{text}")

    def accept(self) -> None:
        if self.single:
            if self.permission_boxes and self.single.uid == os.getuid():
                mode = self.selected_mode()
                if mode != stat.S_IMODE(os.lstat(self.single.path).st_mode):
                    self.window_ref.run_job(ChmodJob(self.single.path, mode))
            name = self.name_edit.text()
            if not self.name_edit.isReadOnly() and name != display_name(self.single.name):
                self.window_ref.run_job(RenameJob(self.single.path, name))
        super().accept()

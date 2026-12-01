"""Mit Server verbinden über "gio mount"; Zugangsdaten werden nicht gespeichert."""
from __future__ import annotations

import os
import shutil

from PySide6.QtCore import QProcess, QProcessEnvironment, Signal
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QInputDialog, QLabel, QLineEdit,
                               QPushButton, QVBoxLayout)

from ...core import network
from ...safety import test_root
from ...util import helpers, proc
from ...core import background
from .password import PasswordDialog


class ConnectDialog(QDialog):
    connected = Signal(str)  # lokaler Pfad der eingebundenen Freigabe

    def __init__(self, parent, url: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Mit Server verbinden")
        self.setMinimumWidth(460)
        self.process: QProcess | None = None
        self._buffer = ""
        self._attempts = 0

        self.address = QLineEdit(url)
        self.address.setPlaceholderText("smb://server/freigabe   sftp://nutzer@server   ftp://…   dav://…")
        self.name = QLineEdit()
        self.name.setPlaceholderText("optional")
        self.remember = QCheckBox("In der Seitenleiste speichern (ohne Passwort)")
        form = QFormLayout()
        form.addRow("Adresse:", self.address)
        form.addRow("Name:", self.name)
        form.addRow("", self.remember)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.dolphin = QPushButton("Stattdessen in Dolphin öffnen")
        self.dolphin.clicked.connect(self._open_dolphin)
        self.dolphin.hide()
        buttons = QDialogButtonBox()
        self.connect_button = buttons.addButton("Verbinden", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Abbrechen", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.start)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self.status)
        layout.addWidget(self.dolphin)
        layout.addWidget(buttons)
        self.finished.connect(self._stop)

    def url(self) -> str:
        return network.strip_password(self.address.text().strip())

    def start(self) -> None:
        url = self.url()
        self.dolphin.hide()
        if not network.valid_url(url):
            self.status.setText("Bitte eine Adresse wie smb://server/freigabe oder sftp://server eingeben.")
            return
        if self.remember.isChecked():
            network.save_place(self.name.text().strip(), url)
        if network.needs_smb_package(url):
            self.status.setText(network.GVFS_SMB_HINT)
            self.dolphin.setVisible(shutil.which("dolphin") is not None)
            return
        gio = shutil.which("gio")
        if not gio:
            self.status.setText(helpers.missing_message("gio", "Verbinden"))
            return
        if test_root() is not None:
            self.status.setText("Verbinden ist im Testbetrieb nicht möglich.")
            return
        self._stop()
        self._buffer, self._attempts = "", 0
        self.process = QProcess(self)
        environment = QProcessEnvironment()
        for key, value in dict(proc.host_env(), LC_ALL="C.UTF-8").items():
            environment.insert(key, value)
        self.process.setProcessEnvironment(environment)
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.process.readyReadStandardOutput.connect(self._read)
        self.process.finished.connect(self._done)
        self.status.setText("Verbindung wird aufgebaut …")
        self.connect_button.setEnabled(False)
        self.process.start(gio, ["mount", url])

    def _read(self) -> None:
        process = self.process
        if process is None:
            return
        self._buffer += bytes(process.readAllStandardOutput()).decode("utf-8", "replace")
        kind = network.detect_prompt(self._buffer)
        if kind is None:
            return
        text, self._buffer = self._buffer.strip(), ""
        answer = self._answer(kind, text)
        if self.process is not process:
            return
        if answer is None:
            self._stop()
            self.status.setText("Abgebrochen.")
            return
        process.write((answer + "\n").encode("utf-8"))

    def _answer(self, kind: str, text: str) -> str | None:
        if kind == "password":
            dialog = PasswordDialog(self, self.url(), self._attempts > 0, "Passwort für den Server:")
            self._attempts += 1
            if self._attempts > 3:
                return None
            dialog.exec()
            return dialog.value()
        default = ""
        if "[" in text.splitlines()[-1]:
            default = text.splitlines()[-1].split("[", 1)[1].split("]", 1)[0]
        label = {"user": "Benutzername:", "domain": "Domäne:", "choice": text}[kind]
        value, ok = QInputDialog.getText(self, "Anmeldung", label, text=default)
        return value if ok else None

    def _done(self, code: int, _status) -> None:
        output = self._buffer + bytes(self.process.readAllStandardOutput()).decode("utf-8", "replace")
        self.connect_button.setEnabled(True)
        if code != 0 and "already mounted" not in output.lower():
            last = output.strip().splitlines()[-1] if output.strip() else f"Fehlercode {code}"
            self.status.setText(f"Verbindung fehlgeschlagen: {last}")
            self.dolphin.setVisible(shutil.which("dolphin") is not None)
            return
        url = self.url()
        self.status.setText("Verbunden. Ordner wird gesucht …")

        def found(path, _error):
            if path and os.path.isdir(path):
                self.connected.emit(path)
                self.accept()
            else:
                self.status.setText("Verbunden, aber kein lokaler Ordner gefunden.")
                self.dolphin.setVisible(shutil.which("dolphin") is not None)

        background.run(lambda: network.local_path_for(url), found)

    def _open_dolphin(self) -> None:
        proc.spawn_detached("dolphin", [self.url()])
        self.accept()

    def _stop(self, *_args) -> None:
        process, self.process = self.process, None
        self.connect_button.setEnabled(True)
        if process is not None and process.state() != QProcess.ProcessState.NotRunning:
            process.finished.disconnect()
            process.kill()
            process.waitForFinished(1000)

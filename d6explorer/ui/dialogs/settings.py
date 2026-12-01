"""Einstellungen und Tastenkürzel-Übersicht."""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QProcess, QProcessEnvironment, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSpinBox,
                               QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from ... import paths
from ...core import dbus_service
from ...core.tags import ORDER as TAG_ORDER
from ...util import helpers, proc
from ...util.format import display_name
from .. import icons
from ...core import background
from . import confirm

SHORTCUTS = (
    ("Strg+C / Strg+X / Strg+V", "Kopieren / Ausschneiden / Einfügen"),
    ("Strg+Umschalt+V", "Als Verknüpfung einfügen"), ("Strg+Z", "Rückgängig"), ("F2", "Umbenennen"),
    ("Entf", "In den Papierkorb"), ("Umschalt+Entf", "Endgültig löschen"), ("Strg+Umschalt+N", "Neuer Ordner"),
    ("Strg+A", "Alles auswählen"), ("Strg+F", "Suchen"), ("Strg+I", "Schnellfilter"),
    ("Strg+L", "Pfad eingeben"), ("F5", "Neu laden"), ("Strg+H", "Versteckte Dateien"),
    ("Strg+1 / 2 / 3", "Symbole / Liste / Details"), ("Strg++ / Strg+- / Strg+0",
     "Vergrößern / Verkleinern / Normalgröße"), ("Leertaste", "Schnellansicht"), ("Alt+Eingabe", "Eigenschaften"),
    ("Strg+D", "Zu Favoriten"), ("Eingabe", "Öffnen"), ("Strg+Eingabe", "In neuem Tab öffnen"),
    ("Alt+Links / Alt+Rechts / Alt+Hoch", "Zurück / Vor / Übergeordneter Ordner"), ("Rückschritt", "Zurück"),
    ("Strg+T / Strg+W", "Neuer Tab / Tab schließen"), ("Strg+Tab / Strg+Umschalt+Tab", "Tab wechseln"),
    ("Strg+N", "Neues Fenster"), ("F4", "Terminal hier öffnen"), ("F3", "Geteilte Ansicht"),
    ("Strg+Alt+1 bis 7", "Tag Rot, Orange, Gelb, Grün, Blau, Lila, Grau setzen oder entfernen"),
    ("Strg+Alt+0", "Alle Tags entfernen"),
    ("Strg+,", "Einstellungen"), ("Strg+F1", "Diese Übersicht"), ("Strg+Q", "Beenden"),
    ("Esc", "Suche, Filter oder Auswahl beenden"),
)


class ShortcutsDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Tastenkürzel")
        self.resize(620, 640)
        table = QTableWidget(len(SHORTCUTS), 2)
        table.setHorizontalHeaderLabels(["Taste", "Aktion"])
        table.verticalHeader().hide()
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for row, (key, text) in enumerate(SHORTCUTS):
            table.setItem(row, 0, QTableWidgetItem(key))
            table.setItem(row, 1, QTableWidgetItem(text))
        layout = QVBoxLayout(self)
        layout.addWidget(table)
        buttons = QDialogButtonBox()
        buttons.addButton("Schließen", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


def scripts_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "scripts"


def default_status() -> str:
    tool = proc.which("xdg-mime")
    current = ""
    if tool:
        try:
            current = proc.run([tool, "query", "default", "inode/directory"], timeout=10).stdout.strip()
        except (OSError, proc.subprocess.TimeoutExpired):
            current = ""
    reveal = "ja" if dbus_service.is_configured_default() else "nein"
    if not tool:
        current = helpers.install_hint("xdg-mime")
    return (f"Ordner öffnen mit: {current or 'unbekannt'}\n"
            f"„Im Ordner anzeigen“ (aus Browsern) übernimmt d6Explorer: {reveal}")


class SettingsDialog(QDialog):
    def __init__(self, ctx, parent):
        super().__init__(parent)
        self.ctx = ctx
        self.settings = ctx.settings
        self.setWindowTitle("Einstellungen")
        self.resize(640, 620)
        self._process: QProcess | None = None
        self.pages = QTabWidget()
        self.pages.addTab(self._general(), "Allgemein")
        self.pages.addTab(self._appearance(), "Darstellung")
        self.pages.addTab(self._search(), "Suche")
        self.pages.addTab(self._tags(), "Tags")
        self.pages.addTab(self._default(), "Standard-Dateimanager")
        layout = QVBoxLayout(self)
        layout.addWidget(self.pages)
        buttons = QDialogButtonBox()
        buttons.addButton("Schließen", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._timer = QTimer(self, interval=1000)
        self._timer.timeout.connect(self._update_index_status)
        self._timer.start()
        self._update_index_status()

    # -- Bausteine
    def _check(self, key: str, text: str) -> QCheckBox:
        box = QCheckBox(text)
        box.setChecked(self.settings.get(key))
        box.toggled.connect(lambda on: self.settings.set(key, on))
        return box

    def _spin(self, key: str, low: int, high: int, suffix: str) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(low, high)
        spin.setSuffix(suffix)
        spin.setValue(self.settings.get(key))
        spin.setKeyboardTracking(False)
        spin.valueChanged.connect(lambda value: self.settings.set(key, value))
        return spin

    def _combo(self, key: str, options) -> QComboBox:
        combo = QComboBox()
        for label, value in options:
            combo.addItem(label, value)
        combo.setCurrentIndex(max(0, combo.findData(self.settings.get(key))))
        combo.currentIndexChanged.connect(lambda _i: self.settings.set(key, combo.currentData()))
        return combo

    # -- Seiten
    def _general(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        for key, text in (
                ("single_click", "Mit einfachem Klick öffnen"),
                ("restore_tabs", "Tabs beim Start wiederherstellen"),
                ("confirm_trash", "Vor dem Verschieben in den Papierkorb nachfragen"),
                ("confirm_delete", "Vor endgültigem Löschen nachfragen"),
                ("typing_starts_search", "Tippen startet die Suche (sonst: zum Namen springen)"),
                ("show_statusbar", "Statusleiste anzeigen"),
                ("thumbnails", "Vorschaubilder anzeigen"),
                ("sizes_in_all_views", "Größe auch in Symbol- und Listenansicht anzeigen")):
            layout.addWidget(self._check(key, text))
        form = QFormLayout()
        form.addRow("Vorschaubilder bis:", self._spin("thumb_max_mb", 1, 2000, " MB"))
        layout.addLayout(form)
        layout.addStretch()
        return page

    def _appearance(self) -> QWidget:
        page = QWidget()
        form = QFormLayout(page)
        form.addRow("Farbschema:", self._combo(
            "theme_mode", (("System (wie KDE)", "system"), ("Hell", "light"), ("Dunkel", "dark"))))
        row = QHBoxLayout()
        self.accent_label = QLabel()
        choose = QPushButton("Farbe wählen …")
        choose.clicked.connect(self._choose_accent)
        system = QPushButton("Systemfarbe")
        system.clicked.connect(lambda: (self.settings.set("accent", "system"), self._update_accent()))
        row.addWidget(self.accent_label, 1)
        row.addWidget(choose)
        row.addWidget(system)
        form.addRow("Akzentfarbe:", row)
        form.addRow("Ansicht:", self._combo(
            "view_mode", (("Symbole", "icons"), ("Liste", "list"), ("Details", "details"))))
        form.addRow("Symbolgröße:", self._spin("icon_size", 32, 256, " px"))
        form.addRow("", self._check("folders_first", "Ordner zuerst"))
        form.addRow("", self._check("show_hidden", "Versteckte Dateien anzeigen"))
        self._update_accent()
        return page

    def _update_accent(self) -> None:
        value = self.settings.get("accent")
        self.accent_label.setText("Wie im System" if value == "system" else value)

    def _choose_accent(self) -> None:
        current = self.settings.get("accent")
        color = QColorDialog.getColor(QColor(current) if current != "system" else self.palette().highlight().color(),
                                      self, "Akzentfarbe")
        if color.isValid():
            self.settings.set("accent", color.name())
            self._update_accent()

    def _search(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(self._check("index_enabled", "Suchindex verwenden (schnellere Suche)"))
        form = QFormLayout()
        self.roots = QPlainTextEdit("\n".join(self.settings.get("index_roots")))
        self.roots.setFixedHeight(70)
        form.addRow("Indexierte Orte\n(einer pro Zeile):", self.roots)
        form.addRow("Aktualisieren alle:", self._spin("index_interval_min", 1, 1440, " Min."))
        self.patterns = QPlainTextEdit("\n".join(self.settings.get("ignore_patterns")))
        form.addRow("Ignorieren:", self.patterns)
        layout.addLayout(form)
        self.index_status = QLabel()
        layout.addWidget(self.index_status)
        row = QHBoxLayout()
        apply = QPushButton("Orte und Ausnahmen übernehmen")
        apply.clicked.connect(self.apply_search_lists)
        rebuild = QPushButton("Index neu aufbauen")
        rebuild.clicked.connect(lambda: self.ctx.index.request_rebuild() if self.ctx.index else None)
        row.addWidget(apply)
        row.addWidget(rebuild)
        row.addStretch()
        layout.addLayout(row)
        return page

    def apply_search_lists(self) -> None:
        def lines(widget):
            return [line.strip() for line in widget.toPlainText().splitlines() if line.strip()]

        self.settings.set("index_roots", lines(self.roots))
        self.settings.set("ignore_patterns", lines(self.patterns))
        if self.ctx.index:
            self.ctx.index.request_update()

    def _update_index_status(self) -> None:
        self.index_status.setText(self.ctx.index.describe() if self.ctx.index else "Kein Index")

    def _tags(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        form = QFormLayout()
        labels = self.settings.get("tag_labels")
        hidden = self.settings.get("tag_hidden")
        for color in TAG_ORDER:
            row = QHBoxLayout()
            dot = QLabel()
            dot.setPixmap(icons.tag_dot(color))
            edit = QLineEdit(labels[color])
            edit.editingFinished.connect(lambda color=color, edit=edit: self._rename_tag(color, edit.text()))
            visible = QCheckBox("sichtbar")
            visible.setChecked(color not in hidden)
            visible.toggled.connect(lambda on, color=color: self._set_visible(color, on))
            row.addWidget(dot)
            row.addWidget(edit, 1)
            row.addWidget(visible)
            form.addRow(row)
        layout.addLayout(form)
        layout.addWidget(self._check("copy_tags_on_copy", "Beim Kopieren Tags mitkopieren"))
        layout.addWidget(self._check("tags_xattr_mirror", "Tags zusätzlich in der Datei vermerken (für Dolphin)"))
        layout.addStretch()
        return page

    def _rename_tag(self, color: str, text: str) -> None:
        if text.strip():
            labels = self.settings.get("tag_labels")
            labels[color] = text.strip()
            self.settings.set("tag_labels", labels)

    def _set_visible(self, color: str, visible: bool) -> None:
        hidden = [c for c in self.settings.get("tag_hidden") if c != color]
        if not visible:
            hidden.append(color)
        self.settings.set("tag_hidden", hidden)

    def _default(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        text = QLabel("d6Explorer kann Dolphin als Standard ablösen. Dolphin bleibt installiert und lässt sich "
                      "jederzeit zurückholen. Nach dem Ändern bitte einmal ab- und wieder anmelden.")
        text.setWordWrap(True)
        layout.addWidget(text)
        self.default_status = QLabel("Status wird geprüft …")
        self.default_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.default_status)
        row = QHBoxLayout()
        self.set_button = QPushButton("Als Standard festlegen …")
        self.set_button.clicked.connect(lambda: self._run_script("set-default.sh", "d6Explorer als Standard-"
                                                                 "Dateimanager festlegen?", "Festlegen"))
        self.unset_button = QPushButton("Rückgängig machen …")
        self.unset_button.clicked.connect(lambda: self._run_script("unset-default.sh", "Wieder den vorherigen "
                                                                   "Dateimanager verwenden?", "Zurücksetzen"))
        row.addWidget(self.set_button)
        row.addWidget(self.unset_button)
        row.addStretch()
        layout.addLayout(row)
        if proc.in_appimage():
            appimage = os.environ["APPIMAGE"]
            menu_row = QHBoxLayout()
            self.integrate_button = QPushButton("Ins Startmenü aufnehmen")
            self.integrate_button.clicked.connect(lambda: self._run_script(
                "install.sh", "d6Explorer ins Startmenü aufnehmen? Die AppImage-Datei danach nicht verschieben.",
                "Aufnehmen", "--appimage", appimage))
            self.remove_button = QPushButton("Aus dem Startmenü entfernen")
            self.remove_button.clicked.connect(lambda: self._run_script(
                "uninstall.sh", "d6Explorer aus dem Startmenü entfernen?", "Entfernen"))
            menu_row.addWidget(self.integrate_button)
            menu_row.addWidget(self.remove_button)
            menu_row.addStretch()
            layout.addLayout(menu_row)
        self.script_output = QPlainTextEdit()
        self.script_output.setReadOnly(True)
        layout.addWidget(self.script_output, 1)
        if not (paths.xdg_data_home() / "applications" / "d6explorer.desktop").exists():
            how = "„Ins Startmenü aufnehmen“" if proc.in_appimage() else "scripts/install.sh"
            self.script_output.setPlainText(f"Hinweis: d6Explorer ist noch nicht installiert ({how}). "
                                            "Erst danach kann es Standard werden.")
        self.refresh_default_status()
        return page

    def refresh_default_status(self) -> None:
        background.run(default_status, lambda text, _error: self.default_status.setText(text or "Unbekannt"))

    def _run_script(self, name: str, question: str, accept: str, *arguments: str) -> None:
        script = scripts_dir() / name
        if not script.is_file():
            self.script_output.setPlainText(f"Skript nicht gefunden: {display_name(str(script))}")
            return
        if not confirm.ask(self, question, f"Es wird ausgeführt: {script}", accept):
            return
        self._process = QProcess(self)
        self._process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        environment = QProcessEnvironment()
        for key, value in proc.host_env().items():
            environment.insert(key, value)
        self._process.setProcessEnvironment(environment)
        self._process.finished.connect(self._script_done)
        self._process.start("bash", [str(script), *arguments])

    def _script_done(self, code: int, _status) -> None:
        output = bytes(self._process.readAllStandardOutput()).decode("utf-8", "replace")
        self.script_output.setPlainText(output + ("" if code == 0 else f"\nFehlgeschlagen (Code {code})"))
        self.refresh_default_status()

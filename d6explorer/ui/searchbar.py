"""Suchfeld mit Bereichswahl, Filter-Chips und Statuszeile."""
from __future__ import annotations

import datetime as dt

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QLineEdit, QMenu, QProgressBar, QToolButton,
                               QVBoxLayout, QWidget)

from ..core.search import query as query_module
from ..core.tags import ORDER as TAG_ORDER
from . import icons

SCOPES = (("folder", "Aktueller Ordner (mit Unterordnern)"), ("home", "Persönlicher Ordner"),
          ("all", "Alle indexierten Orte"))
CHIPS = {
    "kind": ("Typ", (("Bilder", "bild"), ("Videos", "video"), ("Audio", "audio"), ("Dokumente", "dokument"),
                     ("Archive", "archiv"), ("Code", "code"), ("Text", "text"), ("Ordner", "ordner"))),
    "date": ("Datum", (("Heute", "heute"), ("Gestern", "gestern"), ("Letzte 7 Tage", "woche"),
                       ("Letzte 30 Tage", "monat"), ("Letztes Jahr", "jahr"))),
    "size": ("Größe", (("Unter 1 MB", "<1MB"), ("1 bis 10 MB", "1MB..10MB"), ("10 bis 100 MB", "10MB..100MB"),
                       ("Über 100 MB", ">100MB"), ("Über 1 GB", ">1GB"))),
    "tag": ("Tag", ()),
}


class SearchBar(QWidget):
    changed = Signal()
    closed = Signal()
    to_results = Signal()

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.setObjectName("SearchBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.values: dict[str, str] = {}
        self._timer = QTimer(self, singleShot=True, interval=150)
        self._timer.timeout.connect(self.changed)

        self.edit = QLineEdit()
        self.edit.setPlaceholderText("Suchen … z. B. foto ext:jpg größe:>1MB datum:woche")
        self.edit.setClearButtonEnabled(True)
        self.edit.textChanged.connect(self._schedule)
        self.edit.installEventFilter(self)
        self.scope_box = QComboBox()
        for key, label in SCOPES:
            self.scope_box.addItem(label, key)
        self.scope_box.currentIndexChanged.connect(self._schedule)
        self.spinner = QProgressBar()
        self.spinner.setRange(0, 0)
        self.spinner.setTextVisible(False)
        self.spinner.setFixedSize(60, 6)
        self.spinner.hide()
        close = QToolButton()
        close.setIcon(icons.icon("window-close"))
        close.setToolTip("Suche beenden (Esc)")
        close.setAutoRaise(True)
        close.clicked.connect(self.closed)

        first = QHBoxLayout()
        first.addWidget(self.edit, 1)
        first.addWidget(self.scope_box)
        first.addWidget(self.spinner)
        first.addWidget(close)

        second = QHBoxLayout()
        self.chips: dict[str, QToolButton] = {}
        for key, (title, _options) in CHIPS.items():
            chip = QToolButton()
            chip.setObjectName("Chip")
            chip.setText(title)
            chip.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            menu = QMenu(chip)
            menu.aboutToShow.connect(lambda key=key, menu=menu: self._fill(key, menu))
            chip.setMenu(menu)
            self.chips[key] = chip
            second.addWidget(chip)
        self.status_label = QLabel()
        self.status_label.setObjectName("SearchStatus")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.status_label.setMinimumWidth(40)
        second.addSpacing(12)
        second.addWidget(self.status_label, 1)

        self.error_label = QLabel()
        self.error_label.setObjectName("SearchError")
        self.error_label.setWordWrap(True)
        self.error_label.hide()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)
        layout.addLayout(first)
        layout.addLayout(second)
        layout.addWidget(self.error_label)

    def eventFilter(self, watched, event) -> bool:
        if watched is self.edit and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self.closed.emit()
                return True
            if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if self._timer.isActive():
                    self._timer.stop()
                    self.changed.emit()
                self.to_results.emit()
                return True
        return super().eventFilter(watched, event)

    def _schedule(self, *_args) -> None:
        self._timer.start()

    def _options(self, key: str):
        if key != "tag":
            return CHIPS[key][1]
        labels = self.settings.get("tag_labels")
        hidden = self.settings.get("tag_hidden")
        return tuple((labels[c], c) for c in TAG_ORDER if c not in hidden)

    def _fill(self, key: str, menu: QMenu) -> None:
        menu.clear()
        menu.addAction("Beliebig").triggered.connect(lambda: self.set_chip(key, ""))
        menu.addSeparator()
        for label, value in self._options(key):
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(self.values.get(key) == value)
            if key == "tag":
                action.setIcon(icons.tag_dot(value))
            action.triggered.connect(lambda _c=False, value=value: self.set_chip(key, value))

    def set_chip(self, key: str, value: str) -> None:
        if value:
            self.values[key] = value
        else:
            self.values.pop(key, None)
        chip = self.chips[key]
        title = CHIPS[key][0]
        label = next((text for text, v in self._options(key) if v == value), "")
        chip.setText(f"{title}: {label}" if value else title)
        chip.setProperty("active", bool(value))
        chip.style().unpolish(chip)
        chip.style().polish(chip)
        self.changed.emit()

    def build_query(self) -> query_module.Query:
        labels = self.settings.get("tag_labels")
        query = query_module.parse(self.edit.text(), labels)
        today = dt.date.today()
        for key, value in self.values.items():
            query_module.apply_filter(query, key, value, labels, today)
        self.error_label.setText(" · ".join(query.errors))
        self.error_label.setVisible(bool(query.errors))
        return query

    def scope(self) -> str:
        return self.scope_box.currentData()

    def set_text(self, text: str) -> None:
        self.edit.setText(text)

    def text(self) -> str:
        return self.edit.text()

    def set_busy(self, busy: bool) -> None:
        self.spinner.setVisible(busy)

    def reset(self) -> None:
        self._timer.stop()
        self.edit.blockSignals(True)
        self.edit.clear()
        self.edit.blockSignals(False)
        self.scope_box.blockSignals(True)
        self.scope_box.setCurrentIndex(0)
        self.scope_box.blockSignals(False)
        for key in list(self.values):
            self.values.pop(key)
            self.chips[key].setText(CHIPS[key][0])
            self.chips[key].setProperty("active", False)
            self.chips[key].style().unpolish(self.chips[key])
            self.chips[key].style().polish(self.chips[key])
        self.status_label.clear()
        self.error_label.hide()
        self.set_busy(False)
        self._timer.stop()

"""Statuszeile: Auswahlinfo links, Speicherbelegung rechts."""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from .. import paths
from ..core import storage
from ..util.format import format_count, format_number, format_size
from ..core import background


class UsageBar(QWidget):
    def __init__(self, theme, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.fraction: float | None = None
        self.setFixedSize(120, 6)

    def set_fraction(self, fraction: float | None) -> None:
        self.fraction = fraction
        self.setVisible(fraction is not None)
        self.update()

    def paintEvent(self, _event) -> None:
        tokens = self.theme.tokens
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(tokens["border"])
        painter.drawRoundedRect(QRectF(self.rect()), 3, 3)
        if self.fraction:
            color = tokens["accent"]
            if self.fraction > 0.95:
                color = tokens["danger"]
            elif self.fraction > 0.85:
                color = tokens["warn"]
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(0, 0, max(6.0, self.width() * min(1.0, self.fraction)), 6), 3, 3)


def selection_text(total: int, selected: list, searching: bool) -> str:
    base = format_count(total, "Treffer", "Treffer") if searching else format_count(total)
    if not selected:
        return base
    folders = sum(1 for e in selected if e.is_dir)
    files = len(selected) - folders
    size = sum(e.size for e in selected if not e.is_dir)
    if folders and files:
        return (f"{base}, {format_count(folders, 'Ordner', 'Ordner')}, "
                f"{format_count(files, 'Datei', 'Dateien')} ausgewählt ({format_size(size)})")
    detail = f" ({format_size(size)})" if files else ""
    return f"{base}, {format_number(len(selected))} ausgewählt{detail}"


class StatusBar(QWidget):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.setObjectName("StatusBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.info = QLabel()
        self.usage_bar = UsageBar(ctx.theme)
        self.usage_label = QLabel()
        self.usage_bar.hide()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 4, 12, 4)
        layout.setSpacing(10)
        layout.addWidget(self.info)
        layout.addStretch()
        layout.addWidget(self.usage_bar)
        layout.addWidget(self.usage_label)
        self._path = str(paths.home())
        self._request = 0
        self._timer = QTimer(self, interval=10_000)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        ctx.theme.theme_changed.connect(self.usage_bar.update)

    def show_pane(self, pane) -> None:
        searching = pane.location is not None and pane.location.scheme == "search"
        selected = pane.selected_entries()
        self.info.setText(selection_text(pane.model.rowCount(), selected, searching))

    def set_usage_path(self, path: str) -> None:
        self._path = path
        self.refresh_usage()

    def _tick(self) -> None:
        if self.window().isVisible() and not self.window().isMinimized():
            self.refresh_usage()

    def refresh_usage(self) -> None:
        self._request += 1
        request, path = self._request, self._path

        def apply(info, _error):
            if request != self._request:
                return
            info = info or {"text": "Speicherbelegung nicht verfügbar", "fraction": None, "tooltip": ""}
            self.usage_label.setText(info["text"])
            self.usage_label.setToolTip(info["tooltip"])
            self.usage_bar.setToolTip(info["tooltip"])
            self.usage_bar.set_fraction(info["fraction"])

        background.run(lambda: storage.describe(path), apply)

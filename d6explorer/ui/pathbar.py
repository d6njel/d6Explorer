"""Brotkrumen-Pfadleiste mit Texteingabe und Vervollständigung."""
from __future__ import annotations

import os

from PySide6.QtCore import QEvent, QPoint, QStringListModel, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QCompleter, QHBoxLayout, QLabel, QLineEdit, QMenu, QSizePolicy, QStackedWidget,
                               QToolButton, QWidget)

from .. import paths
from ..core import clipboard
from ..core.location import Location
from ..util import fsutil
from ..util.format import display_name
from ..util.natsort import nat_key
from . import icons
from ..core import background

MEDIA_PREFIXES = ("/run/media/", "/media/", "/mnt/")


def segments(location: Location, device_names: dict[str, str] | None = None) -> list[tuple[str, Location]]:
    """[(Beschriftung, Ziel)] vom Anfang bis zum aktuellen Ort."""
    if location.scheme != "file":
        return [(location.display_name(), location)]
    path = location.path
    home = str(paths.home())
    names = device_names or {}
    if path == home or path.startswith(home + "/"):
        base, label = home, "⌂ Persönlicher Ordner"
    else:
        mount = fsutil.mount_of(os.path.join(path, "x")).mountpoint
        if mount != "/" and (mount in names or mount.startswith(MEDIA_PREFIXES)):
            base, label = mount, names.get(mount) or display_name(os.path.basename(mount))
        else:
            base, label = "/", "System"
    result = [(label, Location.file(base))]
    current = base
    for part in [p for p in os.path.relpath(path, base).split("/") if p not in (".", "")]:
        current = os.path.join(current, part)
        result.append((display_name(part), Location.file(current)))
    return result


def list_subfolders(directory: str, show_hidden: bool, limit: int = 500) -> list[str]:
    try:
        with os.scandir(directory) as iterator:
            names = [e.name for e in iterator if (show_hidden or not e.name.startswith(".")) and e.is_dir()]
    except OSError:
        return []
    return sorted(names, key=nat_key)[:limit]


class Crumb(QToolButton):
    def __init__(self, bar, label: str, location: Location):
        super().__init__()
        self.bar = bar
        self.location = location
        self.setObjectName("Crumb")
        self.setText(self.fontMetrics().elidedText(label, Qt.TextElideMode.ElideMiddle, 220).replace("&", "&&"))
        self.setToolTip(display_name(location.path) if location.is_file else label)
        self.setAcceptDrops(location.is_file)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.clicked.connect(lambda: bar.navigate.emit(location))

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.MiddleButton and self.rect().contains(event.position().toPoint()):
            self.bar.open_new_tab.emit(self.location)
            return
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        menu.addAction(icons.icon("tab-new"), "In neuem Tab öffnen").triggered.connect(
            lambda: self.bar.open_new_tab.emit(self.location))
        if self.location.is_file:
            menu.addAction(icons.icon("edit-copy-path", "edit-copy"), "Pfad kopieren").triggered.connect(
                lambda: QGuiApplication.clipboard().setText(display_name(self.location.path)))
        menu.exec(event.globalPos())

    def _mark(self, on: bool) -> None:
        self.setProperty("drop", on)
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, event) -> None:
        if clipboard.paths_from_mime(event.mimeData()):
            self._mark(True)
            event.acceptProposedAction()

    def dragLeaveEvent(self, event) -> None:
        self._mark(False)

    def dropEvent(self, event) -> None:
        self._mark(False)
        dropped = clipboard.paths_from_mime(event.mimeData())
        if dropped:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            self.bar.dropped.emit(dropped, self.location.path, event.modifiers(),
                                  event.mimeData().hasFormat("application/x-d6x-right-button"),
                                  self.mapToGlobal(event.position().toPoint()))


class PathBar(QStackedWidget):
    navigate = Signal(object)
    open_new_tab = Signal(object)
    dropped = Signal(object, object, object, bool, QPoint)
    edit_closed = Signal()

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.setObjectName("PathBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.location = Location.file(paths.home())
        self._crumbs: list[Crumb] = []
        self._separators: list[QLabel] = []
        self.setFixedHeight(34)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        self.bar = QWidget()
        self.bar.setMinimumWidth(60)
        layout = QHBoxLayout(self.bar)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(0)
        self.addWidget(self.bar)

        self.edit = QLineEdit()
        self.edit.returnPressed.connect(self._accept)
        self.edit.textEdited.connect(self._complete)
        self.completion_model = QStringListModel(self)
        self.completer = QCompleter(self.completion_model, self)
        self.completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.completer.setMaxVisibleItems(12)
        self.edit.setCompleter(self.completer)
        self.addWidget(self.edit)
        # Erst jetzt filtern: der Filter greift auf beide Felder zu.
        self.bar.installEventFilter(self)
        self.edit.installEventFilter(self)

    def set_location(self, location: Location) -> None:
        self.location = location
        self.setCurrentWidget(self.bar)
        layout = self.bar.layout()
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        self._crumbs, self._separators = [], []
        names = {d.mountpoint: d.name for d in self.ctx.monitor.devices if d.mountpoint}
        self.overflow = QToolButton()
        self.overflow.setObjectName("Crumb")
        self.overflow.setText("…")
        self.overflow.clicked.connect(self._overflow_menu)
        layout.addWidget(self.overflow)
        parts = segments(location, names)
        for number, (label, target) in enumerate(parts):
            if number:
                separator = QLabel("›")
                separator.setObjectName("CrumbSeparator")
                layout.addWidget(separator)
                self._separators.append(separator)
            crumb = Crumb(self, label, target)
            crumb.setProperty("current", number == len(parts) - 1)
            layout.addWidget(crumb)
            self._crumbs.append(crumb)
        if location.is_file:
            arrow = QToolButton()
            arrow.setObjectName("Crumb")
            arrow.setText("▾")
            arrow.setToolTip("Unterordner")
            arrow.clicked.connect(lambda: self._subfolders(arrow))
            layout.addWidget(arrow)
        layout.addStretch(1)
        self._fit()

    def labels(self) -> list[str]:
        return [crumb.text() for crumb in self._crumbs]

    def _fit(self) -> None:
        """Vorne ausblenden, bis die Leiste passt."""
        if not self._crumbs:
            return
        available = self.width() - 70
        widths = [c.sizeHint().width() + 12 for c in self._crumbs]
        hidden = 0
        while hidden < len(widths) - 1 and sum(widths[hidden:]) > available:
            hidden += 1
        self.overflow.setVisible(hidden > 0)
        for number, crumb in enumerate(self._crumbs):
            crumb.setVisible(number >= hidden)
        for number, separator in enumerate(self._separators, start=1):
            separator.setVisible(number > hidden or number == hidden)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit()

    def _overflow_menu(self) -> None:
        menu = QMenu(self)
        for crumb in [c for c in self._crumbs if c.isHidden()]:
            menu.addAction(crumb.text()).triggered.connect(
                lambda _c=False, location=crumb.location: self.navigate.emit(location))
        menu.exec(self.overflow.mapToGlobal(QPoint(0, self.overflow.height())))

    def _subfolders(self, button) -> None:
        directory = self.location.path
        position = button.mapToGlobal(QPoint(0, button.height()))
        show_hidden = self.ctx.settings.get("show_hidden")

        def show(names, _error):
            menu = QMenu(self)
            for name in names or ():
                target = Location.file(os.path.join(directory, name))
                menu.addAction(icons.icon("folder"), display_name(name).replace("&", "&&")).triggered.connect(
                    lambda _c=False, target=target: self.navigate.emit(target))
            if not names:
                menu.addAction("Keine Unterordner").setEnabled(False)
            menu.popup(position)

        background.run(lambda: list_subfolders(directory, show_hidden), show)

    # -- Texteingabe
    def start_edit(self) -> None:
        text = self.location.path if self.location.is_file else self.location.to_uri()
        self.edit.setText(display_name(text))
        self.setCurrentWidget(self.edit)
        self.edit.setFocus()
        self.edit.selectAll()

    def cancel_edit(self) -> None:
        if self.currentWidget() is self.edit:
            self.setCurrentWidget(self.bar)
            self.edit_closed.emit()

    def _accept(self) -> None:
        text = self.edit.text()
        base = self.location.path if self.location.is_file else None
        self.setCurrentWidget(self.bar)
        self.navigate.emit(Location.parse(text, base))
        self.edit_closed.emit()

    def _complete(self, text: str) -> None:
        if "/" not in text or "://" in text:
            self.completion_model.setStringList([])
            return
        head = text[:text.rfind("/") + 1]
        expanded = str(paths.home()) + head[1:] if head.startswith("~/") else head
        if not expanded.startswith("/"):
            return
        show_hidden = text[len(head):].startswith(".")

        def apply(names, _error):
            if self.edit.text().startswith(head) and self.currentWidget() is self.edit:
                self.completion_model.setStringList([head + display_name(n) for n in names or ()])
                self.completer.setCompletionPrefix(self.edit.text())
                self.completer.complete()

        background.run(lambda: list_subfolders(expanded, show_hidden), apply)

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if watched is self.bar and kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            self.start_edit()
            return True
        if watched is self.edit:
            if kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                self.cancel_edit()
                return True
            if kind == QEvent.Type.FocusOut and event.reason() != Qt.FocusReason.PopupFocusReason:
                self.setCurrentWidget(self.bar)
        return super().eventFilter(watched, event)

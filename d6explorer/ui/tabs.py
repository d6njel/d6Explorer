"""Tabs mit Ziel für Drag & Drop; jeder Tab kann in zwei Bereiche geteilt werden."""
from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtWidgets import QSplitter, QTabBar, QTabWidget

from ..core import clipboard

HOVER_SWITCH_MS = 600


class TabPage(QSplitter):
    def __init__(self, pane):
        super().__init__(Qt.Orientation.Horizontal)
        self.setObjectName("MainSplitter")
        self.setChildrenCollapsible(False)
        self.addWidget(pane)
        self.active = pane

    def panes(self) -> list:
        return [self.widget(i) for i in range(self.count())]


class TabBar(QTabBar):
    def __init__(self, tabs):
        super().__init__()
        self.tabs = tabs
        self.setAcceptDrops(True)
        self.setElideMode(Qt.TextElideMode.ElideMiddle)
        self._hover = -1
        self._timer = QTimer(self, singleShot=True, interval=HOVER_SWITCH_MS)
        self._timer.timeout.connect(self._switch)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.MiddleButton:
            index = self.tabAt(event.position().toPoint())
            if index >= 0:
                self.tabs.tabCloseRequested.emit(index)
                return
        super().mouseReleaseEvent(event)

    def _switch(self) -> None:
        if self._hover >= 0:
            self.setCurrentIndex(self._hover)

    def dragEnterEvent(self, event) -> None:
        if clipboard.paths_from_mime(event.mimeData()):
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        index = self.tabAt(event.position().toPoint())
        if index != self._hover:
            self._hover = index
            self._timer.start()
        if index >= 0:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._hover = -1
        self._timer.stop()

    def dropEvent(self, event) -> None:
        self._timer.stop()
        self._hover = -1
        index = self.tabAt(event.position().toPoint())
        dropped = clipboard.paths_from_mime(event.mimeData())
        if index < 0 or not dropped:
            return
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        self.tabs.dropped.emit(index, dropped, event.modifiers(),
                               event.mimeData().hasFormat("application/x-d6x-right-button"),
                               self.mapToGlobal(event.position().toPoint()))


class Tabs(QTabWidget):
    dropped = Signal(int, object, object, bool, QPoint)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setTabBar(TabBar(self))
        self.setDocumentMode(True)
        self.setMovable(True)
        self.setTabsClosable(True)
        self.setTabBarAutoHide(True)

    def pages(self) -> list[TabPage]:
        return [self.widget(i) for i in range(self.count())]

    def panes(self) -> list:
        return [pane for page in self.pages() for pane in page.panes()]

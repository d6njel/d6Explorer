"""Symbol-, Listen- und Detailansicht mit gemeinsamem Verhalten."""
from __future__ import annotations

from PySide6.QtCore import QMimeData, QPoint, QRect, QSize, Qt
from PySide6.QtGui import QDrag, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QHeaderView, QListView, QMenu, QTreeView)

from ..core import clipboard
from .delegate import ICON_TEXT_LINES, ItemDelegate
from .filemodel import COLUMNS, HEADERS

RIGHT_DRAG_MIME = "application/x-d6x-right-button"
DEFAULT_WIDTHS = {"size": 100, "mtime": 150, "type": 170, "tags": 70, "location": 260, "orig_path": 260,
                  "deleted": 150, "created": 150, "perms": 100, "owner": 90}


class FileViewMixin:
    """Tastatur, Maus, Drag & Drop. Muss vor der Qt-Klasse geerbt werden."""

    def _setup(self, pane, mode: str) -> None:
        self.pane = pane
        self.mode = mode
        self.drop_path = None
        self._press_position = None
        self._press_button = None
        self._right_drag = False
        self.setObjectName("FileView")
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setDropIndicatorShown(False)
        self.setMouseTracking(True)
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.delegate = ItemDelegate(self, pane, mode)
        self.setItemDelegate(self.delegate)
        self.delegate.rename_requested.connect(pane.rename_requested)
        self.doubleClicked.connect(self._double_clicked)
        self.clicked.connect(self._clicked)

    def _enable_drag_and_drop(self) -> None:
        """Erst nach setMovement() aufrufen: "Static" schaltet bei QListView beides wieder ab."""
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)

    def entry_at(self, position: QPoint):
        index = self.indexAt(position)
        return index.data(Qt.ItemDataRole.UserRole) if index.isValid() else None

    # -- Öffnen
    def _double_clicked(self, index) -> None:
        modifiers = QApplication.keyboardModifiers()
        if not self.pane.settings.get("single_click") and not modifiers & (
                Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
            self.pane.activate([index.data(Qt.ItemDataRole.UserRole)])

    def _clicked(self, index) -> None:
        modifiers = QApplication.keyboardModifiers()
        if self.pane.settings.get("single_click") and not modifiers & (
                Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
            self.pane.activate([index.data(Qt.ItemDataRole.UserRole)])

    # -- Tastatur
    def keyPressEvent(self, event) -> None:
        if self.state() == QAbstractItemView.State.EditingState:
            super().keyPressEvent(event)
            return
        key, modifiers = event.key(), event.modifiers()
        control = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
        alt = bool(modifiers & Qt.KeyboardModifier.AltModifier)
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not alt:
            entries = self.pane.selected_entries()
            if control:
                self.pane.open_in_new_tabs(entries)
            else:
                self.pane.activate(entries)
        elif key == Qt.Key.Key_Space and not control:
            self.pane.preview_requested.emit(self.pane)
        elif key == Qt.Key.Key_Backspace and not control and not alt:
            self.pane.go_back()
        elif key == Qt.Key.Key_Escape:
            self.pane.escape()
        elif (self.pane.settings.get("typing_starts_search") and not control and not alt
              and event.text().isprintable() and event.text().strip()):
            self.pane.type_to_search(event.text())
        else:
            super().keyPressEvent(event)

    # -- Maus
    def mousePressEvent(self, event) -> None:
        button = event.button()
        self.pane.focused.emit(self.pane)
        if button == Qt.MouseButton.BackButton:
            self.pane.go_back()
            return
        if button == Qt.MouseButton.ForwardButton:
            self.pane.go_forward()
            return
        position = event.position().toPoint()
        self._press_position = position
        self._press_button = button
        if button == Qt.MouseButton.MiddleButton:
            entry = self.entry_at(position)
            if entry is not None:
                self.pane.open_in_new_tabs([entry])
            return
        super().mousePressEvent(event)
        if not self.indexAt(position).isValid() and not event.modifiers():
            self.clearSelection()

    def mouseMoveEvent(self, event) -> None:
        if (event.buttons() & Qt.MouseButton.RightButton and self._press_button == Qt.MouseButton.RightButton
                and self._press_position is not None and self.indexAt(self._press_position).isValid()):
            moved = (event.position().toPoint() - self._press_position).manhattanLength()
            if moved >= QApplication.startDragDistance():
                self._press_button = None
                self._right_drag = True
                self.startDrag(Qt.DropAction.CopyAction)
                self._right_drag = False
            return
        super().mouseMoveEvent(event)

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            if delta:
                self.pane.zoom(1 if delta > 0 else -1)
            event.accept()
            return
        super().wheelEvent(event)

    def contextMenuEvent(self, event) -> None:
        self.pane.focused.emit(self.pane)
        index = self.indexAt(event.pos())
        if index.isValid() and not self.selectionModel().isSelected(index.siblingAtColumn(0)):
            self.pane.select_rows([index.row()])
        elif not index.isValid():
            self.clearSelection()
        self.pane.context_menu_requested.emit(self.pane, event.globalPos(), index.isValid())

    # -- Ziehen
    def startDrag(self, _actions) -> None:
        entries = [e for e in self.pane.selected_entries() if not e.extra.get("pseudo")]
        if not entries:
            return
        data: QMimeData = clipboard.build_mime([e.path for e in entries], False)
        if self._right_drag:
            data.setData(RIGHT_DRAG_MIME, b"1")
        drag = QDrag(self)
        drag.setMimeData(data)
        drag.setPixmap(self._drag_pixmap(entries))
        drag.setHotSpot(QPoint(12, 12))
        drag.exec(Qt.DropAction.CopyAction | Qt.DropAction.MoveAction | Qt.DropAction.LinkAction,
                  Qt.DropAction.CopyAction)

    def _drag_pixmap(self, entries) -> QPixmap:
        pixmap = QPixmap(72, 72)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.pane.icon_for(entries[0]).paint(painter, QRect(4, 4, 56, 56))
        if len(entries) > 1:
            tokens = self.pane.theme.tokens
            badge = QRect(40, 44, 30, 22)
            painter.setBrush(tokens["accent"])
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(badge, 11, 11)
            painter.setPen(tokens["accent_fg"])
            painter.drawText(badge, int(Qt.AlignmentFlag.AlignCenter), str(len(entries)))
        painter.end()
        return pixmap

    # -- Ablegen
    def _drag_info(self, event):
        paths = clipboard.paths_from_mime(event.mimeData())
        if not paths:
            return None, None
        entry = self.entry_at(event.position().toPoint())
        if entry is not None and entry.is_dir and entry.path not in paths and not entry.extra.get("pseudo"):
            return paths, entry.path
        return paths, None

    def dragEnterEvent(self, event) -> None:
        self._right_drag_seen = bool(event.buttons() & Qt.MouseButton.RightButton)
        if clipboard.paths_from_mime(event.mimeData()):
            self._accept(event)
        else:
            event.ignore()

    @staticmethod
    def _accept(event) -> None:
        # "Kopieren" melden: Die Quelle darf nie selbst etwas löschen, das erledigt d6Explorer.
        if event.possibleActions() & Qt.DropAction.CopyAction:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        self._right_drag_seen = bool(event.buttons() & Qt.MouseButton.RightButton)
        super().dragMoveEvent(event)  # automatisches Scrollen am Rand
        paths, folder = self._drag_info(event)
        if paths is None or folder is None and not self.pane.accepts_drop():
            self._set_drop_path(None)
            event.ignore()
            return
        self._set_drop_path(folder)
        self._accept(event)

    def dragLeaveEvent(self, event) -> None:
        self._set_drop_path(None)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        paths, folder = self._drag_info(event)
        self._set_drop_path(None)
        self.setState(QAbstractItemView.State.NoState)
        if paths is None:
            event.ignore()
            return
        right = event.mimeData().hasFormat(RIGHT_DRAG_MIME) or getattr(self, "_right_drag_seen", False)
        self._accept(event)
        self.pane.handle_drop(paths, folder, event.modifiers(), right,
                              self.viewport().mapToGlobal(event.position().toPoint()))

    def _set_drop_path(self, path) -> None:
        if path != self.drop_path:
            self.drop_path = path
            self.viewport().update()


class IconView(FileViewMixin, QListView):
    def __init__(self, pane, parent=None):
        super().__init__(parent)
        self._setup(pane, "icons")
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setMovement(QListView.Movement.Static)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setUniformItemSizes(True)
        self.setLayoutMode(QListView.LayoutMode.Batched)
        self.setBatchSize(300)
        self.setSelectionRectVisible(True)
        self.setWordWrap(True)
        self.setSpacing(0)
        self._enable_drag_and_drop()

    def set_icon_size(self, size: int) -> None:
        self.setIconSize(QSize(size, size))
        width = max(size + 36, 112)
        lines = ICON_TEXT_LINES + bool(self.pane.settings.get("sizes_in_all_views"))
        self.setGridSize(QSize(width, size + lines * self.fontMetrics().height() + 22))
        self.scheduleDelayedItemsLayout()


class ListView(FileViewMixin, QListView):
    """Kompakte, mehrspaltige Liste."""

    def __init__(self, pane, parent=None):
        super().__init__(parent)
        self._setup(pane, "list")
        self.setViewMode(QListView.ViewMode.ListMode)
        self.setFlow(QListView.Flow.TopToBottom)
        self.setWrapping(True)
        self.setMovement(QListView.Movement.Static)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setUniformItemSizes(True)
        self.setLayoutMode(QListView.LayoutMode.Batched)
        self.setBatchSize(300)
        self.setSelectionRectVisible(True)
        self._enable_drag_and_drop()

    def set_icon_size(self, size: int) -> None:
        small = max(16, min(48, size // 3))
        self.setIconSize(QSize(small, small))
        extra = 70 if self.pane.settings.get("sizes_in_all_views") else 0
        self.setGridSize(QSize(260 + small + extra, max(small, self.fontMetrics().height()) + 12))
        self.scheduleDelayedItemsLayout()


class DetailsView(FileViewMixin, QTreeView):
    def __init__(self, pane, parent=None):
        super().__init__(parent)
        self._setup(pane, "details")
        self.setRootIsDecorated(False)
        self.setIndentation(0)
        self.setItemsExpandable(False)
        self.setUniformRowHeights(True)
        self.setAllColumnsShowFocus(True)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._restoring = False
        header = self.header()
        header.setStretchLastSection(False)
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self._header_menu)
        header.sectionClicked.connect(self._section_clicked)
        header.sectionResized.connect(self._section_resized)
        self._enable_drag_and_drop()

    def drawBranches(self, painter, rect, index) -> None:
        pass

    def set_icon_size(self, size: int) -> None:
        small = max(16, min(48, size // 3))
        self.setIconSize(QSize(small, small))
        self.scheduleDelayedItemsLayout()

    def visible_columns(self) -> list[str]:
        columns = list(self.pane.settings.get("details_columns"))
        scheme = self.pane.location.scheme if self.pane.location else "file"
        extra = {"search": ["location"], "tag": ["location"], "recent": ["location"],
                 "network": ["location"], "trash": ["orig_path", "deleted"]}.get(scheme, [])
        if scheme == "trash":
            columns = [c for c in columns if c not in ("mtime", "type")]
        elif scheme == "network":
            columns = ["name"]
        return ["name"] + [c for c in extra + columns if c != "name" and c in COLUMNS]

    def apply_columns(self) -> None:
        if self.model() is None:
            return
        header = self.header()
        wanted = self.visible_columns()
        widths = self.pane.settings.get("column_widths")
        self._restoring = True
        for number, column in enumerate(COLUMNS):
            header.setSectionHidden(number, column not in wanted)
        for position, column in enumerate(wanted):
            header.moveSection(header.visualIndex(COLUMNS.index(column)), position)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setMinimumSectionSize(60)
        for column in wanted[1:]:
            number = COLUMNS.index(column)
            header.setSectionResizeMode(number, QHeaderView.ResizeMode.Interactive)
            header.resizeSection(number, int(widths.get(column, DEFAULT_WIDTHS.get(column, 120))))
        self._restoring = False

    def show_sort_indicator(self, key: str, descending: bool) -> None:
        header = self.header()
        if key in COLUMNS:
            header.setSortIndicatorShown(True)
            header.setSortIndicator(COLUMNS.index(key), Qt.SortOrder.DescendingOrder if descending
                                    else Qt.SortOrder.AscendingOrder)
        else:
            header.setSortIndicatorShown(False)

    def _section_clicked(self, number: int) -> None:
        self.pane.sort_by_column(COLUMNS[number])

    def _section_resized(self, number: int, _old: int, new: int) -> None:
        if self._restoring or number == 0 or new <= 0:
            return
        widths = self.pane.settings.get("column_widths")
        widths[COLUMNS[number]] = new
        self.pane.settings.set("column_widths", widths)

    def _header_menu(self, position: QPoint) -> None:
        menu = QMenu(self)
        chosen = self.pane.settings.get("details_columns")
        for column in ("size", "mtime", "type", "tags", "created", "perms", "owner"):
            action = menu.addAction(HEADERS[column])
            action.setCheckable(True)
            action.setChecked(column in chosen)
            action.setData(column)
        picked = menu.exec(self.header().mapToGlobal(position))
        if picked is None:
            return
        column = picked.data()
        chosen = [c for c in chosen if c != column] + ([column] if picked.isChecked() else [])
        order = [c for c in COLUMNS if c in chosen or c == "name"]
        self.pane.settings.set("details_columns", order)
        self.apply_columns()

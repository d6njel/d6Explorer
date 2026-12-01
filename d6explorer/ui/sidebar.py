"""Seitenleiste: Orte, Favoriten, Geräte, Netzwerk und Tags."""
from __future__ import annotations

import os

from PySide6.QtCore import QEvent, QMimeData, QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QDrag, QPainter
from PySide6.QtWidgets import (QGridLayout, QInputDialog, QMenu, QMessageBox, QScrollArea, QSizePolicy,
                               QFrame, QToolButton, QVBoxLayout, QWidget)

from .. import paths
from ..core import clipboard, network, storage, trash
from ..core.location import Location
from ..core.tags import ORDER as TAG_ORDER
from ..util.format import display_name, format_size
from . import icons
from ..core import background

BOOKMARK_MIME = "application/x-d6x-bookmark"
RIGHT_DRAG_MIME = "application/x-d6x-right-button"
ROW_HEIGHT = 28  # kompakt, damit bei 760 px Fensterhöhe alle Abschnitte sichtbar sind
CIRCLE_SIZE = 28
PLACES = (("desktop", "Arbeitsfläche", "user-desktop"), ("documents", "Dokumente", "folder-documents"),
          ("downloads", "Downloads", "folder-download"), ("pictures", "Bilder", "folder-pictures"),
          ("videos", "Videos", "folder-videos"), ("music", "Musik", "folder-music"))
SECTIONS = (("places", "Orte"), ("favorites", "Favoriten"), ("devices", "Geräte"), ("network", "Netzwerk"),
            ("tags", "Tags"))


class SidebarRow(QWidget):
    """Ein Eintrag. ``kind``: place | trash | recent | favorite | device | share | saved | action | tag."""

    clicked = Signal(object)
    middle_clicked = Signal(object)

    def __init__(self, sidebar, kind: str, label: str, icon_name: str = "folder", location: Location | None = None,
                 data=None):
        super().__init__()
        self.sidebar = sidebar
        self.kind = kind
        self.label = label
        self.icon_name = icon_name
        self.location = location
        self.data = data
        self.selected = False
        self.dimmed = False
        self.usage: float | None = None
        self.drop_mark = ""  # "" | into | above | below
        self.button: QToolButton | None = None
        self._press: QPoint | None = None
        self._moving = False
        self.setFixedHeight(ROW_HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setAcceptDrops(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setToolTip(display_name(location.path if location and location.is_file else label))

    def add_button(self, icon_name: str, tooltip: str, callback) -> None:
        self.button = QToolButton(self)
        self.button.setIcon(icons.icon(icon_name))
        self.button.setIconSize(QSize(14, 14))
        self.button.setAutoRaise(True)
        self.button.setToolTip(tooltip)
        self.button.setFixedSize(24, 24)
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.clicked.connect(callback)

    def resizeEvent(self, event) -> None:
        if self.button:
            self.button.move(self.width() - 30, (self.height() - 24) // 2)
        super().resizeEvent(event)

    def sizeHint(self) -> QSize:
        return QSize(120, ROW_HEIGHT)

    def paintEvent(self, _event) -> None:
        tokens = self.sidebar.ctx.theme.tokens
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        body = QRectF(self.rect()).adjusted(6, 1, -6, -1)
        radius = tokens["radius_small"]
        text = tokens["fg"]
        painter.setPen(Qt.PenStyle.NoPen)
        if self.selected:
            painter.setBrush(tokens["accent"])
            painter.drawRoundedRect(body, radius, radius)
            text = tokens["accent_fg"]
        elif self.drop_mark == "into":
            painter.setBrush(tokens["selected_inactive"])
            painter.drawRoundedRect(body, radius, radius)
        elif self.underMouse():
            painter.setBrush(tokens["hover"])
            painter.drawRoundedRect(body, radius, radius)
        if self.drop_mark in ("above", "below"):
            painter.setBrush(tokens["accent"])
            y = 0 if self.drop_mark == "above" else self.height() - 2
            painter.drawRect(8, y, self.width() - 16, 2)
        if self.dimmed:
            painter.setOpacity(0.45)
        icon_rect = QRect(14, (self.height() - 16) // 2, 16, 16)
        icons.icon(self.icon_name, "folder").paint(painter, icon_rect)
        right = self.width() - (34 if self.button else 12)
        area = QRect(38, 0, max(0, right - 38), self.height() - (6 if self.usage is not None else 0))
        painter.setPen(text)
        label = painter.fontMetrics().elidedText(display_name(self.label), Qt.TextElideMode.ElideRight,
                                                 area.width())
        painter.drawText(area, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), label)
        if self.usage is not None:
            track = QRectF(38, self.height() - 7, area.width(), 3)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(tokens["border"])
            painter.drawRoundedRect(track, 1.5, 1.5)
            color = tokens["accent_fg"] if self.selected else tokens["accent"]
            if self.usage > 0.95:
                color = tokens["danger"]
            elif self.usage > 0.85:
                color = tokens["warn"]
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(track.x(), track.y(), track.width() * self.usage, 3), 1.5, 1.5)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = event.position().toPoint()
            self._moving = False

    def order_key(self) -> str:
        """Dauerhafter Name des Eintrags für die gespeicherte Reihenfolge."""
        if self.kind == "device":
            return f"{self.data.name}|{self.data.size}"
        if self.kind == "saved":
            return self.data["url"]
        if self.kind == "tag":
            return self.data
        if self.location is None:
            return str(self.data)
        return f"{self.location.scheme}:{self.location.path}"

    def mouseMoveEvent(self, event) -> None:
        if self._press is None:
            return
        if not self._moving and (event.position().toPoint() - self._press).manhattanLength() < 10:
            return
        if self.kind != "favorite":
            # Eintrag innerhalb seines Abschnitts verschieben.
            self._moving = True
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self.sidebar.show_item_target(self, event.globalPosition().toPoint())
            return
        self._press = None
        data = QMimeData()
        data.setData(BOOKMARK_MIME, os.fsencode(self.data["path"]))
        drag = QDrag(self)
        drag.setMimeData(data)
        drag.setPixmap(self.grab())
        drag.exec(Qt.DropAction.MoveAction)

    def mouseReleaseEvent(self, event) -> None:
        inside = self.rect().contains(event.position().toPoint())
        if self._moving and event.button() == Qt.MouseButton.LeftButton:
            self._moving, self._press = False, None
            if self.kind == "tag":
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self.unsetCursor()
            self.sidebar.move_item(self, event.globalPosition().toPoint())
            return
        if event.button() == Qt.MouseButton.LeftButton and self._press is not None and inside:
            self._press = None
            self.clicked.emit(self)
        elif event.button() == Qt.MouseButton.MiddleButton and inside:
            self.middle_clicked.emit(self)

    def contextMenuEvent(self, event) -> None:
        self.sidebar.show_row_menu(self, event.globalPos())

    def set_mark(self, mark: str) -> None:
        if mark != self.drop_mark:
            self.drop_mark = mark
            self.update()

    def dragEnterEvent(self, event) -> None:
        self.dragMoveEvent(event)

    def dragMoveEvent(self, event) -> None:
        mark = self.sidebar.drop_zone(self, event.mimeData(), event.position().toPoint())
        self.set_mark(mark)
        if mark:
            event.setDropAction(Qt.DropAction.MoveAction if event.mimeData().hasFormat(BOOKMARK_MIME)
                                else Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self.set_mark("")

    def dropEvent(self, event) -> None:
        mark = self.drop_mark
        self.set_mark("")
        if not mark:
            event.ignore()
            return
        event.setDropAction(Qt.DropAction.MoveAction if event.mimeData().hasFormat(BOOKMARK_MIME)
                            else Qt.DropAction.CopyAction)
        event.accept()
        self.sidebar.perform_drop(self, mark, event.mimeData(), event.modifiers(),
                                  self.mapToGlobal(event.position().toPoint()))


class TagCircle(SidebarRow):
    """Ein Tag als anklickbarer Farbkreis (Name als Hinweistext)."""

    def __init__(self, sidebar, color: str, label: str):
        super().__init__(sidebar, "tag", label, location=Location("tag", color), data=color)
        # Die Listenzeilen ignorieren ihre Breite; ein Kreis muss sie behalten.
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setFixedSize(CIRCLE_SIZE, CIRCLE_SIZE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def sizeHint(self) -> QSize:
        return QSize(CIRCLE_SIZE, CIRCLE_SIZE)

    def paintEvent(self, _event) -> None:
        tokens = self.sidebar.ctx.theme.tokens
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        radius = tokens["radius_small"]
        if self.selected:
            painter.setBrush(tokens["accent"])
            painter.drawRoundedRect(QRectF(self.rect()), radius, radius)
        elif self.drop_mark:
            painter.setBrush(tokens["selected_inactive"])
            painter.drawRoundedRect(QRectF(self.rect()), radius, radius)
        elif self.underMouse():
            painter.setBrush(tokens["hover"])
            painter.drawRoundedRect(QRectF(self.rect()), radius, radius)
        ring = tokens["accent_fg"] if self.selected else None
        icons.draw_dot(painter, QRectF(7, 7, CIRCLE_SIZE - 14, CIRCLE_SIZE - 14), self.data, ring)


class Section(QWidget):
    def __init__(self, sidebar, key: str, title: str):
        super().__init__()
        self.sidebar = sidebar
        self.key = key
        self.header = QToolButton()
        self.header.setObjectName("SidebarHeader")
        self.header.setText(title)
        self.header.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.header.setIconSize(QSize(10, 10))
        self.header.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.header.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.header.clicked.connect(self.toggle)
        self.header.installEventFilter(self)
        self._press: QPoint | None = None
        self._moving = False
        self.header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.header.customContextMenuRequested.connect(
            lambda pos: sidebar.show_section_menu(key, self.header.mapToGlobal(pos)))
        self.body = QWidget()
        self.rows = self._create_body_layout()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.header)
        layout.addWidget(self.body)
        self.setAcceptDrops(key == "favorites")
        self._apply(key not in sidebar.ctx.settings.get("collapsed_sections"))

    def eventFilter(self, watched, event) -> bool:
        """Überschrift mit der Maus ziehen verschiebt den ganzen Abschnitt."""
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            self._press = event.globalPosition().toPoint()
            self._moving = False
        elif kind == QEvent.Type.MouseMove and self._press is not None:
            position = event.globalPosition().toPoint()
            if not self._moving and (position - self._press).manhattanLength() >= 10:
                self._moving = True
                self.header.setCursor(Qt.CursorShape.ClosedHandCursor)
            if self._moving:
                self.sidebar.show_section_target(self.key, position)
                return True
        elif kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            moving, self._moving, self._press = self._moving, False, None
            if moving:
                self.header.setDown(False)  # Loslassen darf nicht ein-/ausklappen
                self.header.unsetCursor()
                self.sidebar.move_section(self.key, event.globalPosition().toPoint())
                return True
        return False

    def _create_body_layout(self):
        layout = QVBoxLayout(self.body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(1)
        return layout

    def _apply(self, expanded: bool) -> None:
        self.body.setVisible(expanded)
        self.header.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)

    def toggle(self) -> None:
        settings = self.sidebar.ctx.settings
        collapsed = [k for k in settings.get("collapsed_sections") if k != self.key]
        expanded = self.body.isHidden()
        if not expanded:
            collapsed.append(self.key)
        settings.set("collapsed_sections", collapsed)
        self._apply(expanded)

    def reorder(self, keys: list[str]) -> None:
        """Gespeicherte Reihenfolge anwenden; unbekannte Einträge folgen hinten."""
        rows = self.all_rows()
        rank = {key: number for number, key in enumerate(keys)}
        wanted = sorted(rows, key=lambda row: rank.get(row.order_key(), len(rank)))
        if wanted == rows:
            return
        for row in rows:
            self.rows.removeWidget(row)
        for row in wanted:
            self._place(row)

    def _place(self, row: SidebarRow) -> None:
        self.rows.addWidget(row)

    def clear(self) -> None:
        self.sidebar.drop_line.hide()
        while self.rows.count():
            widget = self.rows.takeAt(0).widget()
            if widget:
                widget.hide()
                widget.deleteLater()

    def _connect(self, row: SidebarRow) -> None:
        row.clicked.connect(self.sidebar.activate_row)
        row.middle_clicked.connect(self.sidebar.middle_row)

    def add(self, row: SidebarRow) -> SidebarRow:
        self._connect(row)
        self.rows.addWidget(row)
        return row

    def all_rows(self) -> list[SidebarRow]:
        return [self.rows.itemAt(i).widget() for i in range(self.rows.count())]

    # Ablegen auf Überschrift oder freie Fläche heftet als Favorit an.
    def dragEnterEvent(self, event) -> None:
        if any(os.path.isdir(p) for p in clipboard.paths_from_mime(event.mimeData())):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()

    def dropEvent(self, event) -> None:
        for path in clipboard.paths_from_mime(event.mimeData()):
            if os.path.isdir(path):
                self.sidebar.ctx.bookmarks.add(path)
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()


class TagSection(Section):
    """Farbkreise nebeneinander; bei schmaler Seitenleiste in mehreren Reihen."""

    def _create_body_layout(self):
        layout = QGridLayout(self.body)
        layout.setContentsMargins(8, 0, 4, 2)
        layout.setSpacing(1)
        layout.setAlignment(Qt.AlignmentFlag.AlignLeft)
        return layout

    def add(self, row: SidebarRow) -> SidebarRow:
        self._connect(row)
        self._place(row)
        self._reflow()
        return row

    def _place(self, row: SidebarRow) -> None:
        self.rows.addWidget(row, 0, self.rows.count())

    def reorder(self, keys: list[str]) -> None:
        super().reorder(keys)
        self._reflow()

    def _reflow(self) -> None:
        circles = self.all_rows()
        columns = max(1, (self.width() - 12) // (CIRCLE_SIZE + 1))
        for circle in circles:
            self.rows.removeWidget(circle)
        for number, circle in enumerate(circles):
            self.rows.addWidget(circle, number // columns, number % columns)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._reflow()


class Sidebar(QWidget):
    """Scrollbare, verschiebbare Abschnitte. Stehen die Tags ganz unten, bleiben sie
    dort fest sichtbar."""

    navigate = Signal(object)
    open_new_tab = Signal(object)

    def __init__(self, ctx, window):
        super().__init__()
        self.ctx = ctx
        self.window_ref = window
        self.current: Location | None = None
        self.drop_line = QFrame(self)
        self.drop_line.hide()
        self._shares: list[dict] = []
        self._usage: dict[str, float] = {}
        self._trash_full = False
        self.setObjectName("Sidebar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setMinimumWidth(150)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("SidebarScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("Sidebar")
        content.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 4, 0, 8)
        layout.setSpacing(4)
        self.sections = {key: (TagSection if key == "tags" else Section)(self, key, title)
                         for key, title in SECTIONS}
        self.content_layout = layout
        layout.addStretch()
        self.scroll.setWidget(content)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 4)
        outer.setSpacing(0)
        outer.addWidget(self.scroll, 1)
        self.outer_layout = outer
        self.apply_section_order()

        ctx.bookmarks.changed.connect(self.build_favorites)
        ctx.monitor.devices_changed.connect(self._devices_changed)
        ctx.settings.changed.connect(self._setting_changed)
        ctx.theme.theme_changed.connect(self.rebuild)
        self.rebuild()
        self.refresh_state()

    def rebuild(self) -> None:
        self.build_places()
        self.build_favorites()
        self.build_devices()
        self.build_network()
        self.build_tags()

    def _setting_changed(self, key: str) -> None:
        if key in ("tag_labels", "tag_hidden"):
            self.build_tags()
        elif key == "hide_system_partitions":
            self.build_devices()
            self.refresh_state()
        elif key == "section_order":
            self.apply_section_order()
        elif key == "item_order":
            if self.ctx.settings.get("item_order"):
                for name in self.sections:
                    self.apply_item_order(name)
            else:
                self.rebuild()  # zurück zur Standardreihenfolge

    # -- Reihenfolge der Einträge
    def apply_item_order(self, name: str) -> None:
        self.sections[name].reorder(self.ctx.settings.get("item_order").get(name, []))

    def _item_target(self, row: SidebarRow, position: QPoint) -> tuple[Section, int, list[SidebarRow]]:
        section = next(s for s in self.sections.values() if row in s.all_rows())
        others = [other for other in section.all_rows() if other is not row]
        point = section.body.mapFromGlobal(position)
        index = 0
        for number, other in enumerate(others):
            area = other.geometry()
            if row.kind == "tag":  # Kreise: zeilenweise von links nach rechts
                before = point.y() > area.bottom() or (point.y() >= area.top() and point.x() > area.center().x())
            else:
                before = point.y() > area.center().y()
            if before:
                index = number + 1
        return section, index, others

    def show_item_target(self, row: SidebarRow, position: QPoint) -> None:
        _section, index, others = self._item_target(row, position)
        if not others or not self.rect().contains(self.mapFromGlobal(position)):
            self.drop_line.hide()
            return
        after = index == len(others)
        other = others[-1] if after else others[index]
        origin = other.mapTo(self, QPoint(0, 0))
        if row.kind == "tag":
            x = origin.x() + (other.width() - 1 if after else -1)
            self.drop_line.setGeometry(max(0, x), origin.y() + 4, 2, other.height() - 8)
        else:
            y = origin.y() + (other.height() - 1 if after else -1)
            self.drop_line.setGeometry(8, y, self.width() - 16, 2)
        self.drop_line.setStyleSheet(f"background: {self.ctx.theme.tokens['accent'].name()};")
        self.drop_line.show()
        self.drop_line.raise_()

    def move_item(self, row: SidebarRow, position: QPoint) -> None:
        self.drop_line.hide()
        if not self.rect().contains(self.mapFromGlobal(position)):
            return  # außerhalb losgelassen: abbrechen
        section, index, others = self._item_target(row, position)
        others.insert(index, row)
        keys = [item.order_key() for item in others]
        if keys == [item.order_key() for item in section.all_rows()]:
            return
        orders = self.ctx.settings.get("item_order")
        # Gerade fehlende Einträge (z. B. abgezogener Stick) behalten ihren Platz.
        for number, key in enumerate(orders.get(section.key, [])):
            if key not in keys:
                keys.insert(number, key)
        orders = {**orders, section.key: keys}
        self.ctx.settings.set("item_order", orders)

    # -- Reihenfolge der Abschnitte
    def section_order(self) -> list[str]:
        known = [key for key, _title in SECTIONS]
        saved = [key for key in dict.fromkeys(self.ctx.settings.get("section_order")) if key in known]
        return saved + [key for key in known if key not in saved]

    def apply_section_order(self) -> None:
        order = self.section_order()
        for section in self.sections.values():
            self.content_layout.removeWidget(section)
            self.outer_layout.removeWidget(section)
        pinned = order[-1] == "tags"
        for position, key in enumerate(order):
            section = self.sections[key]
            if pinned and key == "tags":
                self.outer_layout.addWidget(section)
            else:
                self.content_layout.insertWidget(position, section)
            section.setVisible(key != "devices" or bool(self.shown_devices()))

    def _target_index(self, key: str, position: QPoint) -> tuple[int, list[str]]:
        """Einfügestelle unter dem Mauszeiger und die übrigen Abschnitte."""
        others = [k for k in self.section_order() if k != key]
        y = self.mapFromGlobal(position).y()
        index = 0
        for number, other in enumerate(others):
            section = self.sections[other]
            if not section.isHidden() and y > section.mapTo(self, QPoint(0, section.height() // 2)).y():
                index = number + 1
        return index, others

    def show_section_target(self, key: str, position: QPoint) -> None:
        index, others = self._target_index(key, position)
        if index < len(others):
            y = self.sections[others[index]].mapTo(self, QPoint(0, 0)).y() - 3
        else:
            last = self.sections[others[-1]]
            y = last.mapTo(self, QPoint(0, last.height())).y()
        self.drop_line.setStyleSheet(f"background: {self.ctx.theme.tokens['accent'].name()};")
        self.drop_line.setGeometry(8, max(0, min(y, self.height() - 2)), self.width() - 16, 2)
        self.drop_line.show()
        self.drop_line.raise_()

    def move_section(self, key: str, position: QPoint) -> None:
        self.drop_line.hide()
        index, others = self._target_index(key, position)
        others.insert(index, key)
        if others != self.section_order():
            self.ctx.settings.set("section_order", others)

    def rows(self, section: str | None = None) -> list[SidebarRow]:
        chosen = [self.sections[section]] if section else self.sections.values()
        return [row for part in chosen for row in part.all_rows()]

    def build_places(self) -> None:
        section = self.sections["places"]
        section.clear()
        home = paths.home()
        section.add(SidebarRow(self, "place", "Persönlicher Ordner", "user-home", Location.file(home)))
        folders = paths.user_dirs()
        for key, label, icon_name in PLACES:
            if key in folders:
                section.add(SidebarRow(self, "place", label, icon_name, Location.file(folders[key])))
        section.add(SidebarRow(self, "recent", "Zuletzt verwendet", "document-open-recent", Location("recent")))
        section.add(SidebarRow(self, "trash", "Papierkorb",
                               "user-trash-full" if self._trash_full else "user-trash", Location("trash")))
        self.apply_item_order("places")
        self._mark_current()

    def build_favorites(self) -> None:
        section = self.sections["favorites"]
        section.clear()
        for item in self.ctx.bookmarks.items:
            row = section.add(SidebarRow(self, "favorite", item["label"], "folder",
                                         Location.file(item["path"]), item))
            row.dimmed = not os.path.isdir(item["path"])
        section.header.setToolTip("Ordner hierher ziehen oder Strg+D")
        self._mark_current()

    def _devices_changed(self, _devices) -> None:
        self.build_devices()
        self.refresh_state()

    def shown_devices(self) -> list:
        hide = self.ctx.settings.get("hide_system_partitions")
        return [d for d in self.ctx.monitor.devices if not (hide and d.system_partition)]

    def build_devices(self) -> None:
        section = self.sections["devices"]
        section.clear()
        for device in self.shown_devices():
            location = Location.file(device.mountpoint) if device.mountpoint else None
            row = section.add(SidebarRow(self, "device", device.short_name, device.icon, location, device))
            row.setToolTip(f"{device.name}\n{device.dev_path} · {device.fstype} · {format_size(device.size)}\n"
                           f"{device.mountpoint or 'Nicht eingehängt (Klick hängt ein)'}")
            row.usage = self._usage.get(device.mountpoint)
            if not device.is_system and (device.mountpoint or device.is_external):
                row.add_button("media-eject", "Auswerfen" if device.is_external else "Aushängen",
                               lambda _c=False, device=device: self.window_ref.eject_device(device))
        section.setVisible(bool(self.shown_devices()))
        self.apply_item_order("devices")
        self._mark_current()

    def build_network(self) -> None:
        section = self.sections["network"]
        section.clear()
        for share in self._shares:
            row = section.add(SidebarRow(self, "share", share["name"], "folder-remote",
                                         Location.file(share["path"]), share))
            if share["gvfs"]:
                row.add_button("media-eject", "Trennen",
                               lambda _c=False, share=share: self.window_ref.disconnect_share(share))
        for place in network.load_places():
            section.add(SidebarRow(self, "saved", place["name"], "network-server",
                                   Location("network", place["url"]), place))
        section.add(SidebarRow(self, "action", "Netzwerk durchsuchen", "network-workgroup", Location("network")))
        section.add(SidebarRow(self, "action", "Mit Server verbinden …", "network-connect", None, "connect"))
        self.apply_item_order("network")
        self._mark_current()

    def build_tags(self) -> None:
        section = self.sections["tags"]
        section.clear()
        labels = self.ctx.settings.get("tag_labels")
        hidden = self.ctx.settings.get("tag_hidden")
        for color in TAG_ORDER:
            if color not in hidden:
                section.add(TagCircle(self, color, labels[color]))
        self.apply_item_order("tags")
        self._mark_current()

    def refresh_state(self) -> None:
        """Papierkorb-Symbol, Füllstände und Netzwerkfreigaben im Hintergrund ermitteln."""
        mountpoints = [d.mountpoint for d in self.ctx.monitor.devices if d.mountpoint]

        def collect():
            usage = {}
            for point in mountpoints:
                found = storage.usage_for(point)
                if found and found[1]:
                    usage[point] = found[0] / found[1]
            return not trash.is_empty(), usage, network.mounted_shares()

        def apply(result, error):
            if error or result is None:
                return
            full, usage, shares = result
            self._usage = usage
            for row in self.rows("devices"):
                row.usage = usage.get(row.data.mountpoint)
                row.update()
            for row in self.rows("places"):
                if row.kind == "trash":
                    row.icon_name = "user-trash-full" if full else "user-trash"
                    row.update()
            self._trash_full = full
            if shares != self._shares:
                self._shares = shares
                self.build_network()

        background.run(collect, apply)

    def set_current(self, location: Location) -> None:
        self.current = location
        self._mark_current()

    def _mark_current(self) -> None:
        chosen = None
        for row in self.rows():
            row.selected = False
            if chosen is None and self.current is not None and row.location == self.current:
                chosen = row
                row.selected = True
            row.update()

    # -- Klicks
    def activate_row(self, row: SidebarRow) -> None:
        if row.kind == "action" and row.data == "connect":
            self.window_ref.connect_server("")
        elif row.kind == "device" and row.location is None:
            self.window_ref.mount_device(row.data)
        elif row.kind == "saved":
            self.window_ref.connect_server(row.data["url"])
        elif row.location is not None:
            self.navigate.emit(row.location)

    def middle_row(self, row: SidebarRow) -> None:
        if row.location is not None and row.kind != "saved":
            self.open_new_tab.emit(row.location)

    # -- Kontextmenüs
    def show_row_menu(self, row: SidebarRow, position: QPoint) -> None:
        menu = self.row_menu(row)
        if not menu.isEmpty():
            menu.exec(position)

    def row_menu(self, row: SidebarRow) -> QMenu:
        menu = QMenu(self)

        def add(label, callback, icon_name=""):
            action = menu.addAction(icons.icon(icon_name), label) if icon_name else menu.addAction(label)
            action.triggered.connect(lambda _c=False: callback())
            return action

        if row.location is not None and row.kind != "saved":
            add("Öffnen", lambda: self.navigate.emit(row.location), "document-open")
            add("In neuem Tab öffnen", lambda: self.open_new_tab.emit(row.location), "tab-new")
        if row.kind == "trash":
            menu.addSeparator()
            add("Papierkorb leeren …", self.window_ref.empty_trash, "trash-empty")
        elif row.kind == "favorite":
            menu.addSeparator()
            add("Umbenennen …", lambda: self._rename_favorite(row.data), "edit-rename")
            add("Aus Favoriten entfernen", lambda: self.ctx.bookmarks.remove(row.data["path"]), "list-remove")
        elif row.kind == "device":
            device = row.data
            menu.addSeparator()
            if not device.mountpoint:
                add("Einhängen", lambda: self.window_ref.mount_device(device), "media-mount")
                if device.is_external:
                    add("Auswerfen", lambda: self.window_ref.eject_device(device), "media-eject")
            elif not device.is_system:
                if device.is_external:
                    add("Auswerfen", lambda: self.window_ref.eject_device(device), "media-eject")
                add("Aushängen", lambda: self.window_ref.unmount_device(device), "media-eject")
        elif row.kind == "share":
            menu.addSeparator()
            add("Trennen", lambda: self.window_ref.disconnect_share(row.data), "media-eject")
        elif row.kind == "saved":
            add("Verbinden", lambda: self.window_ref.connect_server(row.data["url"]), "network-connect")
            add("Entfernen", lambda: (network.remove_place(row.data["url"]), self.build_network()), "list-remove")
        elif row.kind == "tag":
            menu.addSeparator()
            add("Umbenennen …", lambda: self._rename_tag(row.data), "edit-rename")
            add("Ausblenden", lambda: self._hide_tag(row.data), "view-hidden")
            add("Tag von allen Elementen entfernen …", lambda: self._remove_tag(row.data), "edit-delete")
        return menu

    def show_section_menu(self, key: str, position: QPoint) -> None:
        menu = QMenu(self)
        if key == "tags":
            action = menu.addAction("Ausgeblendete Tags wieder anzeigen")
            action.setEnabled(bool(self.ctx.settings.get("tag_hidden")))
            action.triggered.connect(lambda: self.ctx.settings.set("tag_hidden", []))
        elif key == "network":
            menu.addAction("Aktualisieren").triggered.connect(self.refresh_state)
        if not menu.isEmpty():
            menu.addSeparator()
        self._add_general_actions(menu)
        menu.exec(position)

    def _add_general_actions(self, menu: QMenu) -> None:
        hide = menu.addAction("Systempartitionen ausblenden")
        hide.setCheckable(True)
        hide.setChecked(self.ctx.settings.get("hide_system_partitions"))
        hide.toggled.connect(lambda on: self.ctx.settings.set("hide_system_partitions", on))
        default = [name for name, _title in SECTIONS]
        reset = menu.addAction("Reihenfolge zurücksetzen")
        reset.setEnabled(self.section_order() != default or bool(self.ctx.settings.get("item_order")))
        reset.triggered.connect(lambda: self.reset_order())

    def background_menu(self) -> QMenu:
        """Rechtsklick auf eine freie Stelle der Seitenleiste."""
        menu = QMenu(self)
        self._add_general_actions(menu)
        return menu

    def contextMenuEvent(self, event) -> None:
        self.background_menu().exec(event.globalPos())

    def reset_order(self) -> None:
        self.ctx.settings.set("section_order", [name for name, _title in SECTIONS])
        self.ctx.settings.set("item_order", {})

    def _rename_favorite(self, item: dict) -> None:
        text, ok = QInputDialog.getText(self.window(), "Favorit umbenennen", "Name:", text=item["label"])
        if ok:
            self.ctx.bookmarks.rename(item["path"], text)

    def _rename_tag(self, color: str) -> None:
        labels = self.ctx.settings.get("tag_labels")
        text, ok = QInputDialog.getText(self.window(), "Tag umbenennen", "Name:", text=labels[color])
        if ok and text.strip():
            labels[color] = text.strip()
            self.ctx.settings.set("tag_labels", labels)

    def _hide_tag(self, color: str) -> None:
        self.ctx.settings.set("tag_hidden", self.ctx.settings.get("tag_hidden") + [color])

    def _remove_tag(self, color: str) -> None:
        label = self.ctx.settings.get("tag_labels")[color]
        answer = QMessageBox.question(self.window(), "Tag entfernen",
                                      f"Den Tag „{label}“ von allen Elementen entfernen?",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self.ctx.tags.remove_color(color)

    # -- Drag & Drop
    def drop_zone(self, row: SidebarRow, data: QMimeData, position: QPoint) -> str:
        """Wo würde abgelegt? "" (gar nicht), into, above oder below."""
        upper = position.y() < ROW_HEIGHT / 2
        if data.hasFormat(BOOKMARK_MIME):
            return ("above" if upper else "below") if row.kind == "favorite" else ""
        dropped = clipboard.paths_from_mime(data)
        if not dropped:
            return ""
        if row.kind == "favorite":
            folders = all(os.path.isdir(p) for p in dropped)
            edge = position.y() < ROW_HEIGHT / 4 or position.y() > ROW_HEIGHT * 3 / 4
            if folders and (edge or row.dimmed):
                return "above" if upper else "below"
            return "" if row.dimmed else "into"
        if row.kind in ("trash", "tag"):
            return "into"
        if row.location is not None and row.location.is_file:
            return "into"
        return ""

    def perform_drop(self, row: SidebarRow, mark: str, data: QMimeData, modifiers, position: QPoint) -> None:
        if mark in ("above", "below"):
            target = [item["path"] for item in self.ctx.bookmarks.items].index(row.data["path"])
            target += 1 if mark == "below" else 0
            if data.hasFormat(BOOKMARK_MIME):
                self.ctx.bookmarks.move(os.fsdecode(bytes(data.data(BOOKMARK_MIME))), target)
                return
            for path in clipboard.paths_from_mime(data):
                self.ctx.bookmarks.add(path, index=target)
                target += 1
            return
        dropped = clipboard.paths_from_mime(data)
        if row.kind == "trash":
            self.window_ref.trash_paths(dropped)
        elif row.kind == "tag":
            self.window_ref.set_tag(dropped, row.data, True)
        else:
            self.window_ref.drop_files(dropped, row.location.path, modifiers, data.hasFormat(RIGHT_DRAG_MIME),
                                       position)

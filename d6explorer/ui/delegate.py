"""Zeichnet die Einträge: abgerundete Auswahl, Tag-Punkte, halbtransparent bei "Ausschneiden"."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QPainter, QPainterPath, QPalette, QTextLayout, QTextOption
from PySide6.QtWidgets import QLineEdit, QStyle, QStyledItemDelegate

from ..util.format import display_name
from ..util.fsutil import split_name
from . import icons
from .filemodel import COLUMNS

DOT = 11
DOT_STEP = 7
MAX_DOTS = 3
MORE_GAP = 3
ICON_TEXT_LINES = 2


def more_text(tags: tuple) -> str:
    """"+2" für die nicht mehr gezeichneten Tags, sonst leer."""
    return f"+{len(tags) - MAX_DOTS}" if len(tags) > MAX_DOTS else ""


def dots_width(tags: tuple, metrics) -> int:
    if not tags:
        return 0
    shown = min(len(tags), MAX_DOTS)
    width = DOT + DOT_STEP * (shown - 1)
    if more_text(tags):
        width += MORE_GAP + metrics.horizontalAdvance(more_text(tags))
    return width


def paint_dots(painter: QPainter, x: float, center_y: float, tags: tuple, ring) -> None:
    """Überlappende Farbpunkte wie im Finder, höchstens drei und dann "+n"."""
    shown = tags[:MAX_DOTS]
    for number, color in enumerate(shown):
        icons.draw_dot(painter, QRectF(x + number * DOT_STEP, center_y - DOT / 2, DOT, DOT), color, ring)
    if more_text(tags):
        metrics = painter.fontMetrics()
        baseline = center_y + (metrics.ascent() - metrics.descent()) / 2
        painter.drawText(QPointF(x + DOT + DOT_STEP * (len(shown) - 1) + MORE_GAP, baseline), more_text(tags))


def split_lines(text: str, font, metrics, width: int, last_reserve: int) -> list[str]:
    """Höchstens zwei Zeilen; die zweite wird in der Mitte gekürzt.

    Passt der Name, aber nicht mehr die Tag-Punkte in eine Zeile, ist die zweite
    Zeile leer und nimmt nur die Punkte auf.
    """
    advance = metrics.horizontalAdvance(text)
    if advance <= width - last_reserve:
        return [text]
    if advance <= width:
        return [text, ""]
    layout = QTextLayout(text, font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    layout.beginLayout()
    line = layout.createLine()
    line.setLineWidth(width)
    length = line.textLength()
    layout.endLayout()
    # Qt zählt in UTF-16-Einheiten (Emojis belegen zwei).
    raw = text.encode("utf-16-le", "surrogatepass")
    first = raw[:length * 2].decode("utf-16-le", "replace")
    rest = raw[length * 2:].decode("utf-16-le", "replace")
    if not rest:
        return [metrics.elidedText(first, Qt.TextElideMode.ElideMiddle, width - last_reserve)]
    return [first.rstrip(), metrics.elidedText(rest, Qt.TextElideMode.ElideMiddle, width - last_reserve)]


class ItemDelegate(QStyledItemDelegate):
    rename_requested = Signal(object, str)  # Pfad, neuer Name

    def __init__(self, view, pane, mode: str):
        super().__init__(view)
        self.view = view
        self.pane = pane
        self.mode = mode  # icons | list | details

    # -- Maße
    def sizeHint(self, option, index) -> QSize:
        metrics = option.fontMetrics
        icon = self.view.iconSize().height()
        if self.mode == "icons":
            return self.view.gridSize()
        height = max(icon, metrics.height()) + 12
        if self.mode == "list":
            return self.view.gridSize()
        return QSize(metrics.averageCharWidth() * 14, height)

    def _size_text(self, entry) -> str:
        """Größe für Symbol- und Listenansicht, falls in den Einstellungen gewünscht."""
        if self.mode == "details" or not self.pane.settings.get("sizes_in_all_views"):
            return ""
        row = self.pane.model.row_of(entry.path)
        return self.pane.model.index(row, COLUMNS.index("size")).data() or "" if row >= 0 else ""

    # -- Zeichnen
    def paint(self, painter: QPainter, option, index) -> None:
        entry = index.data(Qt.ItemDataRole.UserRole)
        if entry is None:
            return
        tokens = self.pane.theme.tokens
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        active = self.view.window().isActiveWindow()
        drop = self.view.drop_path == entry.path
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        background = None
        text_color = tokens["fg"]
        muted = tokens["muted"]
        if selected:
            background = tokens["selected" if active else "selected_inactive"]
            if active:
                text_color = muted = tokens["accent_fg"]
        elif drop:
            background = tokens["selected_inactive"]
        elif hovered:
            background = tokens["hover"]
        if background is not None:
            self._paint_background(painter, option, index, background, tokens)

        if entry.path in self.pane.cut_paths:
            painter.setOpacity(0.5)
        elif entry.hidden:
            painter.setOpacity(0.6)
        painter.setFont(option.font)
        ring = tokens["view_bg"]
        if self.mode == "icons":
            self._paint_icon_item(painter, option, entry, text_color, ring)
        else:
            column = COLUMNS[index.column()]
            if column == "name" or self.mode == "list":
                self._paint_row_item(painter, option, entry, text_color, ring)
            elif column == "tags":
                if entry.tags:
                    painter.setPen(muted)
                    paint_dots(painter, option.rect.x() + 8, option.rect.center().y() + 1, entry.tags, ring)
            else:
                painter.setPen(muted)
                rect = option.rect.adjusted(8, 0, -8, 0)
                align = Qt.AlignmentFlag.AlignRight if column == "size" else Qt.AlignmentFlag.AlignLeft
                elide = Qt.TextElideMode.ElideMiddle if column in ("location", "orig_path") \
                    else Qt.TextElideMode.ElideRight
                text = option.fontMetrics.elidedText(index.data() or "", elide, rect.width())
                painter.drawText(rect, int(align | Qt.AlignmentFlag.AlignVCenter), text)
        painter.restore()

    def _paint_background(self, painter, option, index, color, tokens) -> None:
        radius = tokens["radius_small"]
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        if self.mode != "details":
            painter.drawRoundedRect(QRectF(option.rect).adjusted(2, 2, -2, -2), tokens["radius"], tokens["radius"])
            return
        # Zeile über mehrere Spalten: nur die äußeren Ecken runden.
        header = self.view.header()
        visual = header.visualIndex(index.column())
        visible = [header.visualIndex(c) for c in range(header.count()) if not header.isSectionHidden(c)]
        rect = QRectF(option.rect).adjusted(0, 1, 0, -1)
        if visual == min(visible):
            rect.adjust(3, 0, radius if len(visible) > 1 else 0, 0)
        if visual == max(visible):
            rect.adjust(-radius if len(visible) > 1 else 0, 0, -3, 0)
        painter.save()
        painter.setClipRect(option.rect)
        path = QPainterPath()
        if visual in (min(visible), max(visible)):
            path.addRoundedRect(rect, radius, radius)
        else:
            path.addRect(rect)
        painter.drawPath(path)
        painter.restore()

    def _paint_symbol(self, painter, entry, rect: QRect) -> None:
        pixmap = self.pane.thumbnail(entry, max(rect.width(), rect.height()))
        if pixmap is not None:
            size = pixmap.size().scaled(rect.size(), Qt.AspectRatioMode.KeepAspectRatio)
            if size.width() > pixmap.width():
                size = pixmap.size()  # kleine Bilder nicht hochskalieren
            target = QRect(0, 0, size.width(), size.height())
            target.moveCenter(rect.center())
            painter.drawPixmap(target, pixmap)
        else:
            self.pane.icon_for(entry).paint(painter, rect)
        if entry.is_symlink:
            side = max(8, rect.width() // 3)
            icons.icon("emblem-symbolic-link").paint(
                painter, QRect(rect.right() - side + 2, rect.bottom() - side + 2, side, side))

    def _paint_icon_item(self, painter, option, entry, text_color, ring) -> None:
        size = self.view.iconSize().height()
        rect = option.rect
        symbol = QRect(rect.x() + (rect.width() - size) // 2, rect.y() + 8, size, size)
        self._paint_symbol(painter, entry, symbol)
        metrics = option.fontMetrics
        width = rect.width() - 12
        reserve = dots_width(entry.tags, metrics) + 5 if entry.tags else 0
        lines = split_lines(display_name(entry.name), option.font, metrics, width, reserve)
        painter.setPen(text_color)
        top = symbol.bottom() + 5
        for number, line in enumerate(lines):
            advance = metrics.horizontalAdvance(line)
            extra = reserve if number == len(lines) - 1 else 0
            gap = 5 if line else 0
            if extra and not line:
                extra = dots_width(entry.tags, metrics)
            x = rect.x() + (rect.width() - advance - extra) / 2
            y = top + number * metrics.height()
            painter.drawText(QPointF(x, y + metrics.ascent()), line)
            if extra:
                paint_dots(painter, x + advance + gap, y + metrics.height() / 2, entry.tags, ring)
        size_text = self._size_text(entry)
        if size_text:
            used = sum(1 for number, line in enumerate(lines)
                       if line or (entry.tags and number == len(lines) - 1))
            painter.setPen(self._size_color(option, text_color))
            painter.drawText(QRect(rect.x(), top + used * metrics.height(), rect.width(), metrics.height()),
                             int(Qt.AlignmentFlag.AlignCenter), size_text)

    def _size_color(self, option, text_color):
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        return text_color if selected else self.pane.theme.tokens["muted"]

    def _paint_row_item(self, painter, option, entry, text_color, ring) -> None:
        size = self.view.iconSize().height()
        rect = option.rect
        symbol = QRect(rect.x() + 9, rect.y() + (rect.height() - size) // 2, size, size)
        self._paint_symbol(painter, entry, symbol)
        metrics = option.fontMetrics
        left = symbol.right() + 9
        # In "Details" stehen die Punkte nur in der Tags-Spalte, falls diese sichtbar ist.
        tags = () if self.mode == "details" and not self.view.header().isSectionHidden(
            COLUMNS.index("tags")) else entry.tags
        reserve = dots_width(tags, metrics) + 8 if tags else 0
        size_text = self._size_text(entry)
        size_width = metrics.horizontalAdvance(size_text) + 12 if size_text else 0
        available = max(10, rect.right() - 8 - left - reserve - size_width)
        text = metrics.elidedText(display_name(entry.name), Qt.TextElideMode.ElideMiddle, available)
        painter.setPen(text_color)
        painter.drawText(QRect(left, rect.y(), available + 2, rect.height()),
                         int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), text)
        if tags:
            paint_dots(painter, left + metrics.horizontalAdvance(text) + 8, rect.center().y() + 1, tags, ring)
        if size_text:
            painter.setPen(self._size_color(option, text_color))
            painter.drawText(QRect(rect.right() - 8 - size_width, rect.y(), size_width, rect.height()),
                             int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), size_text)

    # -- Umbenennen direkt in der Ansicht
    def createEditor(self, parent, option, index):
        editor = QLineEdit(parent)
        editor.setFrame(True)
        palette = editor.palette()
        palette.setColor(QPalette.ColorRole.Base, self.pane.theme.tokens["view_bg"])
        editor.setPalette(palette)
        if self.mode == "icons":
            editor.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        return editor

    def setEditorData(self, editor, index) -> None:
        entry = index.data(Qt.ItemDataRole.UserRole)
        if entry is None or editor.property("path"):
            return  # spätere Aktualisierungen dürfen die Eingabe nicht überschreiben
        name = display_name(entry.name)
        editor.setProperty("path", entry.path)
        editor.setProperty("original", name)
        editor.setText(name)
        stem = name if entry.is_dir else split_name(name)[0]
        QTimer.singleShot(0, editor, lambda: editor.setSelection(0, len(stem)))

    def setModelData(self, editor, model, index) -> None:
        text = editor.text()
        path = editor.property("path")
        if path and text and text != editor.property("original"):
            self.rename_requested.emit(path, text)

    def updateEditorGeometry(self, editor, option, index) -> None:
        size = self.view.iconSize().height()
        height = option.fontMetrics.height() + 8
        rect = option.rect
        if self.mode == "icons":
            editor.setGeometry(rect.x() + 2, rect.y() + size + 11, rect.width() - 4, height)
        else:
            left = rect.x() + size + 14
            editor.setGeometry(left, rect.y() + (rect.height() - height) // 2, rect.right() - left - 4, height)

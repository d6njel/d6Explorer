"""Schnellansicht (Leertaste): Bilder, Text/Code, PDF-Seite oder Metadaten."""
from __future__ import annotations

import os
import re

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QImage, QImageReader, QMovie, QPainter, QPixmap,
                           QSyntaxHighlighter, QTextCharFormat)
from PySide6.QtWidgets import QDialog, QFrame, QLabel, QPlainTextEdit, QStackedWidget, QVBoxLayout

from ..core import mime
from ..core.fileentry import FileEntry
from ..util.format import display_name, format_datetime, format_size
from . import icons
from ..core import background

TEXT_LIMIT = 2_000_000
CODE_EXTENSIONS = {"py", "js", "ts", "c", "cpp", "h", "sh", "json", "xml", "html", "css", "md", "ini", "toml",
                   "yaml", "yml"}
KEYWORDS = {
    "py": "and as assert async await break class continue def del elif else except finally for from global if "
          "import in is lambda nonlocal not or pass raise return try while with yield None True False",
    "js": "break case catch class const continue default delete do else export extends finally for function if "
          "import in instanceof let new return switch this throw try typeof var void while with yield async await "
          "null true false undefined interface type",
    "c": "auto break case char const continue default do double else enum extern float for goto if int long "
         "register return short signed sizeof static struct switch typedef union unsigned void volatile while "
         "class namespace template public private protected virtual new delete bool true false",
    "sh": "if then else elif fi for while do done case esac function in return local export set",
    "data": "true false null yes no",
}
FAMILY = {"py": "py", "js": "js", "ts": "js", "c": "c", "cpp": "c", "h": "c", "sh": "sh", "json": "data",
          "yaml": "data", "yml": "data", "toml": "data", "ini": "data"}
COMMENTS = {"py": "#", "sh": "#", "data": "#", "js": "//", "c": "//"}


class Highlighter(QSyntaxHighlighter):
    """Einfache Hervorhebung von Kommentaren, Zeichenketten und Schlüsselwörtern."""

    def __init__(self, document, extension: str, dark: bool):
        super().__init__(document)
        family = FAMILY.get(extension, "")
        self.rules: list[tuple[re.Pattern, QTextCharFormat]] = []

        def style(light: str, darker: str, bold: bool = False) -> QTextCharFormat:
            result = QTextCharFormat()
            result.setForeground(QColor(darker if dark else light))
            if bold:
                result.setFontWeight(QFont.Weight.Bold)
            return result

        if family:
            words = "|".join(KEYWORDS[family].split())
            self.rules.append((re.compile(rf"\b(?:{words})\b"), style("#1f4fa8", "#7fb2ff", True)))
        if extension in ("xml", "html", "md"):
            self.rules.append((re.compile(r"</?[\w:-]+|/?>|^#{1,6} .*$"), style("#1f4fa8", "#7fb2ff", True)))
        self.rules.append((re.compile(r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'"), style("#0a7a3d", "#7fd99a")))
        comment = COMMENTS.get(family)
        if comment:
            pattern = rf"(?<![\"'\w:]){re.escape(comment)}.*$"
            self.rules.append((re.compile(pattern), style("#777777", "#9a9a9a")))
        if extension in ("xml", "html"):
            self.rules.append((re.compile(r"<!--.*?-->"), style("#777777", "#9a9a9a")))

    def highlightBlock(self, text: str) -> None:
        if len(text) > 5000:
            return
        for pattern, form in self.rules:
            for match in pattern.finditer(text):
                self.setFormat(match.start(), match.end() - match.start(), form)


def load_content(path: str, target: QSize) -> dict:
    """Läuft im Thread: liefert {kind, ...} mit QImage statt QPixmap."""
    entry = FileEntry.from_path(path)
    name = mime.mime_for(path, entry.is_dir, content=True)
    extension = os.path.splitext(path)[1].lower().lstrip(".")
    category = mime.category(name)
    base = {"entry": entry, "mime": name, "kind": "info"}
    if entry.is_dir or entry.broken or not os.path.isfile(path):
        return base
    if name in ("image/gif", "image/apng"):
        return {**base, "kind": "movie"}
    if category == "image":
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        original = reader.size()
        # Zu große Bilder verkleinern, Vektorgrafiken immer auf Fenstergröße bringen.
        if original.isValid() and (original.width() > target.width() or original.height() > target.height()
                                   or extension in ("svg", "svgz")):
            reader.setScaledSize(original.scaled(target, Qt.AspectRatioMode.KeepAspectRatio))
        image = reader.read()
        return base if image.isNull() else {**base, "kind": "image", "image": image}
    if name == "application/pdf":
        image = _pdf_page(path, target)
        return base if image is None else {**base, "kind": "image", "image": image}
    if category in ("text", "code") or extension in CODE_EXTENSIONS or name.startswith("text/"):
        if entry.size <= TEXT_LIMIT:
            with open(path, "rb") as handle:
                raw = handle.read(TEXT_LIMIT)
            if b"\0" not in raw[:4096]:
                return {**base, "kind": "text", "text": raw.decode("utf-8", "replace"), "extension": extension}
    return base


def _pdf_page(path: str, target: QSize) -> QImage | None:
    try:
        from PySide6.QtPdf import QPdfDocument
    except ImportError:
        return None
    document = QPdfDocument(None)
    document.load(path)
    if document.pageCount() < 1:
        return None
    size = document.pagePointSize(0).toSize().scaled(target, Qt.AspectRatioMode.KeepAspectRatio)
    page = document.render(0, size)
    document.close()
    if page.isNull():
        return None
    # Durchsichtige Seiten auf Weiß legen.
    image = QImage(page.size(), QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    painter = QPainter(image)
    painter.drawImage(0, 0, page)
    painter.end()
    return image


class QuickPreview(QDialog):
    def __init__(self, ctx, parent):
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.ctx = ctx
        self.pane = None
        self.path = ""
        self.kind = ""
        self._request = 0
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)

        frame = QFrame()
        frame.setObjectName("PreviewFrame")
        self.title = QLabel()
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        font = self.title.font()
        font.setBold(True)
        self.title.setFont(font)
        self.stack = QStackedWidget()
        self.picture = QLabel()
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.picture.setMinimumSize(1, 1)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.text.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.text.installEventFilter(self)
        self.info = QLabel()
        self.info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.info.setTextFormat(Qt.TextFormat.PlainText)
        for widget in (self.picture, self.text, self.info):
            self.stack.addWidget(widget)
        self.meta = QLabel()
        self.meta.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.meta.setEnabled(False)
        inner = QVBoxLayout(frame)
        inner.addWidget(self.title)
        inner.addWidget(self.stack, 1)
        inner.addWidget(self.meta)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(frame)
        self._highlighter = None

    def show_for(self, pane) -> bool:
        rows = pane.selected_rows()
        if not rows:
            return False
        self.pane = pane
        window = pane.window()
        size = QSize(int(window.width() * 0.75), int(window.height() * 0.8))
        self.resize(size.expandedTo(QSize(520, 400)))
        corner = window.mapToGlobal(window.rect().center())
        self.move(corner.x() - self.width() // 2, corner.y() - self.height() // 2)
        self.load(pane.selected_paths()[0])
        self.show()
        self.setFocus()
        return True

    def load(self, path: str) -> None:
        self._request += 1
        request = self._request
        self.path = path
        self.kind = ""
        self.title.setText(display_name(os.path.basename(path)))
        self.meta.setText("")
        self.info.setText("Wird geladen …")
        self.stack.setCurrentWidget(self.info)
        self.picture.setMovie(None)
        target = QSize(self.width() - 40, self.height() - 100)

        def done(content, error):
            if request != self._request:
                return
            if error is not None or content is None:
                self.kind = "error"
                self.info.setText("Vorschau nicht möglich")
                return
            self._show(content, target)

        background.run(lambda: load_content(path, target), done)

    def _show(self, content: dict, target: QSize) -> None:
        entry, name = content["entry"], content["mime"]
        self.kind = content["kind"]
        size = "" if entry.is_dir else f" · {format_size(entry.size)}"
        self.meta.setText(f"{mime.comment(name)}{size} · {format_datetime(entry.mtime)}")
        if self.kind == "image":
            self.picture.setPixmap(QPixmap.fromImage(content["image"]))
            self.stack.setCurrentWidget(self.picture)
        elif self.kind == "movie":
            movie = QMovie(self.path, parent=self)
            reader = QImageReader(self.path)
            original = reader.size()
            if original.isValid() and (original.width() > target.width() or original.height() > target.height()):
                movie.setScaledSize(original.scaled(target, Qt.AspectRatioMode.KeepAspectRatio))
            self.picture.setMovie(movie)
            movie.start()
            self.stack.setCurrentWidget(self.picture)
        elif self.kind == "text":
            if self._highlighter is not None:
                self._highlighter.setDocument(None)
                self._highlighter = None
            self.text.setPlainText(content["text"])
            if content["extension"] in CODE_EXTENSIONS and len(content["text"]) < 300_000:
                self._highlighter = Highlighter(self.text.document(), content["extension"],
                                                self.ctx.theme.tokens["is_dark"])
            self.stack.setCurrentWidget(self.text)
        else:
            icon_name = mime.icon_name(entry)
            pixmap = icons.icon(icon_name, "folder" if entry.is_dir else "text-x-generic").pixmap(QSize(128, 128))
            self.info.setPixmap(pixmap)
            self.stack.setCurrentWidget(self.info)

    def step(self, delta: int) -> None:
        pane = self.pane
        if pane is None:
            return
        row = pane.model.row_of(self.path)
        target = min(pane.model.rowCount() - 1, max(0, row + delta))
        if row >= 0 and target != row:
            pane.select_rows([target])
            pane.view.scrollTo(pane.model.index(target, 0))
            self.load(pane.model.entry(target).path)

    def _handle_key(self, key) -> bool:
        if key in (Qt.Key.Key_Space, Qt.Key.Key_Escape):
            self.close()
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Up):
            self.step(-1)
        elif key in (Qt.Key.Key_Right, Qt.Key.Key_Down):
            self.step(1)
        else:
            return False
        return True

    def keyPressEvent(self, event) -> None:
        if not self._handle_key(event.key()):
            super().keyPressEvent(event)

    def eventFilter(self, watched, event) -> bool:
        if watched is self.text and event.type() == QEvent.Type.KeyPress and self._handle_key(event.key()):
            return True
        return super().eventFilter(watched, event)

    def closeEvent(self, event) -> None:
        self._request += 1
        self.picture.setMovie(None)
        super().closeEvent(event)

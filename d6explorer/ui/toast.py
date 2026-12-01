"""Kurze Einblendung unten in der Ansicht."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton


class Toast(QFrame):
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("Toast")
        self._callback = None
        self.label = QLabel()
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.button = QPushButton()
        self.button.clicked.connect(self._clicked)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 8, 10, 8)
        layout.addWidget(self.label)
        layout.addWidget(self.button)
        self._timer = QTimer(self, singleShot=True)
        self._timer.timeout.connect(self.hide)
        self.hide()

    def show_message(self, text: str, action: str = "", callback=None, milliseconds: int = 6000) -> None:
        width = max(200, self.parentWidget().width() - 200)
        self.label.setText(self.label.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, width))
        self.label.setToolTip(text)
        self._callback = callback
        self.button.setText(action)
        self.button.setVisible(bool(action))
        self.adjustSize()
        self.reposition()
        self.show()
        self.raise_()
        self._timer.start(milliseconds)

    def reposition(self) -> None:
        parent = self.parentWidget()
        self.move(max(0, (parent.width() - self.width()) // 2), max(0, parent.height() - self.height() - 14))

    def _clicked(self) -> None:
        self.hide()
        if self._callback:
            self._callback()

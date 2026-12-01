"""Flache Kopfleiste: Zurück/Vor, Pfad, Suche, Ansicht, Vorgänge, Menü."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QMenu, QToolButton, QWidget

from . import icons
from .jobspanel import JobsButton
from .pathbar import PathBar

HEIGHT = 46


class HeaderBar(QWidget):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.setObjectName("HeaderBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFixedHeight(HEIGHT)
        self._icons: list[tuple[QToolButton, str]] = []
        self.back = self._button("go-previous", "Zurück (Alt+Links)")
        self.forward = self._button("go-next", "Vorwärts (Alt+Rechts)")
        self.back_menu = QMenu(self)
        self.back.setMenu(self.back_menu)
        self.back.setPopupMode(QToolButton.ToolButtonPopupMode.DelayedPopup)
        self.back.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.back.customContextMenuRequested.connect(lambda _pos: self.back.showMenu())
        self.path_bar = PathBar(ctx)
        self.search = self._button("edit-find", "Suchen (Strg+F)")
        self.search.setCheckable(True)
        self.view = self._button("view-list-icons", "Ansicht und Sortierung")
        self.view.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.view_menu = QMenu(self)
        self.view.setMenu(self.view_menu)
        self.jobs = JobsButton(ctx)
        self.menu_button = self._button("application-menu", "Menü")
        self.menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu = QMenu(self)
        self.menu_button.setMenu(self.menu)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.setSpacing(4)
        layout.addWidget(self.back)
        layout.addWidget(self.forward)
        layout.addSpacing(8)
        layout.addWidget(self.path_bar, 1)
        layout.addSpacing(8)
        for widget in (self.search, self.view, self.jobs, self.menu_button):
            layout.addWidget(widget)
        ctx.theme.theme_changed.connect(self.refresh_icons)

    def _button(self, icon_name: str, tooltip: str) -> QToolButton:
        button = QToolButton(self)
        button.setIcon(icons.icon(icon_name))
        button.setIconSize(QSize(18, 18))
        button.setToolTip(tooltip)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._icons.append((button, icon_name))
        return button

    def refresh_icons(self) -> None:
        for button, name in self._icons:
            button.setIcon(icons.icon(name))

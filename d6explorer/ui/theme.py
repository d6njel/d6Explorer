"""Farbschema: System (KDE, live), Hell oder Dunkel, mit wählbarer Akzentfarbe."""
from __future__ import annotations

import configparser

from PySide6.QtCore import QEvent, QFileSystemWatcher, QObject, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QWidget

from .. import paths
from . import icons

FALLBACK_ACCENT = "#3DAEE9"

PALETTES = {
    "light": {"Window": "#EFF0F1", "Base": "#FFFFFF", "AlternateBase": "#F7F7F7", "Text": "#232629",
              "WindowText": "#232629", "ButtonText": "#232629", "Button": "#FCFCFC", "Mid": "#BDC3C7",
              "PlaceholderText": "#7F8C8D", "ToolTipBase": "#F7F7F7", "ToolTipText": "#232629",
              "Light": "#FFFFFF", "Midlight": "#F6F7F7", "Dark": "#888E93", "Shadow": "#474A4C"},
    "dark": {"Window": "#202326", "Base": "#141618", "AlternateBase": "#1D1F22", "Text": "#FCFCFC",
             "WindowText": "#FCFCFC", "ButtonText": "#FCFCFC", "Button": "#292C30", "Mid": "#4D5357",
             "PlaceholderText": "#A1A9B1", "ToolTipBase": "#292C30", "ToolTipText": "#FCFCFC",
             "Light": "#40464C", "Midlight": "#33383C", "Dark": "#101214", "Shadow": "#0B0C0D"},
}


def _kdeglobals() -> configparser.ConfigParser:
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read(paths.xdg_config_home() / "kdeglobals", encoding="utf-8")
    except (OSError, configparser.Error, UnicodeDecodeError):
        pass
    return parser


def read_kde_accent() -> str:
    parser = _kdeglobals()
    for section, key in (("General", "AccentColor"), ("Colors:Selection", "BackgroundNormal")):
        value = parser.get(section, key, fallback="")
        try:
            red, green, blue = (int(part) for part in value.split(",")[:3])
        except ValueError:
            continue
        color = QColor(red, green, blue)
        if color.isValid():
            return color.name()
    return FALLBACK_ACCENT


def luminance(color: QColor) -> float:
    def channel(value: float) -> float:
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

    return (0.2126 * channel(color.redF()) + 0.7152 * channel(color.greenF()) + 0.0722 * channel(color.blueF()))


def contrast_color(background: QColor) -> QColor:
    return QColor("#000000") if luminance(background) > 0.5 else QColor("#FFFFFF")


def mix(base: QColor, other: QColor, amount: float) -> QColor:
    return QColor.fromRgbF(base.redF() + (other.redF() - base.redF()) * amount,
                           base.greenF() + (other.greenF() - base.greenF()) * amount,
                           base.blueF() + (other.blueF() - base.blueF()) * amount)


def with_alpha(color: QColor, alpha: float) -> QColor:
    result = QColor(color)
    result.setAlphaF(alpha)
    return result


def css(color: QColor) -> str:
    return f"rgba({color.red()}, {color.green()}, {color.blue()}, {color.alpha()})"


def tokens(palette: QPalette) -> dict:
    """Aus der Palette abgeleitete Gestaltungswerte."""
    role = QPalette.ColorRole
    window = palette.color(role.Window)
    base = palette.color(role.Base)
    text = palette.color(role.Text)
    accent = palette.color(role.Highlight)
    return {
        "bg": window, "sidebar_bg": mix(window, text, 0.04), "view_bg": base, "fg": text,
        "muted": mix(base, text, 0.6), "accent": accent, "accent_fg": palette.color(role.HighlightedText),
        "hover": with_alpha(text, 0.07), "selected": accent, "selected_inactive": mix(base, accent, 0.22),
        "border": with_alpha(text, 0.12), "card": mix(base, text, 0.05), "radius": 8, "radius_small": 6,
        "warn": QColor("#F67400"), "danger": QColor("#DA4453"), "is_dark": window.lightness() < 128,
    }


def build_stylesheet(t: dict) -> str:
    """Nur eigene Objekte (objectName), der Rest bleibt Breeze."""
    c = {key: css(value) for key, value in t.items() if isinstance(value, QColor)}
    r, small = t["radius"], t["radius_small"]
    return f"""
QWidget#HeaderBar {{ background: {c['bg']}; border-bottom: 1px solid {c['border']}; }}
QWidget#HeaderBar QToolButton {{ border: none; border-radius: {small}px; padding: 5px; color: {c['fg']}; }}
QWidget#HeaderBar QToolButton:hover {{ background: {c['hover']}; }}
QWidget#HeaderBar QToolButton:pressed, QWidget#HeaderBar QToolButton:checked {{ background: {c['border']}; }}
QWidget#HeaderBar QToolButton::menu-indicator {{ image: none; width: 0; }}
QWidget#PathBar {{ background: {c['card']}; border-radius: {r}px; }}
QWidget#PathBar QToolButton#Crumb {{ border: none; border-radius: {small}px; padding: 3px 7px; color: {c['muted']}; }}
QWidget#PathBar QToolButton#Crumb:hover {{ background: {c['hover']}; color: {c['fg']}; }}
QWidget#PathBar QToolButton#Crumb[current="true"] {{ color: {c['fg']}; font-weight: bold; }}
QWidget#PathBar QToolButton#Crumb[drop="true"] {{ background: {c['accent']}; color: {c['accent_fg']}; }}
QWidget#PathBar QLabel#CrumbSeparator {{ color: {c['muted']}; }}
QWidget#PathBar QLineEdit {{ background: {c['view_bg']}; color: {c['fg']}; border: 2px solid {c['accent']};
    border-radius: {small}px; padding: 2px 6px; }}
QWidget#Sidebar, QScrollArea#SidebarScroll {{ background: {c['sidebar_bg']}; border: none; }}
QToolButton#SidebarHeader {{ border: none; color: {c['muted']}; font-weight: bold; padding: 5px 8px 1px 8px;
    text-align: left; }}
QSplitter#MainSplitter::handle {{ background: {c['border']}; }}
QScrollArea#SidebarScroll QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; border: none; }}
QScrollArea#SidebarScroll QScrollBar::handle:vertical {{ background: {c['border']}; border-radius: 4px;
    min-height: 30px; }}
QScrollArea#SidebarScroll QScrollBar::add-line:vertical, QScrollArea#SidebarScroll QScrollBar::sub-line:vertical,
QScrollArea#SidebarScroll QScrollBar::add-page:vertical, QScrollArea#SidebarScroll QScrollBar::sub-page:vertical
    {{ height: 0; background: transparent; }}
QFrame#ActiveMarker {{ background: transparent; }}
QFrame#ActiveMarker[active="true"] {{ background: {c['accent']}; }}
QWidget#StatusBar {{ background: {c['bg']}; border-top: 1px solid {c['border']}; }}
QWidget#StatusBar QLabel {{ color: {c['muted']}; }}
QWidget#SearchBar, QWidget#TrashBar, QWidget#FilterBar {{ background: {c['view_bg']};
    border-bottom: 1px solid {c['border']}; }}
QWidget#SearchBar QLineEdit, QWidget#FilterBar QLineEdit {{ background: {c['card']}; color: {c['fg']};
    border: 1px solid {c['border']}; border-radius: {small}px; padding: 4px 6px; }}
QWidget#SearchBar QLineEdit:focus, QWidget#FilterBar QLineEdit:focus {{ border: 1px solid {c['accent']}; }}
QWidget#SearchBar QLabel#SearchStatus {{ color: {c['muted']}; }}
QWidget#SearchBar QLabel#SearchError {{ color: {c['danger']}; }}
QToolButton#Chip {{ border: 1px solid {c['border']}; border-radius: 11px; padding: 3px 12px; color: {c['fg']}; }}
QToolButton#Chip:hover {{ background: {c['hover']}; }}
QToolButton#Chip[active="true"] {{ background: {c['accent']}; color: {c['accent_fg']}; border-color: {c['accent']}; }}
QToolButton#Chip::menu-indicator {{ image: none; width: 0; }}
QAbstractItemView#FileView {{ background: {c['view_bg']}; border: none; outline: 0; }}
QFrame#JobsPopover {{ background: {c['bg']}; border: 1px solid {c['border']}; border-radius: {r}px; }}
QFrame#Toast {{ background: {css(mix(t['view_bg'], t['fg'], 0.88))}; border-radius: {r}px; }}
QFrame#Toast QLabel {{ color: {c['view_bg']}; }}
QFrame#Toast QPushButton {{ color: {c['view_bg']}; background: transparent; border: 1px solid {c['muted']};
    border-radius: {small}px; padding: 3px 10px; }}
QWidget#Placeholder QLabel {{ color: {c['muted']}; }}
QFrame#PreviewFrame {{ background: {c['bg']}; border: 1px solid {c['border']}; border-radius: {r}px; }}
"""


class _PaletteWatcher(QWidget):
    """Unsichtbar; Qt schickt jedem Widget ApplicationPaletteChange."""

    def __init__(self, callback):
        super().__init__()
        self.callback = callback

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.ApplicationPaletteChange:
            self.callback()
        return super().event(event)


class ThemeManager(QObject):
    theme_changed = Signal()

    def __init__(self, app, settings, parent: QObject | None = None):
        super().__init__(parent)
        self.app = app
        self.settings = settings
        self.tokens = tokens(app.palette())
        self._applying = False
        self._palette: QPalette | None = None  # selbst gesetzte Palette
        self._system_icons = icons.init_theme()
        self._timer = QTimer(self, singleShot=True, interval=300)
        self._timer.timeout.connect(self.apply)
        self._watcher = QFileSystemWatcher(self)
        self._watcher.fileChanged.connect(self._config_changed)
        self._watcher.directoryChanged.connect(self._config_changed)
        self._watch()
        settings.changed.connect(self._setting_changed)
        self._palette_watcher = _PaletteWatcher(self._palette_changed)
        hints = QGuiApplication.styleHints()
        if hasattr(hints, "colorSchemeChanged"):
            hints.colorSchemeChanged.connect(self._schedule)

    def _watch(self) -> None:
        config = paths.xdg_config_home()
        wanted = [str(p) for p in (config, config / "kdeglobals") if p.exists()]
        missing = [p for p in wanted if p not in self._watcher.files() + self._watcher.directories()]
        if missing:
            self._watcher.addPaths(missing)

    def _config_changed(self, *_args) -> None:
        # KDE ersetzt die Datei atomar, deshalb die Überwachung erneuern.
        self._watch()
        if self.settings.get("theme_mode") == "system" or self.settings.get("accent") == "system":
            self._schedule()

    def _schedule(self, *_args) -> None:
        if not self._applying:
            self._timer.start()

    def _setting_changed(self, key: str) -> None:
        if key in ("theme_mode", "accent"):
            self.apply()

    def _palette_changed(self) -> None:
        if self._applying:
            return
        role = QPalette.ColorRole.Window
        # Im manuellen Modus nur reagieren, wenn das Plattformtheme die Palette überschrieben hat.
        if self._palette is None or self.app.palette().color(role) != self._palette.color(role):
            self._schedule()

    def stop(self) -> None:
        self._timer.stop()
        self._palette_watcher.callback = lambda: None

    def _accent(self) -> QColor | None:
        value = self.settings.get("accent")
        if value != "system":
            color = QColor(value)
            if color.isValid():
                return color
        return None

    @staticmethod
    def _set_accent(palette: QPalette, accent: QColor) -> None:
        roles = [QPalette.ColorRole.Highlight]
        if hasattr(QPalette.ColorRole, "Accent"):
            roles.append(QPalette.ColorRole.Accent)
        for role in roles:
            palette.setColor(role, accent)
        palette.setColor(QPalette.ColorRole.HighlightedText, contrast_color(accent))
        palette.setColor(QPalette.ColorRole.Link, accent)

    def _manual_palette(self, mode: str) -> QPalette:
        palette = QPalette()
        for name, value in PALETTES[mode].items():
            palette.setColor(getattr(QPalette.ColorRole, name), QColor(value))
        disabled = QPalette.ColorGroup.Disabled
        for name in ("Text", "WindowText", "ButtonText"):
            palette.setColor(disabled, getattr(QPalette.ColorRole, name), QColor(PALETTES[mode]["PlaceholderText"]))
        self._set_accent(palette, self._accent() or QColor(read_kde_accent()))
        return palette

    def apply(self) -> None:
        if self._applying:
            return
        self._applying = True
        try:
            mode = self.settings.get("theme_mode")
            if mode in PALETTES:
                self._palette = self._manual_palette(mode)
                self.app.setPalette(self._palette)
                icons.set_theme("breeze-dark" if mode == "dark" else "breeze", self._system_icons)
            else:
                self._palette = None
                self.app.setPalette(QPalette())  # zurück zur Palette des Plattformthemes
                accent = self._accent()
                if accent is not None:
                    palette = QPalette(self.app.palette())
                    self._set_accent(palette, accent)
                    self._palette = palette
                    self.app.setPalette(palette)
                dark = self.app.palette().color(QPalette.ColorRole.Window).lightness() < 128
                icons.set_theme(self._system_icons or ("breeze-dark" if dark else "breeze"), self._system_icons)
            self.tokens = tokens(self.app.palette())
            self.app.setStyleSheet(build_stylesheet(self.tokens))
        finally:
            self._applying = False
        self.theme_changed.emit()

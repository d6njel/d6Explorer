"""Icon-Suche mit Ausweichnamen und gezeichnete Tag-Punkte."""
from __future__ import annotations

import configparser
import logging
import os
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap

from .. import paths
from ..core.tags import COLORS
from ..util import proc

log = logging.getLogger(__name__)

_cache: dict[str, QIcon] = {}

FALLBACKS = {
    "user-trash-full": ("user-trash",),
    "folder-publicshare": ("folder",),
    "folder-templates": ("folder",),
    "folder-remote": ("folder-network", "folder"),
    "network-server": ("network-workgroup", "folder-remote"),
    "application-menu": ("open-menu", "view-more"),
    "document-open-recent": ("appointment-recurring", "document-open"),
    "drive-removable-media-usb": ("drive-removable-media", "drive-harddisk"),
    "media-optical": ("drive-optical", "drive-harddisk"),
    "view-list-icons": ("view-grid", "view-list-details"),
    "view-list-compact": ("view-list-text", "view-list-details"),
    "emblem-symbolic-link": ("emblem-link",),
}


# Ein Thema ist nur brauchbar, wenn es diese Icons auch farbig mitbringt (nicht nur -symbolic).
REQUIRED = ("folder", "edit-copy", "drive-harddisk")
_fallback_set = ""


def theme_exists(name: str) -> bool:
    return bool(name) and any(os.path.isfile(os.path.join(base, name, "index.theme"))
                              for base in QIcon.themeSearchPaths() if not base.startswith(":"))


def _usable(name: str) -> bool:
    QIcon.setThemeName(name)
    return all(QIcon.hasThemeIcon(icon_name) for icon_name in REQUIRED)


def _system_theme_candidates():
    """Name laut Qt, laut KDE-Einstellungen und laut GNOME-Einstellungen."""
    yield QIcon.themeName()
    for folder in (paths.xdg_config_home(), Path("/etc/xdg")):
        parser = configparser.ConfigParser(interpolation=None, strict=False)
        try:
            parser.read(folder / "kdeglobals", encoding="utf-8")
        except (configparser.Error, UnicodeDecodeError, OSError):
            continue
        yield parser.get("Icons", "Theme", fallback="")
    tool = proc.which("gsettings")
    if tool:
        try:
            result = proc.run([tool, "get", "org.gnome.desktop.interface", "icon-theme"], timeout=3)
            if result.returncode == 0:
                yield result.stdout.strip().strip("'")
        except (OSError, proc.subprocess.TimeoutExpired):
            pass


def init_theme() -> str:
    """Setzt ein Icon-Thema; liefert den Namen des System-Themas oder "", falls keines taugt."""
    global _fallback_set
    # Ohne KDE-Plattformtheme kennt Qt die System-Ordner nicht.
    search = QIcon.themeSearchPaths()
    wanted = [paths.xdg_data_home() / "icons"] + [base / "icons" for base in paths.xdg_data_dirs()]
    # Mitgelieferte Icons der AppImage ans Ende: die des Systems haben Vorrang.
    if os.environ.get("APPDIR"):
        wanted.append(Path(os.environ["APPDIR"]) / "usr" / "share" / "icons")
    missing = [str(p) for p in wanted if p.is_dir() and str(p) not in search]
    if missing:
        QIcon.setThemeSearchPaths(search + missing)
    if _fallback_set and QIcon.themeName() == _fallback_set:
        return ""  # zweiter Aufruf: das ist unser eigener Ersatz, nicht das System-Thema
    previous = QIcon.themeName()
    for name in _system_theme_candidates():
        if name and name != "hicolor" and _usable(name):
            return name
    _fallback_set = "breeze" if theme_exists("breeze") else "hicolor"
    log.info("Icon-Thema „%s“ unbrauchbar, verwende %s", previous, _fallback_set)
    QIcon.setThemeName(_fallback_set)
    return ""


def set_theme(name: str, original: str) -> None:
    """Schaltet nur auf Themen um, die es gibt."""
    target = next((n for n in (name, original, "breeze") if theme_exists(n)), original or "hicolor")
    if QIcon.themeName() != target:
        QIcon.setThemeName(target)
    if not QIcon.hasThemeIcon("folder") and original:
        QIcon.setThemeName(original)
    _cache.clear()


def icon(name: str, *fallbacks: str) -> QIcon:
    key = "|".join((name, *fallbacks))
    found = _cache.get(key)
    if found is not None:
        return found
    result = QIcon()
    for candidate in (name, *fallbacks, *FALLBACKS.get(name, ())):
        if candidate.startswith("/"):
            result = QIcon(candidate)
        else:
            result = QIcon.fromTheme(candidate)
        if not result.isNull():
            break
    if result.isNull():
        result = QIcon.fromTheme("folder" if name.startswith("folder") else "text-x-generic")
    _cache[key] = result
    return result


def draw_dot(painter: QPainter, rect: QRectF, color: str, ring: QColor | None = None) -> None:
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(ring, 1.2) if ring is not None else Qt.PenStyle.NoPen)
    painter.setBrush(QColor(COLORS.get(color, color)))
    painter.drawEllipse(rect)
    painter.restore()


def tag_dot(color: str, size: int = 16, checked: bool = False) -> QPixmap:
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    margin = size * 0.14
    draw_dot(painter, QRectF(margin, margin, size - 2 * margin, size - 2 * margin), color)
    if checked:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor("#000000" if color == "yellow" else "#FFFFFF"), max(1.5, size / 9))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawPolyline([QPointF(size * x, size * y) for x, y in ((0.30, 0.52), (0.44, 0.66), (0.70, 0.36))])
    painter.end()
    return pixmap

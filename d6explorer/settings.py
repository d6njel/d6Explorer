"""Einstellungen als JSON-Datei mit atomarem Speichern."""
from __future__ import annotations

import copy
import json
import logging
import os
import tempfile
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from . import paths
from .safety import assert_writable

log = logging.getLogger(__name__)

DEFAULT_IGNORE = [
    ".cache", ".local/share/Trash", ".Trash-*", "node_modules", ".git", ".hg", ".svn", "__pycache__",
    ".venv", "venv", ".tox", ".mypy_cache", ".pytest_cache", ".gradle", ".m2", ".npm", ".cargo/registry",
    ".rustup", ".local/share/Steam", ".steam", ".var/app/*/cache", ".wine/drive_c/windows",
    ".local/share/baloo", ".local/share/flatpak", ".mozilla/firefox/*/cache2", ".config/*/Cache",
    ".config/*/GPUCache", "snap", ".d6x-*", ".d6part-*",
]

DEFAULTS: dict = {
    "theme_mode": "system",
    "accent": "system",
    "view_mode": "icons",
    "icon_size": 64,
    "show_hidden": False,
    "folders_first": True,
    "sort_key": "name",
    "sort_desc": False,
    "single_click": False,
    "restore_tabs": True,
    "last_tabs": [],
    "confirm_trash": False,
    "confirm_delete": True,
    "show_statusbar": True,
    "typing_starts_search": True,
    "copy_tags_on_copy": True,
    "tags_xattr_mirror": False,
    "tag_labels": {"red": "Rot", "orange": "Orange", "yellow": "Gelb", "green": "Grün",
                   "blue": "Blau", "purple": "Lila", "gray": "Grau"},
    "tag_hidden": [],
    "index_roots": ["~"],
    "index_enabled": True,
    "index_interval_min": 30,
    "ignore_patterns": DEFAULT_IGNORE,
    "thumbnails": True,
    "sizes_in_all_views": False,
    "thumb_max_mb": 50,
    "details_columns": ["name", "size", "mtime", "type", "tags"],
    "window_geometry": None,
    "sidebar_width": 220,
    # Zusätzliche Oberflächenzustände
    "column_widths": {},
    "collapsed_sections": [],
    "item_order": {},
    "hide_system_partitions": False,
    "section_order": ["places", "favorites", "devices", "network", "tags"],
}


def write_json_atomic(path: Path, data) -> None:
    """Schreibt JSON zuerst in eine temporäre Datei und ersetzt dann das Ziel."""
    assert_writable(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read_json(path: Path):
    with open(path, encoding="utf-8", errors="surrogateescape") as handle:
        return json.load(handle)


class Settings(QObject):
    """Zugriff auf die Einstellungen; meldet Änderungen per ``changed``."""

    changed = Signal(str)

    def __init__(self, path: Path | None = None, parent: QObject | None = None):
        super().__init__(parent)
        self.path = Path(path) if path else paths.config_dir() / "settings.json"
        self._values: dict = {}
        self._load()

    def _load(self) -> None:
        try:
            data = read_json(self.path)
            if not isinstance(data, dict):
                raise ValueError("Einstellungsdatei enthält kein Objekt")
        except FileNotFoundError:
            return
        except (OSError, ValueError) as error:
            log.warning("Einstellungen unlesbar (%s), verwende Standardwerte", error)
            try:
                backup = self.path.with_name(self.path.name + ".bad")
                assert_writable(backup)
                os.replace(self.path, backup)
            except OSError:
                log.exception("Sicherung der defekten Einstellungen fehlgeschlagen")
            return
        for key, value in data.items():
            if key in DEFAULTS and self._type_ok(key, value):
                self._values[key] = value

    @staticmethod
    def _type_ok(key: str, value) -> bool:
        default = DEFAULTS[key]
        if default is None:
            return True
        if isinstance(default, bool):
            return isinstance(value, bool)
        if isinstance(default, int):
            return isinstance(value, int) and not isinstance(value, bool)
        return isinstance(value, type(default))

    def get(self, key: str):
        if key in self._values:
            value = self._values[key]
        else:
            value = DEFAULTS[key]
        if key == "tag_labels":
            value = {**DEFAULTS[key], **value}
        return copy.deepcopy(value)

    def set(self, key: str, value) -> None:
        if key not in DEFAULTS:
            raise KeyError(key)
        if self.get(key) == value:
            return
        self._values[key] = copy.deepcopy(value)
        self.save()
        self.changed.emit(key)

    def save(self) -> None:
        try:
            write_json_atomic(self.path, self._values)
        except PermissionError:
            raise
        except OSError:
            log.exception("Einstellungen konnten nicht gespeichert werden")

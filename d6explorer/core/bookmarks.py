"""Favoriten der Seitenleiste."""
from __future__ import annotations

import logging
import os
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from .. import paths
from ..settings import read_json, write_json_atomic
from .location import path_from_uri

log = logging.getLogger(__name__)


class Bookmarks(QObject):
    changed = Signal()

    def __init__(self, path: Path | None = None, parent: QObject | None = None):
        super().__init__(parent)
        self.path = Path(path) if path else paths.config_dir() / "bookmarks.json"
        self.items: list[dict] = []
        self._load()

    def _load(self) -> None:
        try:
            data = read_json(self.path)
            self.items = [{"path": str(i["path"]), "label": str(i["label"])} for i in data]
        except FileNotFoundError:
            self._import_gtk()
        except (OSError, ValueError, KeyError, TypeError):
            log.warning("Favoriten unlesbar, beginne leer")

    def _import_gtk(self) -> None:
        """Einmaliger Import aus den GTK-Lesezeichen (nur lesend)."""
        source = paths.xdg_config_home() / "gtk-3.0" / "bookmarks"
        try:
            text = source.read_text(encoding="utf-8", errors="surrogateescape")
        except OSError:
            return
        for line in text.splitlines():
            uri, _, label = line.strip().partition(" ")
            if not uri.startswith("file:"):
                continue
            path = path_from_uri(uri)
            if path and not self.contains(path):
                self.items.append({"path": path, "label": label or os.path.basename(path) or path})
        if self.items:
            self._save()

    def _save(self) -> None:
        write_json_atomic(self.path, self.items)

    def _commit(self) -> None:
        self._save()
        self.changed.emit()

    def contains(self, path: str) -> bool:
        return any(item["path"] == path for item in self.items)

    def add(self, path: str, label: str | None = None, index: int | None = None) -> None:
        path = os.path.normpath(path)
        if self.contains(path):
            return
        item = {"path": path, "label": label or os.path.basename(path) or path}
        self.items.insert(len(self.items) if index is None else index, item)
        self._commit()

    def remove(self, path: str) -> None:
        self.items = [item for item in self.items if item["path"] != path]
        self._commit()

    def rename(self, path: str, label: str) -> None:
        for item in self.items:
            if item["path"] == path and label.strip():
                item["label"] = label.strip()
        self._commit()

    def move(self, path: str, index: int) -> None:
        """Verschiebt den Eintrag vor die bisherige Position ``index``."""
        for position, item in enumerate(self.items):
            if item["path"] == path:
                del self.items[position]
                if position < index:
                    index -= 1
                self.items.insert(max(0, min(index, len(self.items))), item)
                self._commit()
                return

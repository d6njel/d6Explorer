"""Überwachung des angezeigten Ordners."""
from __future__ import annotations

import functools
import os

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal

from ..util import fsutil
from . import background
from .fileentry import FileEntry
from .providers import scan_directory


def _read(directory: str, decorate) -> list[FileEntry]:
    """Läuft im Thread."""
    entries = scan_directory(directory)
    if decorate:
        decorate(directory, entries)
    return entries


class DirWatcher(QObject):
    """Meldet neue, geänderte und gelöschte Einträge eines Ordners (nicht rekursiv)."""

    added = Signal(object)    # [FileEntry]
    changed = Signal(object)  # [FileEntry]
    removed = Signal(object)  # [Pfad]
    gone = Signal()

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.directory: str | None = None
        self._generation = 0
        self._known: dict[str, tuple] = {}
        self._decorate = None
        self._busy = False
        self._again = False
        self._watcher = QFileSystemWatcher(self)
        self._watcher.directoryChanged.connect(self._schedule)
        self._timer = QTimer(self, singleShot=True, interval=250)
        self._timer.timeout.connect(self._rescan)

    def start(self, directory: str, entries: list[FileEntry], decorate=None) -> None:
        self.stop()
        self.directory = directory
        self._decorate = decorate
        self._known = {e.path: e.signature() for e in entries}
        if fsutil.is_network_fs(directory):
            return  # Netzwerk: nur F5
        try:
            directory.encode("utf-8")
        except UnicodeEncodeError:
            return
        self._watcher.addPath(directory)
        self._schedule()  # Änderungen während des Ladens auffangen

    def stop(self) -> None:
        self._generation += 1
        self._timer.stop()
        watched = self._watcher.directories()
        if watched:
            self._watcher.removePaths(watched)
        self.directory = None
        self._known = {}
        self._busy = False
        self._again = False

    def _schedule(self, *_args) -> None:
        if not self._timer.isActive():
            self._timer.start()

    def refresh(self) -> None:
        """Sofortiger Abgleich (nach eigenen Vorgängen und Tag-Änderungen)."""
        if self.directory:
            self._schedule()

    def _rescan(self) -> None:
        if not self.directory:
            return
        if self._busy:
            self._again = True
            return
        self._busy = True
        generation = self._generation
        # Der Thread kennt nur Pfad und Funktion, nie dieses Objekt.
        background.run(functools.partial(_read, self.directory, self._decorate),
                       lambda entries, _error: self._apply(generation, entries))

    def _apply(self, generation: int, entries) -> None:
        if generation != self._generation:
            return
        self._busy = False
        if entries is None:
            if self.directory and not os.path.isdir(self.directory):
                self.gone.emit()
            return
        current = {e.path: e for e in entries}
        added = [e for p, e in current.items() if p not in self._known]
        changed = [e for p, e in current.items() if p in self._known and self._known[p] != e.signature()]
        removed = [p for p in self._known if p not in current]
        self._known = {p: e.signature() for p, e in current.items()}
        if removed:
            self.removed.emit(removed)
        if added:
            self.added.emit(added)
        if changed:
            self.changed.emit(changed)
        if self._again:
            self._again = False
            self._schedule()

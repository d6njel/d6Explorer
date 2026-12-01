"""Datenquellen für die Dateiansicht: Ordner, Papierkorb, Tags, Suche, Netzwerk, Zuletzt."""
from __future__ import annotations

import logging
import os
import threading
import xml.etree.ElementTree as ElementTree
from datetime import datetime

from PySide6.QtCore import QObject, Signal

from .. import paths
from ..util.natsort import nat_key
from .fileentry import FileEntry
from .location import Location, path_from_uri

log = logging.getLogger(__name__)
BLOCK = 500


def hidden_names(directory: str) -> set[str]:
    try:
        with open(os.path.join(directory, ".hidden"), encoding="utf-8", errors="surrogateescape") as handle:
            return {line.strip() for line in handle.read(100_000).splitlines() if line.strip()}
    except (OSError, ValueError):
        return set()


def scan_directory(directory: str, cancel: threading.Event | None = None) -> list[FileEntry]:
    """Liest einen Ordner; nicht lesbare Einzeleinträge werden ausgelassen."""
    result: list[FileEntry] = []
    extra_hidden: set[str] = set()
    has_hidden_file = False
    with os.scandir(directory) as iterator:
        for item in iterator:
            if cancel is not None and cancel.is_set():
                return result
            try:
                entry = FileEntry.from_dirent(item)
            except OSError:
                continue
            if entry.name == ".hidden":
                has_hidden_file = True
            result.append(entry)
    if has_hidden_file:
        extra_hidden = hidden_names(directory)
        for entry in result:
            if entry.name in extra_hidden:
                entry.hidden = True
    return result


def error_text(error: OSError) -> str:
    if isinstance(error, PermissionError):
        return "Zugriff verweigert"
    if isinstance(error, (FileNotFoundError, NotADirectoryError)):
        return "Ordner existiert nicht mehr"
    return f"Ordner kann nicht gelesen werden ({error.strerror or error})"


class Provider(QObject):
    """Basisklasse: lädt in einem Thread und liefert Blöcke mit Generationsnummer."""

    entries_added = Signal(int, object)
    finished = Signal(int, str)

    def __init__(self, tag_store=None, parent: QObject | None = None):
        super().__init__(parent)
        self.tag_store = tag_store
        self._cancel = threading.Event()
        self.threads: list[threading.Thread] = []
        self.sort = None  # optionale Sortierfunktion, im Thread angewendet

    def start(self, location: Location, generation: int) -> None:
        self.cancel()
        self._cancel = threading.Event()
        thread = threading.Thread(target=self._guard, args=(location, generation, self._cancel),
                                  daemon=True, name=f"provider-{location.scheme}")
        self.threads = [t for t in self.threads if t.is_alive()] + [thread]
        thread.start()

    def cancel(self) -> None:
        self._cancel.set()

    def _guard(self, location: Location, generation: int, cancel: threading.Event) -> None:
        message = ""
        try:
            message = self.load(location, generation, cancel) or ""
        except OSError as error:
            message = error_text(error)
        except Exception as error:
            log.exception("Laden von %s fehlgeschlagen", location)
            message = f"Fehler beim Laden: {error}"
        if not cancel.is_set():
            self._emit(self.finished, generation, message)

    @staticmethod
    def _emit(signal, *args) -> None:
        try:
            signal.emit(*args)
        except RuntimeError:
            pass  # Empfänger wurde bereits zerstört

    def emit_entries(self, generation: int, entries: list[FileEntry], cancel: threading.Event) -> None:
        for start in range(0, len(entries), BLOCK):
            if cancel.is_set():
                return
            self._emit(self.entries_added, generation, entries[start:start + BLOCK])

    def attach_tags(self, entries: list[FileEntry]) -> None:
        if self.tag_store is None or not entries:
            return
        found = self.tag_store.tags_for_many([e.path for e in entries])
        for entry in entries:
            entry.tags = found.get(entry.path, ())

    def load(self, location: Location, generation: int, cancel: threading.Event) -> str:
        raise NotImplementedError


class LocalDirProvider(Provider):
    def load(self, location, generation, cancel):
        entries = scan_directory(location.path, cancel)
        self.attach_tags(entries)
        if self.sort:
            self.sort(entries)
        self.emit_entries(generation, entries, cancel)
        return ""


class TrashProvider(Provider):
    def load(self, location, generation, cancel):
        from . import trash

        entries = []
        for item in trash.list_items():
            if cancel.is_set():
                return ""
            try:
                entry = FileEntry.from_path(item.file_path)
            except OSError:
                continue
            original = item.orig_path or ""
            entry.name = os.path.basename(original) if original else item.name
            entry.sort_key = nat_key(entry.name)
            entry.hidden = False
            entry.extra.update(orig_path=os.path.dirname(original) if original else "Unbekannter Ursprung",
                               deletion_date=item.deletion_date, trash_item=item)
            entries.append(entry)
        self.attach_tags(entries)
        if self.sort:
            self.sort(entries)
        self.emit_entries(generation, entries, cancel)
        return ""


class TagProvider(Provider):
    def load(self, location, generation, cancel):
        if self.tag_store is None:
            return "Tags sind nicht verfügbar"
        from . import trash

        self.tag_store.repair()
        entries = []
        for path in self.tag_store.paths_with(location.path):
            if cancel.is_set():
                return ""
            if trash.contains(path):
                continue
            try:
                entry = FileEntry.from_path(path)
            except OSError:
                continue
            entry.extra["location"] = os.path.dirname(path)
            entries.append(entry)
        self.attach_tags(entries)
        if self.sort:
            self.sort(entries)
        self.emit_entries(generation, entries, cancel)
        return ""


class RecentProvider(Provider):
    LIMIT = 200

    def load(self, location, generation, cancel):
        source = paths.xdg_data_home() / "recently-used.xbel"
        try:
            root = ElementTree.parse(source).getroot()
        except (OSError, ElementTree.ParseError):
            return ""
        found: list[tuple[float, str]] = []
        for bookmark in root.iter("bookmark"):
            path = path_from_uri(bookmark.get("href", "")) if bookmark.get("href", "").startswith("file:") else None
            if not path:
                continue
            stamp = bookmark.get("visited") or bookmark.get("modified") or bookmark.get("added") or ""
            try:
                when = datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
            except ValueError:
                when = 0.0
            found.append((when, path))
        found.sort(reverse=True)
        entries, seen = [], set()
        for when, path in found:
            if cancel.is_set() or len(entries) >= self.LIMIT:
                break
            if path in seen or not os.path.isfile(path):
                continue
            seen.add(path)
            try:
                entry = FileEntry.from_path(path)
            except OSError:
                continue
            entry.extra.update(location=os.path.dirname(path), rank_key=(-when,))
            entries.append(entry)
        self.attach_tags(entries)
        self.emit_entries(generation, entries, cancel)
        return ""


class NetworkProvider(Provider):
    """Gespeicherte, eingehängte und im lokalen Netz entdeckte Server."""

    def __init__(self, tag_store=None, parent=None):
        super().__init__(tag_store, parent)

    def load(self, location, generation, cancel):
        from . import network

        def pseudo(name: str, url: str, icon: str, detail: str, is_dir=True):
            entry = FileEntry(path=url, name=name, is_dir=is_dir, sort_key=nat_key(name), mime="inode/directory")
            entry.extra.update(icon=icon, url=url, location=detail, pseudo=True)
            return entry

        if location.path.startswith("smb-host:"):
            host = location.path[len("smb-host:"):]
            shares = [pseudo(name, f"smb://{host}/{name}", "folder-remote", comment or host)
                      for name, comment in network.list_shares(host)]
            self.emit_entries(generation, shares, cancel)
            return "" if shares else "Keine Netzwerkfreigaben gefunden"
        first = [pseudo(m["name"], m["path"], "folder-remote", "Eingebunden") for m in network.mounted_shares()]
        first += [pseudo(p["name"], p["url"], "network-server", "Gespeichert") for p in network.load_places()]
        self.emit_entries(generation, first, cancel)
        found = []
        for server in network.discover():
            url = (f"smb-host:{server['host']}" if server["service"] == "smb"
                   else f"sftp://{server['host']}")
            found.append(pseudo(server["name"], url, "network-server", f"Gefunden: {server['host']}"))
        self.emit_entries(generation, found, cancel)
        return "" if (first or found) else "Keine Netzwerkfreigaben gefunden"


class SearchProvider(Provider):
    """Reicht die Ergebnisse der Such-Engine in die Ansicht weiter."""

    status = Signal(int, str)

    def __init__(self, engine, tag_store=None, parent=None):
        super().__init__(tag_store, parent)
        self.engine = engine
        self._generation = -1
        self.query = None
        engine.results.connect(self._results)
        engine.status.connect(self._status)
        engine.done.connect(self._done)
        self._key = None

    def start(self, location: Location, generation: int) -> None:
        self.cancel()
        params = location.search_params()
        self._generation = generation
        from .search import query as query_module

        query = self.query or query_module.parse(params["q"], self.engine.tag_labels())
        scope = (params["scope"], params["root"])
        self._key = self.engine.next_generation()
        self.engine.search(query, scope, self._key)

    def cancel(self) -> None:
        if self._key is not None:
            self.engine.cancel(self._key)
            self._key = None

    def _results(self, key: int, entries) -> None:
        if key == self._key:
            self.entries_added.emit(self._generation, entries)

    def _status(self, key: int, text: str) -> None:
        if key == self._key:
            self.status.emit(self._generation, text)

    def _done(self, key: int) -> None:
        if key == self._key:
            self.finished.emit(self._generation, "")

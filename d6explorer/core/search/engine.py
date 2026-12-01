"""Suche: Index und Live-Scan parallel, mit Rangfolge, Streaming und Abbruch."""
from __future__ import annotations

import itertools
import logging
import os
import threading
import time

from PySide6.QtCore import QObject, Signal

from ... import paths
from ...util import fsutil
from ...util.format import display_name, format_number
from ...util.natsort import nat_key, normalize
from .. import trash
from ..fileentry import FileEntry
from . import crawler, query as query_module
from .ignore import IgnoreRules

log = logging.getLogger(__name__)

LIMIT = 10_000
BLOCK = 500
FLUSH_SECONDS = 0.08


def rank(name: str, norm: str, terms: list[str]) -> int:
    """0 exakt, 1 Namensanfang, 2 Wortanfang, 3 Teilstring."""
    if not terms:
        return 3
    term = terms[0]
    if norm == term or os.path.splitext(norm)[0] == term:
        return 0
    if norm.startswith(term):
        return 1
    position = norm.find(term)
    while position > 0:
        if norm[position - 1] in "_-. ([":
            return 2
        # CamelCase: Großbuchstabe nach Kleinbuchstabe im Originalnamen.
        if len(name) == len(norm) and name[position].isupper() and name[position - 1].islower():
            return 2
        position = norm.find(term, position + 1)
    return 3


class _Run:
    """Zustand eines Suchlaufs, gemeinsam für Index- und Scan-Thread."""

    def __init__(self, engine, generation: int, query, base: str, show_hidden: bool):
        self.engine = engine
        self.generation = generation
        self.query = query
        self.base = base
        self.show_hidden = show_hidden
        self.cancel = threading.Event()
        self.lock = threading.Lock()
        self.seen: set[str] = set()
        self.pending: list[FileEntry] = []
        self.count = 0
        self.truncated = False
        self.last_flush = 0.0

    @property
    def stopped(self) -> bool:
        return self.cancel.is_set() or self.truncated

    def hidden(self, path: str, root: str) -> bool:
        relative = os.path.relpath(path, root)
        return any(part.startswith(".") for part in relative.split("/"))

    def add(self, path: str, root: str) -> None:
        """Prüft die Datei auf der Platte und nimmt sie auf (Veraltetes entfällt)."""
        with self.lock:
            if self.stopped or path in self.seen:
                return
            self.seen.add(path)
        if not self.show_hidden and self.hidden(path, root):
            return
        try:
            entry = FileEntry.from_path(path)
        except OSError:
            return
        norm = normalize(display_name(entry.name))
        if not self.query.matches(entry.name, entry.is_dir, entry.size, entry.mtime, path, norm):
            return
        words = self.query.terms or self.query.phrases
        entry.extra["location"] = os.path.dirname(path)
        entry.extra["rank_key"] = (rank(entry.name, norm, words), path.count("/"), -entry.mtime, nat_key(entry.name))
        with self.lock:
            if self.stopped:
                return
            if self.count >= LIMIT:
                self.truncated = True
                return
            self.count += 1
            self.pending.append(entry)

    def flush(self, force: bool = False) -> None:
        with self.lock:
            now = time.monotonic()
            if self.cancel.is_set() or not self.pending:
                return
            if not force and len(self.pending) < BLOCK and now - self.last_flush < FLUSH_SECONDS:
                return
            block, self.pending = self.pending, []
            self.last_flush = now
        if self.engine.tag_store is not None:
            found = self.engine.tag_store.tags_for_many([e.path for e in block])
            for entry in block:
                entry.tags = found.get(entry.path, ())
        for start in range(0, len(block), BLOCK):
            self.engine.emit(self.engine.results, self.generation, block[start:start + BLOCK])


class SearchEngine(QObject):
    results = Signal(int, object)
    status = Signal(int, str)
    done = Signal(int)

    def __init__(self, settings, index=None, tag_store=None, parent: QObject | None = None):
        super().__init__(parent)
        self.settings = settings
        self.index = index
        self.tag_store = tag_store
        self._runs: dict[int, threading.Event] = {}
        self._counter = itertools.count(1)

    def tag_labels(self) -> dict:
        return self.settings.get("tag_labels")

    def next_generation(self) -> int:
        return next(self._counter)

    @staticmethod
    def emit(signal, *args) -> None:
        try:
            signal.emit(*args)
        except RuntimeError:
            pass

    def roots_for(self, query, scope: tuple[str, str]) -> list[str]:
        kind, root = scope
        if query.in_paths:
            return list(query.in_paths)
        if kind == "folder" and root:
            return [os.path.normpath(root)]
        if kind == "all" and self.index is not None:
            return self.index.roots() or [str(paths.home())]
        return [str(paths.home())]

    def search(self, query, scope: tuple[str, str], generation: int) -> None:
        """Startet die Suche und kehrt sofort zurück."""
        if isinstance(query, str):
            query = query_module.parse(query, self.tag_labels())
        run = _Run(self, generation, query, scope[1], self.settings.get("show_hidden") or query.wants_hidden)
        self._runs[generation] = run.cancel
        threading.Thread(target=self._coordinate, args=(run, scope), daemon=True, name="search").start()

    def cancel(self, generation: int) -> None:
        event = self._runs.get(generation)
        if event is not None:
            event.set()

    def cancel_all(self) -> None:
        for event in list(self._runs.values()):
            event.set()

    def _coordinate(self, run: _Run, scope) -> None:
        if self.index is not None:
            self.index.search_started()
        try:
            if not run.query.is_empty:
                roots = self.roots_for(run.query, scope)
                if run.query.tags:
                    self._search_tags(run, roots)
                else:
                    self._search_files(run, roots, scope[0])
                run.flush(force=True)
                if not run.cancel.is_set():
                    self.emit(self.status, run.generation, self._summary(run))
        except Exception:
            log.exception("Suche fehlgeschlagen")
            self.emit(self.status, run.generation, "Suche fehlgeschlagen (siehe Protokolldatei)")
        finally:
            if self.index is not None:
                self.index.search_finished()
                self.index.close()
            self._runs.pop(run.generation, None)
            self.emit(self.done, run.generation)

    def _summary(self, run: _Run) -> str:
        if run.truncated:
            return f"Mehr als {format_number(LIMIT)} Treffer – Suche verfeinern"
        text = f"{format_number(run.count)} Treffer"
        if self.index is not None:
            text += f" · {self.index.describe()}"
        return text

    def _search_tags(self, run: _Run, roots: list[str]) -> None:
        """Mit Tag-Filter genügt die Menge der markierten Elemente."""
        if self.tag_store is None:
            return
        found: set[str] | None = None
        for color in run.query.tags:
            current = set(self.tag_store.paths_with(color))
            found = current if found is None else found & current
        for path in sorted(found or ()):
            if trash.contains(path):
                continue
            for root in roots:
                if path.startswith(root.rstrip("/") + "/"):
                    run.add(path, root)
                    break
            run.flush()
            if run.stopped:
                return

    def _search_files(self, run: _Run, roots: list[str], kind: str) -> None:
        indexed, live = [], []
        for root in roots:
            covered = self.index is not None and self.index.covers(root)
            if covered:
                indexed.append(root)
            # Der aktuelle Ordner wird immer frisch durchsucht.
            network = fsutil.is_network_fs(root)
            if (not covered or kind == "folder") and (not network or kind == "folder"):
                live.append(root)
        if self.index is not None and kind != "folder":
            self.emit(self.status, run.generation, "Suche läuft …")
        scanner = None
        if live:
            self.emit(self.status, run.generation, "Ordner werden durchsucht …")
            scanner = threading.Thread(target=self._scan, args=(run, live), daemon=True, name="search-scan")
            scanner.start()
        for root in indexed:
            for path, name, norm, is_dir, size, mtime in self.index.candidates(run.query, root, run.cancel):
                if run.query.matches(name, is_dir, size, mtime, path, norm):
                    run.add(path, root)
                    run.flush()
                if run.stopped:
                    break
        if scanner is not None:
            while scanner.is_alive():
                scanner.join(FLUSH_SECONDS)
                run.flush()

    def _scan(self, run: _Run, roots: list[str]) -> None:
        rules = IgnoreRules(self.settings.get("ignore_patterns"))
        stop = threading.Event()
        for root in roots:
            if run.stopped:
                return

            def handle(batch, root=root):
                for listing in batch:
                    for item in listing.items:
                        if run.stopped:
                            stop.set()
                        if run.cancel.is_set():
                            return
                        path = os.path.join(listing.path, item.name)
                        if run.query.matches(item.name, item.is_dir, item.size, item.mtime, path):
                            run.add(path, root)
                    run.flush()
                if run.stopped:
                    stop.set()

            crawler.crawl([root], rules, _Either(run.cancel, stop), handle)


class _Either:
    """Gesetzt, sobald eines der Ereignisse gesetzt ist."""

    def __init__(self, *events: threading.Event):
        self.events = events

    def is_set(self) -> bool:
        return any(event.is_set() for event in self.events)

"""SQLite-Suchindex (FTS5 mit Trigramm-Tokenizer)."""
from __future__ import annotations

import contextlib
import json
import logging
import os
import queue
import sqlite3
import stat
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from ... import paths
from ...safety import assert_writable
from ...util import fsutil
from ...util.format import display_name, format_number
from ...util.natsort import normalize
from ..tags import db_text, from_db
from . import crawler
from .ignore import IgnoreRules

log = logging.getLogger(__name__)

SCHEMA_VERSION = "1"
COMMIT_EVERY = 5000

SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE dirs(id INTEGER PRIMARY KEY, path TEXT UNIQUE, mtime REAL);
CREATE TABLE files(id INTEGER PRIMARY KEY, dir_id INTEGER, name TEXT, norm TEXT, ext TEXT,
                   is_dir INTEGER, size INTEGER, mtime REAL, hidden INTEGER, dev INTEGER, ino INTEGER);
CREATE INDEX files_dir ON files(dir_id);
CREATE INDEX files_ext ON files(ext);
CREATE INDEX files_inode ON files(ino, dev);
CREATE VIRTUAL TABLE files_fts USING fts5(norm, content='files', content_rowid='id', tokenize='trigram');
CREATE TRIGGER files_ai AFTER INSERT ON files BEGIN
  INSERT INTO files_fts(rowid, norm) VALUES (new.id, new.norm);
END;
CREATE TRIGGER files_ad AFTER DELETE ON files BEGIN
  INSERT INTO files_fts(files_fts, rowid, norm) VALUES ('delete', old.id, old.norm);
END;
CREATE TRIGGER files_au AFTER UPDATE OF norm ON files BEGIN
  INSERT INTO files_fts(files_fts, rowid, norm) VALUES ('delete', old.id, old.norm);
  INSERT INTO files_fts(rowid, norm) VALUES (new.id, new.norm);
END;
"""


def normalized_name(name: str) -> str:
    return normalize(display_name(name))


def _extension(name: str) -> str:
    return os.path.splitext(normalized_name(name))[1].lstrip(".")


def _under(column: str, directory: str) -> tuple[str, tuple]:
    """SQL-Bedingung "Pfad ist directory oder liegt darunter" ohne LIKE-Platzhalter."""
    raw = os.fsencode(directory.rstrip("/"))
    prefix = raw + b"/"
    return (f"(CAST({column} AS BLOB) = ? OR substr(CAST({column} AS BLOB), 1, ?) = ?)",
            (raw or b"/", len(prefix), prefix))


class SearchIndex(QObject):
    progress = Signal(str)
    state_changed = Signal()

    def __init__(self, settings, path: Path | None = None, parent: QObject | None = None):
        super().__init__(parent)
        self.settings = settings
        self.path = Path(path) if path else paths.cache_dir() / "index.sqlite"
        self._lock = threading.RLock()
        self._local = threading.local()
        self._tasks: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._searching = 0
        self._search_lock = threading.Lock()
        self.status = ""
        assert_writable(self.path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._prepare()

    # -- Verbindung und Schema
    def _connection(self) -> sqlite3.Connection:
        connection = getattr(self._local, "connection", None)
        if connection is None:
            connection = sqlite3.connect(self.path, timeout=5.0, isolation_level=None)
            # Zuerst merken, damit auch bei defekter Datei geschlossen wird.
            self._local.connection = connection
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA busy_timeout=5000")
            connection.execute("PRAGMA synchronous=NORMAL")
        return connection

    def close(self) -> None:
        connection = getattr(self._local, "connection", None)
        if connection is not None:
            connection.close()
            self._local.connection = None

    def _prepare(self) -> None:
        try:
            if self._meta("schema_version") == SCHEMA_VERSION:
                return
        except sqlite3.DatabaseError:
            pass
        self.close()
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(str(self.path) + suffix)
            assert_writable(candidate)
            candidate.unlink(missing_ok=True)
        connection = self._connection()
        connection.executescript(SCHEMA)
        connection.execute("INSERT INTO meta VALUES('schema_version', ?)", (SCHEMA_VERSION,))

    def _meta(self, key: str) -> str | None:
        row = self._connection().execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def _set_meta(self, key: str, value: str) -> None:
        self._connection().execute("INSERT OR REPLACE INTO meta VALUES(?, ?)", (key, value))

    # -- Konfiguration
    @property
    def enabled(self) -> bool:
        return bool(self.settings.get("index_enabled"))

    def roots(self) -> list[str]:
        result = []
        for root in self.settings.get("index_roots"):
            text = str(paths.home()) + root[1:] if root == "~" or root.startswith("~/") else root
            if text.startswith("/") and os.path.isdir(text) and not fsutil.is_network_fs(text):
                result.append(os.path.normpath(text))
        return result

    def rules(self) -> IgnoreRules:
        return IgnoreRules(self.settings.get("ignore_patterns"))

    def _signature(self) -> str:
        return json.dumps([self.roots(), self.settings.get("ignore_patterns")])

    def complete(self) -> bool:
        return self._meta("last_full_scan") is not None and self._meta("signature") == self._signature()

    def covers(self, directory: str) -> bool:
        """Liefert der Index für diesen Ordner (samt Unterordnern) verlässliche Treffer?"""
        if not self.enabled or not self.complete():
            return False
        directory = os.path.normpath(directory)
        rules = self.rules()
        for root in self.roots():
            if directory == root or directory.startswith(root.rstrip("/") + "/"):
                try:
                    same = os.stat(directory).st_dev == os.stat(root).st_dev
                except OSError:
                    return False
                return same and not rules.excludes_path(root, directory)
        return False

    def count(self) -> int:
        return self._connection().execute("SELECT COUNT(*) FROM files").fetchone()[0]

    def _store_count(self) -> None:
        self._set_meta("count", str(self.count()))

    def last_update(self) -> float | None:
        value = self._meta("last_update")
        return float(value) if value else None

    def describe(self) -> str:
        if not self.enabled:
            return "Index abgeschaltet"
        if self.status:
            return self.status
        updated = self.last_update()
        if updated is None:
            return "Index noch nicht aufgebaut"
        minutes = int((time.time() - updated) // 60)
        age = "gerade eben" if minutes < 1 else f"vor {minutes} Min."
        total = int(self._meta("count") or 0)
        return f"Index: {format_number(total)} Einträge, aktualisiert {age}"

    def _report(self, text: str) -> None:
        self.status = text
        try:
            self.progress.emit(text)
            if not text:
                self.state_changed.emit()
        except RuntimeError:
            pass

    # -- Rücksicht auf laufende Suchen
    def search_started(self) -> None:
        with self._search_lock:
            self._searching += 1

    def search_finished(self) -> None:
        with self._search_lock:
            self._searching = max(0, self._searching - 1)

    def _breathe(self) -> None:
        if threading.current_thread() is not self._thread:
            return
        waited = 0.0
        while self._searching and waited < 5.0 and not self._stop.is_set():
            time.sleep(0.05)
            waited += 0.05
        time.sleep(0)

    # -- Schreiben
    def _dir_id(self, path: str, mtime: float) -> int:
        connection = self._connection()
        connection.execute("INSERT INTO dirs(path, mtime) VALUES(?, ?) "
                           "ON CONFLICT(path) DO UPDATE SET mtime=excluded.mtime", (db_text(path), mtime))
        return connection.execute("SELECT id FROM dirs WHERE path=?", (db_text(path),)).fetchone()[0]

    @staticmethod
    def _row(dir_id: int, item: crawler.Item) -> tuple:
        return (dir_id, db_text(item.name), normalized_name(item.name), _extension(item.name), int(item.is_dir),
                item.size, item.mtime, int(item.hidden), item.dev, item.ino)

    def _insert_rows(self, rows: list[tuple]) -> None:
        self._connection().executemany(
            "INSERT INTO files(dir_id, name, norm, ext, is_dir, size, mtime, hidden, dev, ino) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)", rows)

    def _crawl_into(self, roots: list[str], cancel: threading.Event, report: bool = False) -> None:
        """Fügt ganze Teilbäume ein (Transaktionen zu je etwa 5000 Zeilen)."""
        connection = self._connection()
        ids: dict[str, int] = {}
        state = {"open": 0, "total": 0}

        def add(batch) -> None:
            if not connection.in_transaction:
                connection.execute("BEGIN IMMEDIATE")
            for listing in batch:
                dir_id = ids.get(listing.path)
                if dir_id is None:
                    dir_id = ids[listing.path] = self._dir_id(listing.path, listing.mtime)
                    connection.execute("DELETE FROM files WHERE dir_id=?", (dir_id,))
                self._insert_rows([self._row(dir_id, item) for item in listing.items])
                state["open"] += len(listing.items)
                state["total"] += len(listing.items)
            if state["open"] >= COMMIT_EVERY:
                connection.execute("COMMIT")
                state["open"] = 0
                if report:
                    self._report(f"Index: {format_number(state['total'])} Einträge …")
                self._breathe()

        try:
            crawler.crawl(roots, self.rules(), cancel, add)
        finally:
            if connection.in_transaction:
                connection.execute("COMMIT")

    def build_full(self, cancel: threading.Event | None = None) -> bool:
        cancel = cancel or self._stop
        assert_writable(self.path)
        with self._lock:
            connection = self._connection()
            self._report("Index wird aufgebaut …")
            try:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute("DELETE FROM meta WHERE key IN ('last_full_scan', 'last_update')")
                connection.execute("DELETE FROM files")
                connection.execute("DELETE FROM dirs")
                connection.execute("COMMIT")
                signature = self._signature()
                self._crawl_into(self.roots(), cancel, report=True)
                if cancel.is_set():
                    return False
                now = str(time.time())
                self._set_meta("signature", signature)
                self._store_count()
                self._set_meta("last_full_scan", now)
                self._set_meta("last_update", now)
                return True
            finally:
                self._report("")

    def update_incremental(self, cancel: threading.Event | None = None) -> bool:
        """Nur Ordner mit geänderter Änderungszeit neu einlesen."""
        cancel = cancel or self._stop
        if not self.complete():
            return self.build_full(cancel)
        assert_writable(self.path)
        with self._lock:
            rows = self._connection().execute("SELECT path FROM dirs ORDER BY length(path)").fetchall()
            for number, (raw,) in enumerate(rows):
                if cancel.is_set():
                    return False
                if number % 1000 == 999:
                    self._breathe()
                self._refresh_dir(from_db(raw), cancel)
            self._set_meta("last_update", str(time.time()))
            self._store_count()
        self._report("")
        return True

    def _refresh_dir(self, directory: str, cancel: threading.Event) -> None:
        connection = self._connection()
        row = connection.execute("SELECT id, mtime FROM dirs WHERE path=?", (db_text(directory),)).fetchone()
        if row is None:
            return  # bereits mit einem Elternordner entfernt
        dir_id, known_mtime = row
        try:
            info = os.lstat(directory)
        except OSError:
            self._remove_subtree(directory)
            return
        if not stat.S_ISDIR(info.st_mode):
            self._remove_subtree(directory)
            return
        if info.st_mtime == known_mtime:
            return
        rules = self.rules()
        hidden = any(self._hidden_below_root(directory))
        current: dict[str, crawler.Item] = {}
        try:
            with os.scandir(directory) as iterator:
                for entry in iterator:
                    try:
                        item = crawler.item_from_entry(entry, hidden)
                    except OSError:
                        continue
                    if item.is_dir and rules.ignored_dir(entry.path, entry.name) \
                            or not item.is_dir and rules.ignored_file(entry.name):
                        continue
                    current[entry.name] = item
        except OSError:
            return
        known = {from_db(name): (file_id, bool(is_dir), size, mtime, ino) for file_id, name, is_dir, size, mtime, ino
                 in connection.execute("SELECT id, name, is_dir, size, mtime, ino FROM files WHERE dir_id=?",
                                       (dir_id,))}
        new_folders = []
        connection.execute("BEGIN IMMEDIATE")
        try:
            for name, (file_id, is_dir, *_rest) in known.items():
                item = current.get(name)
                if item is None or item.is_dir != is_dir:
                    connection.execute("DELETE FROM files WHERE id=?", (file_id,))
                    if is_dir:
                        self._delete_dirs(os.path.join(directory, name))
            for name, item in current.items():
                old = known.get(name)
                if old is None or old[1] != item.is_dir:
                    self._insert_rows([self._row(dir_id, item)])
                    if item.is_dir and item.dev == info.st_dev:
                        new_folders.append(os.path.join(directory, name))
                elif (old[2], old[3], old[4]) != (item.size, item.mtime, item.ino):
                    connection.execute("UPDATE files SET size=?, mtime=?, ino=? WHERE id=?",
                                       (item.size, item.mtime, item.ino, old[0]))
            connection.execute("UPDATE dirs SET mtime=? WHERE id=?", (info.st_mtime, dir_id))
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        connection.execute("COMMIT")
        if new_folders:
            self._crawl_into(new_folders, cancel)

    def _hidden_below_root(self, path: str):
        for root in self.roots():
            if path.startswith(root.rstrip("/") + "/"):
                return (part.startswith(".") for part in path[len(root.rstrip("/")) + 1:].split("/"))
        return iter(())

    def _delete_dirs(self, directory: str) -> None:
        condition, args = _under("path", directory)
        connection = self._connection()
        connection.execute(f"DELETE FROM files WHERE dir_id IN (SELECT id FROM dirs WHERE {condition})", args)
        connection.execute(f"DELETE FROM dirs WHERE {condition}", args)

    def _remove_subtree(self, path: str) -> None:
        """Entfernt den Eintrag selbst und alles darunter."""
        connection = self._connection()
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute("DELETE FROM files WHERE name=? AND dir_id IN (SELECT id FROM dirs WHERE path=?)",
                               (db_text(os.path.basename(path)), db_text(os.path.dirname(path))))
            self._delete_dirs(path)
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        connection.execute("COMMIT")

    def _add_path(self, path: str) -> None:
        connection = self._connection()
        parent = connection.execute("SELECT id FROM dirs WHERE path=?",
                                    (db_text(os.path.dirname(path)),)).fetchone()
        if parent is None:
            return  # außerhalb des Index
        try:
            info = os.lstat(path)
        except OSError:
            return
        name = os.path.basename(path)
        is_dir = stat.S_ISDIR(info.st_mode)
        rules = self.rules()
        if is_dir and rules.ignored_dir(path, name) or not is_dir and rules.ignored_file(name):
            return
        hidden = any(self._hidden_below_root(path))
        item = crawler.Item(name, is_dir, info.st_size, info.st_mtime, hidden, info.st_dev, info.st_ino)
        connection.execute("DELETE FROM files WHERE dir_id=? AND name=?", (parent[0], db_text(name)))
        self._insert_rows([self._row(parent[0], item)])
        if is_dir:
            self._crawl_into([path], self._stop)

    # -- Meldungen eigener Änderungen
    def _apply(self, kind: str, *args: str) -> None:
        with self._lock:
            if kind == "created":
                self._add_path(args[0])
            elif kind == "removed":
                self._remove_subtree(args[0])
            elif kind == "moved":
                self._remove_subtree(args[0])
                self._add_path(args[1])

    def _notify(self, kind: str, *args: str) -> None:
        if not self.enabled:
            return
        assert_writable(self.path)
        if self._thread is not None:
            self._tasks.put((kind, args))
        else:
            # Ohne Index-Thread sofort anwenden; der Aufrufer ist oft ein kurzlebiger Thread.
            try:
                self._apply(kind, *args)
            finally:
                self.close()

    def notify_created(self, path: str) -> None:
        self._notify("created", path)

    def notify_removed(self, path: str) -> None:
        self._notify("removed", path)

    def notify_moved(self, old: str, new: str) -> None:
        self._notify("moved", old, new)

    def observe(self, changed: list[str], removed: list[str]) -> None:
        """Änderungen aus offenen Ordnern übernehmen, nur über den Index-Thread."""
        if self._thread is None or not self.enabled:
            return
        for path in removed[:500]:
            self._tasks.put(("removed", (path,)))
        for path in changed[:500]:
            self._tasks.put(("observed", (path,)))

    def _observed(self, path: str) -> None:
        """Wie "neu angelegt", durchläuft bekannte Ordner aber nicht erneut."""
        known = self._connection().execute("SELECT 1 FROM dirs WHERE path=?", (db_text(path),)).fetchone()
        if known is None:
            self._add_path(path)

    # -- Abfragen
    def paths_for_inode(self, ino: int) -> list[str]:
        # Wird aus kurzlebigen Threads aufgerufen, daher eine eigene kurze Verbindung.
        with contextlib.closing(sqlite3.connect(self.path, timeout=5.0)) as connection:
            rows = connection.execute("SELECT dirs.path, files.name FROM files JOIN dirs ON dirs.id=files.dir_id "
                                      "WHERE files.ino=?", (ino,)).fetchall()
        return [os.path.join(from_db(d), from_db(n)) for d, n in rows]

    def candidates(self, query, directory: str, cancel: threading.Event):
        """Liefert (Pfad, Name, norm, is_dir, size, mtime), per SQL vorgefiltert."""
        where, args = [], []
        source = "files"
        long_terms = [t for t in query.terms + query.phrases if len(t) >= 3]
        if long_terms:
            source = "files_fts JOIN files ON files.id = files_fts.rowid"
            for term in long_terms:
                where.append("files_fts.norm LIKE ?")
                args.append(f"%{term}%")
        for term in query.terms + query.phrases:
            # Kurze Begriffe und LIKE-Platzhalter im Begriff exakt prüfen.
            if len(term) < 3 or "%" in term or "_" in term:
                where.append("instr(files.norm, ?) > 0")
                args.append(term)
        for term in query.excludes:
            where.append("instr(files.norm, ?) = 0")
            args.append(term)
        if query.exts:
            endings = sorted({e.rsplit(".", 1)[-1] for e in query.exts})
            where.append(f"files.ext IN ({','.join('?' * len(endings))})")
            args.extend(endings)
        if query.size_min is not None:
            where.append("files.is_dir = 0 AND files.size >= ?")
            args.append(query.size_min)
        if query.size_max is not None:
            where.append("files.is_dir = 0 AND files.size <= ?")
            args.append(query.size_max)
        if query.date_from is not None:
            where.append("files.mtime >= ?")
            args.append(query.date_from)
        if query.date_to is not None:
            where.append("files.mtime < ?")
            args.append(query.date_to)
        if query.only_dirs:
            where.append("files.is_dir = 1")
        if query.only_files:
            where.append("files.is_dir = 0")
        condition, condition_args = _under("dirs.path", directory)
        if directory != "/":
            where.append(condition)
            args.extend(condition_args)
        sql = (f"SELECT dirs.path, files.name, files.norm, files.is_dir, files.size, files.mtime FROM {source} "
               "JOIN dirs ON dirs.id = files.dir_id")
        if where:
            sql += " WHERE " + " AND ".join(where)
        connection = self._connection()
        connection.set_progress_handler(lambda: int(cancel.is_set()), 10000)
        try:
            cursor = connection.execute(sql, args)
            while not cancel.is_set():
                rows = cursor.fetchmany(500)
                if not rows:
                    break
                for raw_dir, raw_name, norm, is_dir, size, mtime in rows:
                    name = from_db(raw_name)
                    yield os.path.join(from_db(raw_dir), name), name, norm, bool(is_dir), size, mtime
            cursor.close()
        except sqlite3.OperationalError:
            if not cancel.is_set():
                raise
        finally:
            connection.set_progress_handler(None, 0)

    # -- Hintergrund-Thread
    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="index")
        self._thread.start()

    def stop(self) -> None:
        thread = self._thread
        if thread is None:
            return
        self._stop.set()
        self._tasks.put(("stop", ()))
        thread.join(5.0)
        self._thread = None

    def request_rebuild(self) -> None:
        self._tasks.put(("full", ()))

    def request_update(self) -> None:
        self._tasks.put(("update", ()))

    def _due(self) -> bool:
        if not self.enabled:
            return False
        updated = self.last_update()
        interval = max(1, self.settings.get("index_interval_min")) * 60
        return not self.complete() or updated is None or time.time() - updated >= interval

    def _run(self) -> None:
        wait = 2.0  # kurz nach dem Start das erste Mal prüfen
        while not self._stop.is_set():
            try:
                kind, args = self._tasks.get(timeout=wait)
            except queue.Empty:
                kind, args = "tick", ()
            wait = 60.0
            if kind == "stop":
                break
            try:
                if kind == "full" and self.enabled:
                    self.build_full()
                elif kind == "update" and self.enabled or kind == "tick" and self._due():
                    self.update_incremental()
                elif kind in ("created", "removed", "moved"):
                    self._apply(kind, *args)
                elif kind == "observed":
                    with self._lock:
                        self._observed(args[0])
            except Exception:
                log.exception("Indexaufgabe %s fehlgeschlagen", kind)
        self.close()

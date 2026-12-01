"""Farb-Tags in einer SQLite-Datenbank. Dateien selbst werden nicht verändert."""
from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from .. import paths
from ..safety import assert_writable, is_allowed
from ..util import fsutil

log = logging.getLogger(__name__)

COLORS = {
    "red": "#FF3B30", "orange": "#FF9500", "yellow": "#FFCC00", "green": "#34C759",
    "blue": "#007AFF", "purple": "#AF52DE", "gray": "#8E8E93",
}
ORDER = tuple(COLORS)
FORGET_AFTER = 30 * 86400

SCHEMA = """
CREATE TABLE IF NOT EXISTS tags(vol, rel, color TEXT, dev INTEGER, ino INTEGER, mtime REAL, added REAL,
                                missing REAL, PRIMARY KEY(vol, rel, color));
CREATE INDEX IF NOT EXISTS tags_color ON tags(color);
CREATE INDEX IF NOT EXISTS tags_inode ON tags(dev, ino);
"""


def db_text(text: str):
    """SQLite kann keine ungültigen UTF-8-Namen als Text speichern; dann als BLOB."""
    try:
        text.encode("utf-8")
        return text
    except UnicodeEncodeError:
        return text.encode("utf-8", "surrogateescape")


def from_db(value) -> str:
    return value.decode("utf-8", "surrogateescape") if isinstance(value, bytes) else value


class TagStore(QObject):
    changed = Signal(object)  # set[Pfade]; leer = unbestimmt viele

    def __init__(self, path: Path | None = None, settings=None, index=None, parent: QObject | None = None):
        super().__init__(parent)
        self.path = Path(path) if path else paths.data_dir() / "tags.sqlite"
        self.settings = settings
        self.index = index  # Suchindex für repair()
        # Eine Verbindung für alle Threads; jeder Zugriff läuft unter dem Lock.
        self._lock = threading.RLock()
        assert_writable(self.path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path, timeout=5.0, isolation_level=None, check_same_thread=False)
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA busy_timeout=5000")
            self._db.executescript(SCHEMA)

    def _read(self, sql: str, args: tuple = ()) -> list:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _write(self, statements: list[tuple[str, tuple]]) -> None:
        if not statements:
            return
        assert_writable(self.path)
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                for sql, args in statements:
                    self._db.execute(sql, args)
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def _emit(self, changed: set) -> None:
        try:
            self.changed.emit(changed)
        except RuntimeError:
            pass

    @staticmethod
    def _key(path: str) -> tuple:
        vol, rel = fsutil.volume_key(path)
        return db_text(vol), db_text(rel)

    # -- Lesen
    def tags_for(self, path: str) -> tuple[str, ...]:
        vol, rel = self._key(path)
        rows = self._read("SELECT color FROM tags WHERE vol=? AND rel=?", (vol, rel))
        return tuple(sorted((r[0] for r in rows), key=ORDER.index))

    def tags_for_many(self, files: list[str]) -> dict[str, tuple[str, ...]]:
        """Nur Pfade mit Tags erscheinen im Ergebnis."""
        if not self._read("SELECT 1 FROM tags LIMIT 1"):
            return {}
        by_parent: dict[str, list[str]] = {}
        for path in files:
            by_parent.setdefault(os.path.dirname(path), []).append(path)
        result: dict[str, tuple[str, ...]] = {}
        for parent, members in by_parent.items():
            vol, parent_rel = fsutil.volume_key(parent)
            prefix = parent_rel + "/" if parent_rel else ""
            wanted = {prefix + os.path.basename(p): p for p in members}
            keys = [db_text(rel) for rel in wanted]
            for start in range(0, len(keys), 500):
                block = keys[start:start + 500]
                marks = ",".join("?" * len(block))
                for rel, color in self._read(
                        f"SELECT rel, color FROM tags WHERE vol=? AND rel IN ({marks})", (db_text(vol), *block)):
                    path = wanted.get(from_db(rel))
                    if path:
                        result[path] = result.get(path, ()) + (color,)
        return {p: tuple(sorted(c, key=ORDER.index)) for p, c in result.items()}

    def _rows_with_paths(self, where: str = "", args: tuple = ()):
        mountpoints = fsutil.mountpoints_by_volume()
        query = "SELECT vol, rel, color, dev, ino, missing FROM tags " + where
        for vol, rel, color, dev, ino, missing in self._read(query, args):
            vol_text = from_db(vol)
            mount = vol_text[4:] if vol_text.startswith("mnt:") else mountpoints.get(vol_text)
            if mount is None:
                continue  # Laufwerk gerade nicht eingehängt
            yield vol, rel, color, os.path.normpath(os.path.join(mount, from_db(rel))), dev, ino, missing

    def paths_with(self, color: str) -> list[str]:
        return sorted({row[3] for row in self._rows_with_paths("WHERE color=?", (color,))
                       if os.path.lexists(row[3])})

    def counts(self) -> dict[str, int]:
        result = {color: 0 for color in ORDER}
        for color, count in self._read("SELECT color, COUNT(*) FROM tags GROUP BY color"):
            if color in result:
                result[color] = count
        return result

    # -- Setzen
    def _insert(self, path: str, color: str) -> tuple[str, tuple]:
        vol, rel = self._key(path)
        info = os.lstat(path)
        return ("INSERT OR REPLACE INTO tags(vol, rel, color, dev, ino, mtime, added, missing) "
                "VALUES(?,?,?,?,?,?,?,NULL)",
                (vol, rel, color, info.st_dev, info.st_ino, info.st_mtime, time.time()))

    def set_tag(self, files: list[str], color: str, on: bool) -> list[tuple[str, tuple]]:
        """Liefert [(Pfad, vorherige Tags)] für "Rückgängig"."""
        if color not in COLORS:
            raise ValueError(color)
        statements, previous = [], []
        for path in files:
            assert_writable(path, follow=False)
            before = self.tags_for(path)
            if on == (color in before) or on and not os.path.lexists(path):
                continue
            previous.append((path, before))
            if on:
                statements.append(self._insert(path, color))
            else:
                statements.append(("DELETE FROM tags WHERE vol=? AND rel=? AND color=?", (*self._key(path), color)))
        self._write(statements)
        if previous:
            for path, _before in previous:
                self._mirror(path)
            self._emit({p for p, _b in previous})
        return previous

    def replace_tags(self, path: str, colors: tuple) -> None:
        assert_writable(path, follow=False)
        statements = [("DELETE FROM tags WHERE vol=? AND rel=?", self._key(path))]
        if os.path.lexists(path):
            statements += [self._insert(path, c) for c in colors if c in COLORS]
        self._write(statements)
        self._mirror(path)
        self._emit({path})

    def clear(self, files: list[str]) -> list[tuple[str, tuple]]:
        previous = []
        for path in files:
            assert_writable(path, follow=False)
            before = self.tags_for(path)
            if before:
                previous.append((path, before))
        self._write([("DELETE FROM tags WHERE vol=? AND rel=?", self._key(p)) for p, _b in previous])
        for path, _before in previous:
            self._mirror(path)
        if previous:
            self._emit({p for p, _b in previous})
        return previous

    def remove_color(self, color: str) -> None:
        """Entfernt eine Farbe von allen Elementen."""
        affected = self.paths_with(color)
        self._write([("DELETE FROM tags WHERE color=?", (color,))])
        for path in affected:
            self._mirror(path)
        self._emit(set(affected))

    def _mirror(self, path: str) -> None:
        """Optional zusätzlich als user.xdg.tags schreiben (für Dolphin/Baloo)."""
        if self.settings is None or not self.settings.get("tags_xattr_mirror") or not is_allowed(path):
            return
        labels = self.settings.get("tag_labels")
        value = ",".join(labels.get(c, c) for c in self.tags_for(path))
        try:
            if value:
                os.setxattr(path, "user.xdg.tags", value.encode("utf-8"))
            else:
                os.removexattr(path, "user.xdg.tags")
        except OSError:
            pass  # Dateisystem ohne erweiterte Attribute

    # -- Änderungen am Dateisystem nachziehen
    def _subtree(self, path: str, recursive: bool) -> list[tuple]:
        """[(vol, rel als Text, color)] für den Pfad und optional alles darunter."""
        vol, rel = fsutil.volume_key(path)
        rows = []
        if recursive:
            prefix = rel + "/" if rel else ""
            for found_rel, color in self._read("SELECT rel, color FROM tags WHERE vol=?", (db_text(vol),)):
                text = from_db(found_rel)
                if text == rel or text.startswith(prefix):
                    rows.append((vol, text, color))
        else:
            for color, in self._read("SELECT color FROM tags WHERE vol=? AND rel=?", (db_text(vol), db_text(rel))):
                rows.append((vol, rel, color))
        return rows

    def _transfer(self, old: str, new: str, recursive: bool, keep_old: bool) -> None:
        with self._lock:
            old_vol, old_rel = fsutil.volume_key(old)
            new_vol, new_rel = fsutil.volume_key(new)
            if (old_vol, old_rel) == (new_vol, new_rel):
                return
            rows = self._subtree(old, recursive)
            if not rows:
                return
            statements, changed = [], set()
            for vol, rel, color in rows:
                tail = rel[len(old_rel):].lstrip("/")
                target = os.path.join(new, tail) if tail else new
                target_rel = "/".join(p for p in (new_rel, tail) if p)
                try:
                    info = os.lstat(target)
                    identity = (info.st_dev, info.st_ino, info.st_mtime)
                except OSError:
                    identity = (None, None, None)
                key = (db_text(vol), db_text(rel), color)
                if keep_old:
                    statements.append((
                        "INSERT OR REPLACE INTO tags VALUES(?,?,?,?,?,?,?,NULL)",
                        (db_text(new_vol), db_text(target_rel), color, *identity, time.time())))
                else:
                    statements.append((
                        "UPDATE OR REPLACE tags SET vol=?, rel=?, dev=COALESCE(?, dev), ino=COALESCE(?, ino), "
                        "mtime=COALESCE(?, mtime), missing=NULL WHERE vol=? AND rel=? AND color=?",
                        (db_text(new_vol), db_text(target_rel), *identity, *key)))
                    changed.add(os.path.join(old, tail) if tail else old)
                changed.add(target)
            self._write(statements)
        self._emit(changed)

    def on_moved(self, old: str, new: str, recursive: bool = True) -> None:
        assert_writable(new, follow=False)
        self._transfer(old, new, recursive, keep_old=False)

    def on_copied(self, source: str, target: str) -> None:
        if self.settings is not None and not self.settings.get("copy_tags_on_copy"):
            return
        assert_writable(target, follow=False)
        self._transfer(source, target, True, keep_old=True)

    def on_deleted(self, path: str) -> None:
        assert_writable(path, follow=False)
        with self._lock:
            rows = self._subtree(path, True)
            self._write([("DELETE FROM tags WHERE vol=? AND rel=? AND color=?",
                          (db_text(v), db_text(r), c)) for v, r, c in rows])
        if rows:
            self._emit({path})

    def on_trashed(self, original: str, location: str) -> None:
        self.on_moved(original, location)

    def on_restored(self, location: str, original: str) -> None:
        self.on_moved(location, original)

    # -- Reparatur
    def repair(self) -> int:
        """Sucht extern umbenannte Elemente über ihre Inode-Nummer; liefert die Anzahl Treffer."""
        statements, changed, repaired = [], set(), 0
        now = time.time()
        for vol, rel, color, path, _dev, ino, missing in list(self._rows_with_paths()):
            if os.path.lexists(path):
                if missing is not None:
                    statements.append(("UPDATE tags SET missing=NULL WHERE vol=? AND rel=? AND color=?",
                                       (vol, rel, color)))
                continue
            found = None
            if self.index is not None and ino is not None:
                for candidate in self.index.paths_for_inode(ino):
                    try:
                        if os.lstat(candidate).st_ino == ino and fsutil.volume_key(candidate)[0] == from_db(vol):
                            found = candidate
                            break
                    except OSError:
                        continue
            if found and is_allowed(found, follow=False):
                new_vol, new_rel = self._key(found)
                statements.append(("UPDATE OR REPLACE tags SET vol=?, rel=?, missing=NULL "
                                   "WHERE vol=? AND rel=? AND color=?", (new_vol, new_rel, vol, rel, color)))
                changed.add(found)
                repaired += 1
            elif missing is None:
                statements.append(("UPDATE tags SET missing=? WHERE vol=? AND rel=? AND color=?",
                                   (now, vol, rel, color)))
            elif now - missing > FORGET_AFTER:
                statements.append(("DELETE FROM tags WHERE vol=? AND rel=? AND color=?", (vol, rel, color)))
        self._write(statements)
        if changed:
            self._emit(changed)
        return repaired

"""Tabellenmodell der Dateiansicht inklusive Sortierung und Filter."""
from __future__ import annotations

import stat

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QTimer, Signal

from ..core import mime
from ..core.fileentry import FileEntry
from ..core.tags import ORDER as TAG_ORDER
from ..util import fsutil
from ..util.format import display_name, format_datetime, format_size
from ..util.natsort import normalize

COLUMNS = ("name", "size", "mtime", "type", "tags", "location", "orig_path", "deleted", "created", "perms", "owner")
HEADERS = {
    "name": "Name", "size": "Größe", "mtime": "Geändert", "type": "Typ", "tags": "Tags", "location": "Ort",
    "orig_path": "Ursprünglicher Ort", "deleted": "Gelöscht am", "created": "Erstellt", "perms": "Rechte",
    "owner": "Besitzer",
}
FLUSH_CHUNK = 2500
# Vorab verknüpft: flags() läuft bei großen Ordnern hunderttausendfach.
ITEM_FLAGS = (Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsDragEnabled
              | Qt.ItemFlag.ItemIsDropEnabled)
NAME_FLAGS = ITEM_FLAGS | Qt.ItemFlag.ItemIsEditable
BACKGROUND_FLAGS = Qt.ItemFlag.ItemIsDropEnabled


def _type_text(entry: FileEntry) -> str:
    if entry.broken:
        return "Defekte Verknüpfung"
    if entry.extra.get("pseudo"):
        return "Netzwerkort"
    text = mime.comment(mime.entry_mime(entry))
    return f"Verknüpfung ({text})" if entry.is_symlink else text


def created_time(entry: FileEntry) -> float:
    """Erstellzeit, falls das Dateisystem sie liefert (wird je Eintrag gemerkt)."""
    if "created" not in entry.extra:
        entry.extra["created"] = fsutil.birth_time(entry.path)
    return entry.extra["created"]


def owner_name(uid: int) -> str:
    try:
        import pwd

        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


def key_function(key: str):
    if key == "size":
        return lambda e: (e.extra.get("tree_size", 0) if e.is_dir else e.size, e.sort_key)
    if key == "mtime":
        return lambda e: (e.mtime, e.sort_key)
    if key == "type":
        return lambda e: (normalize(_type_text(e)), e.sort_key)
    if key == "tags":
        # Markierte zuerst, in Farbreihenfolge.
        return lambda e: (tuple(TAG_ORDER.index(t) for t in e.tags) or (len(TAG_ORDER),), e.sort_key)
    if key == "relevance":
        return lambda e: e.extra.get("rank_key", e.sort_key)
    if key in ("location", "orig_path"):
        return lambda e: (normalize(display_name(e.extra.get(key, ""))), e.sort_key)
    if key == "deleted":
        return lambda e: (e.extra.get("deletion_date", ""), e.sort_key)
    if key == "created":
        return lambda e: (created_time(e), e.sort_key)
    if key == "perms":
        return lambda e: (stat.S_IMODE(e.mode), e.sort_key)
    if key == "owner":
        return lambda e: (e.uid, e.sort_key)
    return lambda e: e.sort_key


def sort_entries(entries: list, key: str, descending: bool, folders_first: bool) -> None:
    """Reine Funktion; läuft auch in den Lade-Threads."""
    entries.sort(key=key_function(key), reverse=descending)
    if folders_first and key != "relevance":
        entries.sort(key=lambda e: not e.is_dir)  # stabil


class FileModel(QAbstractTableModel):
    flushed = Signal()  # nach dem Einfügen von Einträgen

    def __init__(self, parent=None):
        super().__init__(parent)
        self.sort_key = "name"
        self.descending = False
        self.folders_first = True
        self.show_hidden = False
        self.name_filter = ""
        self.category_filter = ""
        self.icon_provider = None  # Funktion Eintrag -> QIcon
        self.folder_size_text = None  # Funktion Ordner-Eintrag -> Text
        self._all: dict[str, FileEntry] = {}
        self._rows: list[FileEntry] = []
        self._index: dict[str, int] | None = {}
        self._pending: list[FileEntry] = []
        self._timer = QTimer(self, singleShot=True, interval=50)
        self._timer.timeout.connect(self._flush)

    # -- Qt-Schnittstelle
    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return HEADERS[COLUMNS[section]]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self._rows):
            return None
        entry = self._rows[index.row()]
        column = COLUMNS[index.column()]
        if role == Qt.ItemDataRole.UserRole:
            return entry
        if role == Qt.ItemDataRole.EditRole and column == "name":
            return entry.name
        if role == Qt.ItemDataRole.DisplayRole:
            if column == "size" and entry.is_dir and self.folder_size_text:
                return self.folder_size_text(entry)
            return self.text(entry, column)
        if role == Qt.ItemDataRole.DecorationRole and column == "name" and self.icon_provider:
            return self.icon_provider(entry)
        if role == Qt.ItemDataRole.ToolTipRole and column == "name":
            lines = [display_name(entry.name)]
            if entry.is_symlink:
                lines.append(f"Verknüpfung zu {display_name(entry.link_target)}")
            if "location" in entry.extra:
                lines.append(display_name(entry.extra["location"]))
            return "\n".join(lines)
        if role == Qt.ItemDataRole.TextAlignmentRole and column == "size":
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    @staticmethod
    def text(entry: FileEntry, column: str) -> str:
        if column == "name":
            return display_name(entry.name)
        if column == "size":
            return "" if entry.is_dir or entry.broken or entry.extra.get("pseudo") else format_size(entry.size)
        if column == "mtime":
            return format_datetime(entry.mtime) if entry.mtime else ""
        if column == "type":
            return _type_text(entry)
        if column in ("location", "orig_path"):
            return display_name(entry.extra.get(column, ""))
        if column == "deleted":
            value = entry.extra.get("deletion_date", "")
            try:
                from datetime import datetime

                return format_datetime(datetime.fromisoformat(value).timestamp())
            except ValueError:
                return value
        if column == "created":
            return format_datetime(created_time(entry)) if created_time(entry) else ""
        if column == "perms":
            return stat.filemode(entry.mode) if entry.mode else ""
        if column == "owner":
            return owner_name(entry.uid) if entry.mode else ""
        return ""

    def flags(self, index):
        if not index.isValid():
            return BACKGROUND_FLAGS
        return NAME_FLAGS if index.column() == 0 else ITEM_FLAGS

    # -- Zugriff
    def entry(self, row: int) -> FileEntry | None:
        return self._rows[row] if 0 <= row < len(self._rows) else None

    def entries(self) -> list[FileEntry]:
        return self._rows

    def all_entries(self) -> list[FileEntry]:
        return list(self._all.values()) + self._pending

    def total(self) -> int:
        return len(self._all) + len(self._pending)

    def row_of(self, path: str) -> int:
        if self._index is None:
            self._index = {entry.path: row for row, entry in enumerate(self._rows)}
        return self._index.get(path, -1)

    @property
    def loading_pending(self) -> bool:
        return bool(self._pending)

    # -- Änderungen
    def clear(self) -> None:
        self.beginResetModel()
        self._timer.stop()
        self._all.clear()
        self._rows = []
        self._index = {}
        self._pending = []
        self.endResetModel()

    def add_entries(self, entries: list[FileEntry]) -> None:
        """Gebündelt (höchstens alle 50 ms), damit die Oberfläche flüssig bleibt."""
        self._pending.extend(entries)
        if not self._timer.isActive():
            self._timer.start()

    def _accepts(self, entry: FileEntry) -> bool:
        if entry.hidden and not self.show_hidden:
            return False
        if self.name_filter and self.name_filter not in normalize(display_name(entry.name)):
            return False
        if self.category_filter and not entry.is_dir:
            return mime.category(mime.entry_mime(entry)) == self.category_filter
        return True

    def _flush(self) -> None:
        block, self._pending = self._pending[:FLUSH_CHUNK], self._pending[FLUSH_CHUNK:]
        fresh = []
        resort = False
        for entry in block:
            old = self._all.get(entry.path)
            self._all[entry.path] = entry
            if old is not None:
                resort = True
            elif self._accepts(entry):
                fresh.append(entry)
        if resort:
            self._rebuild()
        elif fresh:
            sort_entries(fresh, self.sort_key, self.descending, self.folders_first)
            if not self._rows or self._in_order(self._rows[-1], fresh[0]):
                first = len(self._rows)
                self.beginInsertRows(QModelIndex(), first, first + len(fresh) - 1)
                self._rows.extend(fresh)
                self._index = None
                self.endInsertRows()
            else:
                self._rebuild()
        if self._pending:
            self._timer.start()
        self.flushed.emit()

    def _in_order(self, last: FileEntry, first: FileEntry) -> bool:
        pair = [first, last]
        sort_entries(pair, self.sort_key, self.descending, self.folders_first)
        return pair[0] is last

    def _rebuild(self) -> None:
        """Neu filtern und sortieren; Auswahl bleibt an den Pfaden hängen."""
        self.layoutAboutToBeChanged.emit()
        old = self.persistentIndexList()
        old_paths = [self._rows[i.row()].path if i.row() < len(self._rows) else None for i in old]
        rows = [e for e in self._all.values() if self._accepts(e)]
        sort_entries(rows, self.sort_key, self.descending, self.folders_first)
        self._rows = rows
        self._index = None
        new = []
        for index, path in zip(old, old_paths):
            row = self.row_of(path) if path else -1
            new.append(self.index(row, index.column()) if row >= 0 else QModelIndex())
        self.changePersistentIndexList(old, new)
        self.layoutChanged.emit()

    def set_sort(self, key: str, descending: bool, folders_first: bool) -> None:
        if (key, descending, folders_first) != (self.sort_key, self.descending, self.folders_first):
            self.sort_key, self.descending, self.folders_first = key, descending, folders_first
            self._rebuild()

    def resort(self) -> None:
        self._rebuild()

    def set_filter(self, name: str | None = None, category: str | None = None,
                   show_hidden: bool | None = None) -> None:
        if name is not None:
            self.name_filter = normalize(name)
        if category is not None:
            self.category_filter = category
        if show_hidden is not None:
            self.show_hidden = show_hidden
        self._rebuild()

    def remove_paths(self, paths: list[str]) -> None:
        gone = set(paths)
        self._pending = [e for e in self._pending if e.path not in gone]
        for path in gone:
            self._all.pop(path, None)
        rows = sorted((r for r in (self.row_of(p) for p in gone) if r >= 0), reverse=True)
        if len(rows) > 50:
            self._rebuild()
            return
        for row in rows:
            self.beginRemoveRows(QModelIndex(), row, row)
            del self._rows[row]
            self._index = None
            self.endRemoveRows()

    def update_entries(self, entries: list[FileEntry]) -> None:
        """Geänderte Einträge ersetzen; unbekannte werden hinzugefügt."""
        fresh = [e for e in entries if e.path not in self._all]
        known = [e for e in entries if e.path in self._all]
        resort = False
        for entry in known:
            old = self._all[entry.path]
            self._all[entry.path] = entry
            row = self.row_of(entry.path)
            if row >= 0:
                self._rows[row] = entry
                self.dataChanged.emit(self.index(row, 0), self.index(row, len(COLUMNS) - 1))
            if self.sort_key != "name" or old.hidden != entry.hidden or old.is_dir != entry.is_dir:
                resort = True
        if resort:
            self._rebuild()
        if fresh:
            self.add_entries(fresh)

    def set_tags(self, found: dict[str, tuple]) -> None:
        for path, tags in found.items():
            entry = self._all.get(path)
            if entry is None or entry.tags == tags:
                continue
            entry.tags = tags
            row = self.row_of(path)
            if row >= 0:
                self.dataChanged.emit(self.index(row, 0), self.index(row, len(COLUMNS) - 1))
        if self.sort_key == "tags":
            self._rebuild()

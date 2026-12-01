"""Rückgängig-Stapel."""
from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Signal

LIMIT = 50


@dataclass
class UndoRecord:
    """``kind``: rename | move | trash | create | copy | tag.

    items je nach Art:
    rename/move: [(neu, alt, mtime_ns)], create/copy: [(pfad, mtime_ns)],
    trash: [TrashedItem], tag: [(pfad, vorherige_tags)]
    """

    kind: str
    items: list = field(default_factory=list)
    title: str = ""


class UndoStack(QObject):
    changed = Signal()

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._records: list[UndoRecord] = []

    def __len__(self) -> int:
        return len(self._records)

    def push(self, record: UndoRecord | None) -> None:
        if record is None or not record.items:
            return
        self._records.append(record)
        del self._records[:-LIMIT]
        self.changed.emit()

    def pop(self) -> UndoRecord | None:
        if not self._records:
            return None
        record = self._records.pop()
        self.changed.emit()
        return record

    def undo(self):
        """Liefert den Vorgang, der den letzten Eintrag zurücknimmt, oder None."""
        from .fileops import UndoJob

        record = self.pop()
        return UndoJob(record) if record else None

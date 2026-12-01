"""Vor/Zurück je Tab, inklusive gemerkter Auswahl und Scrollposition."""
from __future__ import annotations

from dataclasses import dataclass, field

from .location import Location

LIMIT = 100


@dataclass
class HistoryItem:
    location: Location
    selected: list[str] = field(default_factory=list)
    scroll: int = 0


class History:
    def __init__(self):
        self.items: list[HistoryItem] = []
        self.index = -1

    @property
    def current(self) -> HistoryItem | None:
        return self.items[self.index] if 0 <= self.index < len(self.items) else None

    def push(self, location: Location) -> None:
        if self.current and self.current.location == location:
            return
        del self.items[self.index + 1:]
        self.items.append(HistoryItem(location))
        if len(self.items) > LIMIT:
            del self.items[:-LIMIT]
        self.index = len(self.items) - 1

    def can_back(self) -> bool:
        return self.index > 0

    def can_forward(self) -> bool:
        return self.index < len(self.items) - 1

    def go(self, index: int) -> HistoryItem | None:
        if not 0 <= index < len(self.items):
            return None
        self.index = index
        return self.items[index]

    def back(self) -> HistoryItem | None:
        return self.go(self.index - 1) if self.can_back() else None

    def forward(self) -> HistoryItem | None:
        return self.go(self.index + 1) if self.can_forward() else None

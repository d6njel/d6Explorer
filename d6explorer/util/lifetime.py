"""Hält Objekte fest, solange ein Thread sie noch benutzt.

Ein QObject darf nie dadurch zerstört werden, dass ein Arbeits-Thread seine letzte
Referenz fallen lässt. Alle Funktionen werden nur aus dem GUI-Thread aufgerufen.
"""
from __future__ import annotations

import threading

_held: list[tuple[object, list[threading.Thread]]] = []


def keep_until_finished(obj: object, threads: list[threading.Thread]) -> None:
    release_finished()
    running = [t for t in threads if t.is_alive()]
    if running:
        _held.append((obj, running))


def release_finished() -> None:
    _held[:] = [(obj, threads) for obj, threads in _held if any(t.is_alive() for t in threads)]

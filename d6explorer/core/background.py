"""Brücke zwischen Arbeits-Threads und GUI-Thread.

Threads senden ausschließlich über ein einziges, nie zerstörtes Objekt und kennen
nur eine Nummer. So kann ein inzwischen geschlossenes Fenster niemals gleichzeitig
von einem Thread benutzt und vom GUI-Thread abgebaut werden.
"""
from __future__ import annotations

import itertools
import logging
import threading

from PySide6.QtCore import QObject, Signal

log = logging.getLogger(__name__)


class _Bridge(QObject):
    message = Signal(int, object, bool)  # (Nummer, Argumente, letzte Nachricht)

    def __init__(self):
        super().__init__()
        self.callbacks: dict = {}
        self.counter = itertools.count(1)
        self.message.connect(self._deliver)

    def _deliver(self, token: int, arguments, final: bool) -> None:
        callback = self.callbacks.pop(token, None) if final else self.callbacks.get(token)
        if callback is None:
            return
        try:
            callback(*arguments)
        except RuntimeError:
            log.debug("Empfänger existiert nicht mehr", exc_info=True)


_bridge: _Bridge | None = None


def _get() -> _Bridge:
    global _bridge
    if _bridge is None:
        _bridge = _Bridge()
    return _bridge


def channel(callback) -> int:
    """Im GUI-Thread aufrufen; liefert die Nummer für send()."""
    bridge = _get()
    token = next(bridge.counter)
    bridge.callbacks[token] = callback
    return token


def send(token: int, *arguments, final: bool = False) -> None:
    """Aus beliebigen Threads: ruft den Empfänger im GUI-Thread auf."""
    if _bridge is not None:
        _bridge.message.emit(token, arguments, final)


def run(function, done=None) -> None:
    """Führt ``function`` in einem Thread aus; ``done(ergebnis, fehler)`` läuft im GUI-Thread."""
    token = channel(done)

    def work():
        result = error = None
        try:
            result = function()
        except Exception as problem:  # wird an den Empfänger weitergereicht
            log.info("Hintergrundaufgabe fehlgeschlagen: %s", problem)
            error = problem
        send(token, result, error, final=True)

    threading.Thread(target=work, daemon=True, name="background").start()

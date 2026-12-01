"""Ordnergrößen für die Detailansicht, im Hintergrund berechnet."""
from __future__ import annotations

import os
import stat
import threading
import time
from collections import deque

from PySide6.QtCore import QObject, Signal

from ..util import fsutil

THREADS = 2
MAX_AGE = 30.0  # danach wird beim nächsten Anzeigen neu gerechnet
VIRTUAL = frozenset(("/proc", "/sys", "/dev", "/run"))


def tree_size(path: str, stopped: threading.Event | None = None) -> tuple[int, bool]:
    """(Bytes, vollständig) rekursiv, ohne Verknüpfungen zu folgen."""
    total = 0
    complete = True
    stack = [path]
    while stack:
        if stopped is not None and stopped.is_set():
            return total, False
        try:
            with os.scandir(stack.pop()) as iterator:
                for item in iterator:
                    try:
                        info = item.stat(follow_symlinks=False)
                    except OSError:
                        complete = False
                        continue
                    if not stat.S_ISDIR(info.st_mode):
                        total += info.st_size
                    elif item.path not in VIRTUAL and not fsutil.is_network_fs(item.path):
                        stack.append(item.path)
        except OSError:
            complete = False
    return total, complete


class FolderSizer(QObject):
    updated = Signal(str, object)  # Pfad, (Bytes, vollständig)
    _computed = Signal(str, object)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._cache: dict[str, tuple[tuple[int, bool], float]] = {}
        self._stack: deque = deque()
        self._queued: set[str] = set()
        self._condition = threading.Condition()
        self._stopped = threading.Event()
        self._threads: list[threading.Thread] = []
        self._computed.connect(self._store)

    def get(self, path: str) -> tuple[int, bool] | None:
        """Bekannter Wert oder None; fehlende und alte Werte werden angefordert."""
        found = self._cache.get(path)
        if found is None or time.monotonic() - found[1] > MAX_AGE:
            self._request(path)
        return found[0] if found else None

    def invalidate(self) -> None:
        """Alle Werte als veraltet markieren; sie bleiben sichtbar, bis neu gerechnet ist."""
        self._cache = {path: (result, float("-inf")) for path, (result, _) in self._cache.items()}

    def _request(self, path: str) -> None:
        with self._condition:
            if self._stopped.is_set() or path in self._queued:
                return
            self._queued.add(path)
            self._stack.append(path)
            if len(self._threads) < THREADS:
                thread = threading.Thread(target=self._work, daemon=True, name="foldersize")
                self._threads.append(thread)
                thread.start()
            self._condition.notify()

    def clear_requests(self) -> None:
        """Wartende Anfragen verwerfen (Ordnerwechsel)."""
        with self._condition:
            for path in self._stack:
                self._queued.discard(path)
            self._stack.clear()

    def stop(self) -> None:
        with self._condition:
            self._stopped.set()
            self._stack.clear()
            self._condition.notify_all()
        for thread in self._threads:
            thread.join(1.0)

    def _work(self) -> None:
        while True:
            with self._condition:
                while not self._stack and not self._stopped.is_set():
                    self._condition.wait()
                if self._stopped.is_set():
                    return
                path = self._stack.popleft()
            result = tree_size(path, self._stopped)
            if self._stopped.is_set():
                return
            try:
                self._computed.emit(path, result)
            except RuntimeError:
                return

    def _store(self, path: str, result) -> None:
        self._cache[path] = (result, time.monotonic())
        with self._condition:
            self._queued.discard(path)
        self.updated.emit(path, result)

"""Speicherbelegung eines Laufwerks."""
from __future__ import annotations

import os
import threading

from ..util import fsutil
from ..util.format import format_usage


def _statvfs(path: str):
    info = os.statvfs(path)
    total = info.f_blocks * info.f_frsize
    used = (info.f_blocks - info.f_bfree) * info.f_frsize
    free = info.f_bavail * info.f_frsize
    return used, total, free


def usage_for(path: str, timeout: float = 2.0) -> tuple[int, int, int] | None:
    """(belegt, gesamt, frei) oder None. Nur aus Hintergrund-Threads aufrufen."""
    result: list = []

    def work():
        try:
            result.append(_statvfs(path))
        except OSError:
            result.append(None)

    thread = threading.Thread(target=work, daemon=True, name="statvfs")
    thread.start()
    thread.join(timeout)
    return result[0] if result else None


def describe(path: str) -> dict:
    """Alles für Statusleiste und Tooltip."""
    usage = usage_for(path)
    if usage is None or usage[1] == 0:
        return {"text": "Speicherbelegung nicht verfügbar", "fraction": None, "tooltip": ""}
    used, total, free = usage
    info = fsutil.mount_of(path)
    from ..util.format import format_size

    return {
        "text": format_usage(used, total),
        "fraction": used / total,
        "tooltip": f"Laufwerk: {info.source}\nMountpunkt: {info.mountpoint}\n"
                   f"Dateisystem: {info.fstype}\nFrei: {format_size(free)}",
    }

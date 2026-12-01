"""Deutsche Formatierung von Größen, Prozenten, Datum und Anzahlen."""
from __future__ import annotations

import datetime as _dt

_UNITS = ("B", "KB", "MB", "GB", "TB", "PB", "EB")


def _german(value: float, digits: int = 1) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def format_size(n: int) -> str:
    """Dezimale Größen (1000er-Basis): 0 B, 1,5 KB, 214,5 GB."""
    if n < 1000:
        return f"{int(n)} B"
    value = float(n)
    index = 0
    while value >= 1000 and index < len(_UNITS) - 1:
        value /= 1000.0
        index += 1
    # 999,96 KB würde sonst als "1000,0 KB" erscheinen.
    if round(value, 1) >= 1000 and index < len(_UNITS) - 1:
        value /= 1000.0
        index += 1
    return f"{_german(value)} {_UNITS[index]}"


def format_percent(p: float) -> str:
    return f"{_german(p)} %"


def format_usage(used: int, total: int) -> str:
    percent = used * 100.0 / total if total else 0.0
    return f"{format_size(used)} von {format_size(total)} belegt ({format_percent(percent)})"


def format_datetime(ts: float, now: float | None = None) -> str:
    try:
        moment = _dt.datetime.fromtimestamp(ts)
    except (OverflowError, OSError, ValueError):
        return "-"
    today = (_dt.datetime.fromtimestamp(now) if now else _dt.datetime.now()).date()
    clock = moment.strftime("%H:%M")
    if moment.date() == today:
        return f"Heute, {clock}"
    if moment.date() == today - _dt.timedelta(days=1):
        return f"Gestern, {clock}"
    return f"{moment.strftime('%d.%m.%Y')}, {clock}"


def format_number(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def format_count(n: int, singular: str = "Element", plural: str = "Elemente") -> str:
    return f"{format_number(n)} {singular if n == 1 else plural}"


def format_duration(seconds: float) -> str:
    seconds = int(max(0, seconds))
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} Min. {seconds % 60} s"
    return f"{seconds // 3600} Std. {seconds % 3600 // 60} Min."


def display_name(name: str) -> str:
    """Macht Dateinamen mit ungültigem UTF-8 darstellbar."""
    try:
        name.encode("utf-8")
        return name
    except UnicodeEncodeError:
        return name.encode("utf-8", "surrogateescape").decode("utf-8", "replace")

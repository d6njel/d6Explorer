"""Natürliche Sortierung ("Bild 9" vor "Bild 10") und Namensnormalisierung."""
from __future__ import annotations

import re
import unicodedata

_DIGITS = re.compile(r"(\d+)")


def normalize(text: str) -> str:
    """Ohne Akzente und Groß/Klein: "Café" -> "cafe"."""
    if text.isascii():
        return text.lower()
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def nat_key(name: str) -> tuple:
    # re.split liefert abwechselnd Text und Ziffern, dadurch sind die Typen je Position gleich.
    parts = _DIGITS.split(normalize(name))
    for index in range(1, len(parts), 2):
        digits = parts[index]
        parts[index] = int(digits) if len(digits) < 4000 else 0
    return (tuple(parts), name)

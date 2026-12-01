"""Parser der Suchsyntax."""
from __future__ import annotations

import datetime as dt
import fnmatch
import os
import re
from dataclasses import dataclass, field

from ... import paths
from ...util.format import display_name
from ...util.natsort import normalize
from .. import mime
from ..tags import ORDER as TAG_COLORS

_TOKEN = re.compile(r'-?(?:[^\s:"]+:)?"[^"]*"?|\S+')
_SIZE = re.compile(r"^(\d+(?:[.,]\d+)?)\s*([kmgt]?b)?$", re.IGNORECASE)
_UNITS = {"b": 1, "kb": 10**3, "mb": 10**6, "gb": 10**9, "tb": 10**12}

KEYS = {
    "ext": "ext", "endung": "ext", "typ": "kind", "type": "kind", "tag": "tag",
    "größe": "size", "groesse": "size", "grösse": "size", "size": "size",
    "datum": "date", "date": "date", "geändert": "date", "geaendert": "date",
    "in": "in", "pfad": "path", "path": "path",
}
KINDS = {
    "bild": "image", "image": "image", "video": "video", "audio": "audio", "musik": "audio", "music": "audio",
    "dokument": "document", "document": "document", "archiv": "archive", "archive": "archive",
    "code": "code", "text": "text", "ordner": "folder", "folder": "folder", "datei": "file", "file": "file",
}
ENGLISH_TAGS = {color: color for color in TAG_COLORS} | {"grey": "gray", "violet": "purple"}


@dataclass
class Query:
    text: str = ""
    terms: list = field(default_factory=list)
    phrases: list = field(default_factory=list)
    excludes: list = field(default_factory=list)
    globs: list = field(default_factory=list)
    exts: set = field(default_factory=set)
    kinds: set = field(default_factory=set)
    tags: set = field(default_factory=set)
    size_min: int | None = None
    size_max: int | None = None
    date_from: float | None = None
    date_to: float | None = None  # ausschließlich
    in_paths: list = field(default_factory=list)
    path_terms: list = field(default_factory=list)
    only_dirs: bool = False
    only_files: bool = False
    errors: list = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not (self.terms or self.phrases or self.excludes or self.globs or self.exts or self.kinds
                    or self.tags or self.path_terms or self.only_dirs or self.only_files
                    or self.size_min is not None or self.size_max is not None
                    or self.date_from is not None or self.date_to is not None)

    @property
    def wants_hidden(self) -> bool:
        return any(term.startswith(".") for term in self.terms + self.phrases + self.globs)

    def matches(self, name: str, is_dir: bool, size: int, mtime: float, path: str,
                norm: str | None = None) -> bool:
        """Alle Kriterien außer Tags."""
        if norm is None:
            norm = normalize(display_name(name))
        if self.only_dirs and not is_dir or self.only_files and is_dir:
            return False
        if any(t not in norm for t in self.terms) or any(t not in norm for t in self.phrases):
            return False
        if any(t in norm for t in self.excludes):
            return False
        if any(not fnmatch.fnmatchcase(norm, g) for g in self.globs):
            return False
        if self.exts and (is_dir or not any(norm.endswith("." + e) for e in self.exts)):
            return False
        if self.size_min is not None or self.size_max is not None:
            if is_dir or self.size_min is not None and size < self.size_min \
                    or self.size_max is not None and size > self.size_max:
                return False
        if self.date_from is not None and mtime < self.date_from:
            return False
        if self.date_to is not None and mtime >= self.date_to:
            return False
        if self.in_paths and not any(path == p or path.startswith(p.rstrip("/") + "/") for p in self.in_paths):
            return False
        if self.path_terms:
            full = normalize(display_name(path))
            if any(t not in full for t in self.path_terms):
                return False
        if self.kinds:
            category = mime.category(mime.mime_for(name, is_dir))
            wanted = set(self.kinds)
            if "document" in wanted:
                wanted.add("text")
            if category not in wanted:
                return False
        return True


def parse_size(text: str) -> int:
    match = _SIZE.match(text.strip())
    if not match:
        raise ValueError(f"Größe nicht verstanden: „{text}“")
    return int(round(float(match.group(1).replace(",", ".")) * _UNITS[(match.group(2) or "b").lower()]))


def _period(text: str, today: dt.date) -> tuple[dt.date, dt.date]:
    """(erster Tag, erster Tag danach)."""
    one = dt.timedelta(days=1)
    word = text.strip().lower()
    relative = {"heute": (0, 1), "today": (0, 1), "gestern": (1, 0), "yesterday": (1, 0),
                "woche": (6, 1), "week": (6, 1), "monat": (29, 1), "month": (29, 1),
                "jahr": (364, 1), "year": (364, 1)}
    if word in relative:
        back, ahead = relative[word]
        return today - back * one, today + ahead * one
    try:
        if match := re.fullmatch(r"(\d{4})", word):
            year = int(match.group(1))
            return dt.date(year, 1, 1), dt.date(year + 1, 1, 1)
        if match := re.fullmatch(r"(\d{4})-(\d{1,2})", word):
            first = dt.date(int(match.group(1)), int(match.group(2)), 1)
            return first, (first + dt.timedelta(days=32)).replace(day=1)
        if match := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", word):
            day = dt.date(*map(int, match.groups()))
            return day, day + one
        if match := re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", word):
            day = dt.date(int(match.group(3)), int(match.group(2)), int(match.group(1)))
            return day, day + one
    except (ValueError, OverflowError):
        pass
    raise ValueError(f"Datum nicht verstanden: „{text}“")


def _stamp(day: dt.date) -> float:
    return dt.datetime.combine(day, dt.time()).timestamp()


def _split_operator(value: str) -> tuple[str, str]:
    for operator in (">=", "<=", ">", "<"):
        if value.startswith(operator):
            return operator, value[len(operator):]
    return "", value


def _apply_size(query: Query, value: str) -> None:
    if ".." in value:
        low, high = value.split("..", 1)
        query.size_min = parse_size(low) if low else None
        query.size_max = parse_size(high) if high else None
        return
    operator, rest = _split_operator(value)
    number = parse_size(rest)
    if operator == ">":
        query.size_min = number + 1
    elif operator == "<":
        query.size_max = number - 1
    elif operator == "<=":
        query.size_max = number
    else:
        query.size_min = number


def _apply_date(query: Query, value: str, today: dt.date) -> None:
    if ".." in value:
        low, high = value.split("..", 1)
        query.date_from = _stamp(_period(low, today)[0]) if low else None
        query.date_to = _stamp(_period(high, today)[1]) if high else None
        return
    operator, rest = _split_operator(value)
    first, after = _period(rest, today)
    if operator == ">":
        query.date_from = _stamp(after)
    elif operator == ">=":
        query.date_from = _stamp(first)
    elif operator == "<":
        query.date_to = _stamp(first)
    elif operator == "<=":
        query.date_to = _stamp(after)
    else:
        query.date_from, query.date_to = _stamp(first), _stamp(after)


def _tag_key(value: str, labels: dict) -> str | None:
    wanted = normalize(value)
    for color, label in labels.items():
        if normalize(label) == wanted:
            return color
    return ENGLISH_TAGS.get(wanted)


def apply_filter(query: Query, key: str, value: str, labels: dict, today: dt.date) -> None:
    if key == "ext":
        query.exts.update(normalize(e.lstrip("*").lstrip(".")) for e in value.split(",") if e.strip("*."))
    elif key == "kind":
        for item in value.split(","):
            kind = KINDS.get(normalize(item))
            if kind == "folder":
                query.only_dirs = True
            elif kind == "file":
                query.only_files = True
            elif kind:
                query.kinds.add(kind)
            elif item:
                query.errors.append(f"Unbekannter Typ: „{item}“")
    elif key == "tag":
        for item in value.split(","):
            color = _tag_key(item, labels)
            if color:
                query.tags.add(color)
            elif item:
                query.errors.append(f"Unbekannter Tag: „{item}“")
    elif key == "size":
        _apply_size(query, value)
    elif key == "date":
        _apply_date(query, value, today)
    elif key == "in":
        text = str(paths.home()) + value[1:] if value == "~" or value.startswith("~/") else value
        if not text.startswith("/"):
            text = os.path.join(str(paths.home()), text)
        query.in_paths.append(os.path.normpath(text))
    elif key == "path":
        query.path_terms.append(normalize(value))


def parse(text: str, labels: dict | None = None, today: dt.date | None = None) -> Query:
    labels = labels or {}
    today = today or dt.date.today()
    query = Query(text=text)
    for token in _TOKEN.findall(text):
        negated = token.startswith("-") and len(token) > 1
        if negated:
            token = token[1:]
        if token.startswith('"'):
            phrase = normalize(token.strip('"'))
            if phrase:
                (query.excludes if negated else query.phrases).append(phrase)
            continue
        prefix, separator, value = token.partition(":")
        key = KEYS.get(prefix.lower()) if separator else None
        if key and not negated:
            value = value.strip('"')
            if value:
                try:
                    apply_filter(query, key, value, labels, today)
                except (ValueError, OverflowError) as error:
                    query.errors.append(str(error))
            continue
        word = normalize(token)
        if negated:
            query.excludes.append(word)
        elif re.fullmatch(r"\*\.[^*?/]+", word):
            query.exts.add(word[2:])
        elif "*" in word or "?" in word:
            query.globs.append(word)
        else:
            query.terms.append(word)
    return query

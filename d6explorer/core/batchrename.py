"""Mehrere Dateien nach Regeln umbenennen."""
from __future__ import annotations

import os
import re
import secrets
from dataclasses import dataclass
from datetime import datetime

from ..safety import assert_writable
from ..util import fsutil
from ..util.format import display_name, format_count
from .fileops import FileJob, describe_error, hooks
from .undo import UndoRecord


@dataclass
class Rules:
    search: str = ""
    replace: str = ""
    regex: bool = False
    case_sensitive: bool = False
    pattern: str = ""
    start: int = 1
    step: int = 1
    case: str = ""  # "" | lower | upper | title
    prefix: str = ""
    suffix: str = ""
    keep_extension: bool = True


_PLACEHOLDER = re.compile(r"\{(name|ext|n|datum|ordner)(?::([^{}]*))?\}")


def _apply_pattern(rules: Rules, stem: str, extension: str, path: str, number: int) -> str:
    def fill(match: re.Match) -> str:
        key, spec = match.group(1), match.group(2)
        if key == "name":
            return stem
        if key == "ext":
            return extension.lstrip(".")
        if key == "ordner":
            return os.path.basename(os.path.dirname(path))
        if key == "n":
            if spec and not re.fullmatch(r"0?\d{0,3}d?", spec):
                raise ValueError(f"Ungültige Zahlenangabe: {spec}")
            return format(number, spec or "d")
        moment = datetime.fromtimestamp(os.lstat(path).st_mtime)
        return moment.strftime(spec or "%Y-%m-%d")

    return _PLACEHOLDER.sub(fill, rules.pattern)


def new_name(path: str, rules: Rules, number: int) -> str:
    """Reihenfolge: Suchen/Ersetzen, Muster, Groß/Klein, Präfix/Suffix."""
    name = os.path.basename(path)
    is_dir = os.path.isdir(path) and not os.path.islink(path)
    stem, extension = (name, "") if is_dir else fsutil.split_name(name)
    if not rules.keep_extension:
        stem, extension = name, ""
    if rules.search:
        needle = rules.search if rules.regex else re.escape(rules.search)
        replacement = rules.replace if rules.regex else rules.replace.replace("\\", "\\\\")
        stem = re.sub(needle, replacement, stem, flags=0 if rules.case_sensitive else re.IGNORECASE)
    if rules.pattern:
        current_extension = extension or os.path.splitext(name)[1]
        stem = _apply_pattern(rules, stem, current_extension, path, number)
    if rules.case == "lower":
        stem = stem.lower()
    elif rules.case == "upper":
        stem = stem.upper()
    elif rules.case == "title":
        stem = stem[:1].upper() + stem[1:].lower()
    return rules.prefix + stem + rules.suffix + extension


def plan(paths: list[str], rules: Rules) -> list[tuple[str, str, str | None]]:
    """[(alter Pfad, neuer Name, Fehlertext oder None)] in der Reihenfolge der Auswahl."""
    result: list[list] = []
    number = rules.start
    for path in paths:
        error = None
        try:
            name = new_name(path, rules, number)
        except (re.error, ValueError, OSError, IndexError) as problem:
            name, error = os.path.basename(path), f"Regel ungültig: {problem}"
        number += rules.step
        if error is None:
            error = fsutil.valid_filename(name, fsutil.mount_of(os.path.dirname(path)).fstype)
        result.append([path, name, error])
    targets: dict[str, int] = {}
    for path, name, _error in result:
        key = os.path.join(os.path.dirname(path), name)
        targets[key] = targets.get(key, 0) + 1
    # Nur Elemente, die wirklich umbenannt werden, geben ihren alten Namen frei.
    leaving = {path for path, name, _e in result if name != os.path.basename(path)}
    for row in result:
        path, name, error = row
        target = os.path.join(os.path.dirname(path), name)
        if error:
            continue
        if targets[target] > 1:
            row[2] = "Name wird mehrfach vergeben"
        elif target != path and os.path.lexists(target) and target not in leaving:
            row[2] = "Existiert bereits"
    return [tuple(row) for row in result]


def rename_two_phase(pairs: list[tuple[str, str]]) -> None:
    """Benennt zuerst alle auf Zwischennamen um, dann auf die Zielnamen.

    So funktionieren auch Tausche (a<->b). Bei Fehlern wird alles zurückgerollt.
    """
    for source, target in pairs:
        assert_writable(source, follow=False)
        assert_writable(target, follow=False)
    staged: list[tuple[str, str, str]] = []  # (Quelle, Zwischenname, Ziel)
    finished = 0
    try:
        for source, target in pairs:
            temporary = os.path.join(os.path.dirname(source), f".d6ren-{secrets.token_hex(6)}")
            fsutil.rename_noreplace(source, temporary)
            staged.append((source, temporary, target))
        for _source, temporary, target in staged:
            fsutil.rename_noreplace(temporary, target)
            finished += 1
    except OSError:
        for index in range(finished - 1, -1, -1):
            fsutil.rename_noreplace(staged[index][2], staged[index][1])
        for source, temporary, _target in reversed(staged):
            fsutil.rename_noreplace(temporary, source)
        raise
    # Tags erst über Zwischennamen umziehen, damit Tausche nicht vermischt werden.
    for source, temporary, _target in staged:
        hooks.moved(source, temporary)
    for _source, temporary, target in staged:
        hooks.moved(temporary, target)


class BatchRenameJob(FileJob):
    def __init__(self, entries: list[tuple[str, str, str | None]]):
        pairs = [(path, os.path.join(os.path.dirname(path), name))
                 for path, name, error in entries if not error and name != os.path.basename(path)]
        super().__init__(f"Benenne {format_count(len(pairs))} um")
        self.pairs = pairs
        self.has_errors = any(error for _p, _n, error in entries)

    def busy(self) -> list[str]:
        return [source for source, _target in self.pairs]

    def execute(self) -> None:
        if self.has_errors:
            self.error("Der Umbenennplan enthält Fehler")
            return
        try:
            rename_two_phase(self.pairs)
        except OSError as error:
            if "Testschutz" in str(error):
                raise
            name = display_name(os.path.basename(error.filename2 or error.filename or ""))
            self.error(f"Umbenennen abgebrochen und zurückgesetzt: {name} {describe_error(error)}")
            return
        self.results = [target for _source, target in self.pairs]
        self.summary = f"{format_count(len(self.pairs))} umbenannt"
        if self.pairs:
            self.undo = UndoRecord("rename", [(target, source, os.lstat(target).st_mtime_ns)
                                              for source, target in self.pairs], self.summary)

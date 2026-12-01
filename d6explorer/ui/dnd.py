"""Drag & Drop: Aktion bestimmen und sinnlose Ablagen aussortieren."""
from __future__ import annotations

import os

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QMenu

from ..core.fileops import CopyJob, LinkJob, MoveJob
from . import icons


def same_filesystem(source: str, destination: str) -> bool:
    try:
        return os.lstat(os.path.dirname(source)).st_dev == os.stat(destination).st_dev
    except OSError:
        return False


def determine_action(sources: list[str], destination: str, modifiers) -> str:
    """"move" | "copy" | "link" nach Tasten bzw. Dateisystem."""
    control = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
    shift = bool(modifiers & Qt.KeyboardModifier.ShiftModifier)
    if control and shift:
        return "link"
    if shift:
        return "move"
    if control:
        return "copy"
    return "move" if all(same_filesystem(s, destination) for s in sources) else "copy"


def usable_sources(sources: list[str], destination: str) -> list[str]:
    """Ablegen auf sich selbst oder in den eigenen Ordner bewirkt nichts."""
    target = os.path.realpath(destination)
    return [s for s in sources
            if os.path.lexists(s) and os.path.abspath(s) != os.path.abspath(destination)
            and os.path.realpath(os.path.dirname(os.path.abspath(s))) != target]


def ask_action(parent, position: QPoint) -> str | None:
    menu = QMenu(parent)
    choices = (("move", "Hierher verschieben", "go-jump"), ("copy", "Hierher kopieren", "edit-copy"),
               ("link", "Hierher verknüpfen", "insert-link"))
    actions = {}
    for key, label, icon_name in choices:
        actions[menu.addAction(icons.icon(icon_name), label)] = key
    menu.addSeparator()
    menu.addAction(icons.icon("dialog-cancel"), "Abbrechen")
    return actions.get(menu.exec(position))


def job_for(action: str, sources: list[str], destination: str):
    return {"move": MoveJob, "copy": CopyJob, "link": LinkJob}[action](sources, destination)

"""Testschutz: Mit D6X_TEST_ROOT darf nur innerhalb dieses Ordners geschrieben werden."""
from __future__ import annotations

import os
from pathlib import Path


def test_root() -> str | None:
    """Aufgelöster Testordner oder None, wenn kein Testbetrieb."""
    root = os.environ.get("D6X_TEST_ROOT")
    return os.path.realpath(root) if root else None


def is_allowed(path: str | Path, follow: bool = True) -> bool:
    """Prüft, ob ein Schreibzugriff auf ``path`` erlaubt ist.

    ``follow=False`` bewertet eine Verknüpfung selbst (Löschen, Umbenennen) und
    nicht ihr Ziel.
    """
    root = test_root()
    if root is None:
        return True
    text = os.path.abspath(os.fspath(path))
    if follow:
        resolved = os.path.realpath(text)
    else:
        resolved = os.path.join(os.path.realpath(os.path.dirname(text)), os.path.basename(text))
    return resolved == root or resolved.startswith(root.rstrip("/") + "/")


def assert_writable(path: str | Path, follow: bool = True) -> None:
    """Wirft PermissionError, wenn der Testschutz den Schreibzugriff verbietet."""
    if not is_allowed(path, follow):
        raise PermissionError(f"Testschutz: Schreibzugriff außerhalb von D6X_TEST_ROOT: {os.fspath(path)!r}")

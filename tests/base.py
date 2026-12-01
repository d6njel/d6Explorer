"""Gemeinsame Basis aller Tests: nur im Wegwerf-Verzeichnis arbeiten."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _check_environment() -> str:
    """Bricht den gesamten Lauf ab, wenn nicht in einer Testumgebung gestartet."""
    test_root = os.environ.get("D6X_TEST_ROOT")
    home = os.environ.get("HOME", "")
    if not test_root or not os.path.realpath(home).startswith(os.path.realpath(test_root) + "/"):
        sys.stderr.write("Abbruch: Tests nur über tests/run_tests.sh starten (HOME muss unter D6X_TEST_ROOT liegen).\n")
        os._exit(2)
    return os.path.realpath(test_root)


TEST_ROOT = _check_environment()


def app():
    """Eine QApplication für alle Tests."""
    from PySide6.QtWidgets import QApplication

    instance = QApplication.instance()
    if instance is None:
        instance = QApplication(["d6explorer-test"])
    return instance


def wait_until(condition, timeout: float = 10.0) -> bool:
    """Verarbeitet Qt-Ereignisse, bis die Bedingung erfüllt ist."""
    import time

    application = app()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        application.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    application.processEvents()
    return bool(condition())


class SafeTestCase(unittest.TestCase):
    """Jeder Test erhält ein eigenes Unterverzeichnis in D6X_TEST_ROOT."""

    def setUp(self):
        _check_environment()
        app()
        self.tmp = Path(tempfile.mkdtemp(prefix="case-", dir=TEST_ROOT))
        self.addCleanup(self._remove_tmp)

    def _remove_tmp(self):
        for current, folders, _files in os.walk(self.tmp):
            for folder in folders:
                path = os.path.join(current, folder)
                if not os.path.islink(path):
                    os.chmod(path, 0o700)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_tree(self, spec: dict, base: Path | None = None) -> Path:
        """spec: {"ordner": {...}, "datei.txt": "inhalt" | bytes, "link": ("->", ziel)}"""
        base = base or self.tmp
        base.mkdir(parents=True, exist_ok=True)
        for name, content in spec.items():
            path = base / name
            if isinstance(content, dict):
                self.make_tree(content, path)
            elif isinstance(content, tuple):
                os.symlink(content[1], path)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content.encode() if isinstance(content, str) else content)
        return base

    def read(self, path) -> str:
        return Path(path).read_text()

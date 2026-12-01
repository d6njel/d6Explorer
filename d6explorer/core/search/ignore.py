"""Ordner, die weder indexiert noch durchsucht werden."""
from __future__ import annotations

import fnmatch
import os

from ... import paths

SYSTEM_DIRS = ("/proc", "/sys", "/dev", "/run", "/tmp", "/var/tmp", "/var/cache")
OWN_FILES = (".d6x-", ".d6part-", ".d6ren-")


class IgnoreRules:
    """Muster ohne "/" gelten für Ordnernamen, mit "/" für Pfade relativ zum Home."""

    def __init__(self, patterns: list[str], home: str | None = None):
        self.home = os.path.normpath(home or str(paths.home()))
        self.names = [p for p in patterns if "/" not in p]
        self.relative = [p.strip("/").split("/") for p in patterns if "/" in p]

    def ignored_dir(self, path: str, name: str) -> bool:
        if path in SYSTEM_DIRS:
            return True
        if any(fnmatch.fnmatchcase(name, pattern) for pattern in self.names):
            return True
        if self.relative and path.startswith(self.home + "/"):
            parts = path[len(self.home) + 1:].split("/")
            for pattern in self.relative:
                if len(pattern) == len(parts) and all(map(fnmatch.fnmatchcase, parts, pattern)):
                    return True
        return False

    @staticmethod
    def ignored_file(name: str) -> bool:
        return name.startswith(OWN_FILES)

    def excludes_path(self, root: str, path: str) -> bool:
        """Liegt ``path`` (unterhalb von ``root``) in einem ignorierten Ordner?"""
        relative = os.path.relpath(path, root)
        if relative == ".":
            return False
        current = root
        for part in relative.split("/"):
            current = os.path.join(current, part)
            if self.ignored_dir(current, part):
                return True
        return False

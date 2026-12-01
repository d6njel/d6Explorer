"""Ein Ort, den ein Tab anzeigen kann."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from urllib.parse import quote, unquote_to_bytes, urlsplit

from .. import paths
from ..util.format import display_name

NETWORK_SCHEMES = ("smb", "sftp", "ftp", "ftps", "dav", "davs", "nfs")


def file_uri(path: str) -> str:
    """Verlustfreie file://-Adresse, auch für Namen mit ungültigem UTF-8."""
    return "file://" + quote(os.fsencode(path), safe="/")


def path_from_uri(uri: str) -> str | None:
    """Lokaler Pfad aus file://-Adresse oder absolutem Pfad; sonst None."""
    if uri.startswith("file:"):
        parts = urlsplit(uri)
        if parts.netloc not in ("", "localhost"):
            return None
        # "?" und "#" sind in korrekt kodierten Adressen als %3F/%23 enthalten.
        raw = uri[len("file:"):]
        if raw.startswith("//"):
            raw = raw[2:]
            raw = raw[raw.find("/"):] if "/" in raw else "/"
        path = os.fsdecode(unquote_to_bytes(os.fsencode(raw)))
        return os.path.normpath(path) if path.startswith("/") else None
    if uri.startswith("/"):
        return os.path.normpath(uri)
    return None


@dataclass(frozen=True)
class Location:
    scheme: str
    path: str = ""

    @staticmethod
    def file(path) -> "Location":
        text = os.path.normpath(os.fspath(path))
        if text.startswith("//"):
            text = "/" + text.lstrip("/")
        return Location("file", text)

    @staticmethod
    def search(text: str, scope: str = "folder", root: str = "") -> "Location":
        return Location("search", json.dumps({"q": text, "scope": scope, "root": root}))

    @property
    def is_file(self) -> bool:
        return self.scheme == "file"

    def search_params(self) -> dict:
        try:
            return json.loads(self.path)
        except ValueError:
            return {"q": "", "scope": "folder", "root": ""}

    @staticmethod
    def parse(text: str, base: str | None = None) -> "Location":
        value = text.strip()
        if not value:
            return Location.file(base or str(paths.home()))
        lower = value.lower()
        if lower.startswith("trash:"):
            return Location("trash")
        if lower.startswith("tag:"):
            return Location("tag", lower[4:].strip("/"))
        if lower.startswith("recent:"):
            return Location("recent")
        if lower.startswith("network:"):
            return Location("network")
        scheme = urlsplit(value).scheme.lower() if "://" in value else ""
        if scheme in NETWORK_SCHEMES:
            return Location("network", value)
        if lower.startswith("file:"):
            path = path_from_uri(value)
            return Location.file(path or "/")
        if value == "~" or value.startswith("~/"):
            value = str(paths.home()) + value[1:]
        if not value.startswith("/"):
            value = os.path.join(base or str(paths.home()), value)
        return Location.file(value)

    def display_name(self) -> str:
        if self.scheme == "file":
            if self.path == str(paths.home()):
                return "Persönlicher Ordner"
            return display_name(os.path.basename(self.path) or "/")
        if self.scheme == "tag":
            return f"Tag: {self.path}"
        return {"trash": "Papierkorb", "search": "Suche", "network": "Netzwerk",
                "recent": "Zuletzt verwendet"}.get(self.scheme, self.scheme)

    def to_uri(self) -> str:
        if self.scheme == "file":
            return file_uri(self.path)
        if self.scheme == "trash":
            return "trash:/"
        if self.scheme == "tag":
            return "tag:" + self.path
        if self.scheme == "network" and self.path:
            return self.path
        return self.scheme + ":"

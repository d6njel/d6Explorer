"""Kopieren und Ausschneiden, verträglich mit Dolphin und Nautilus."""
from __future__ import annotations

from PySide6.QtCore import QByteArray, QMimeData, QUrl
from PySide6.QtGui import QGuiApplication

from ..util.format import display_name
from .location import file_uri, path_from_uri

GNOME = "x-special/gnome-copied-files"
KDE_CUT = "application/x-kde-cutselection"
URI_LIST = "text/uri-list"


def build_mime(paths: list[str], cut: bool) -> QMimeData:
    """Auch für Drag & Drop verwendet; Adressen werden verlustfrei kodiert."""
    uris = [file_uri(p) for p in paths]
    data = QMimeData()
    data.setData(URI_LIST, QByteArray(("\r\n".join(uris) + "\r\n").encode("ascii")))
    data.setText("\n".join(display_name(p) for p in paths))
    data.setData(GNOME, QByteArray((("cut\n" if cut else "copy\n") + "\n".join(uris)).encode("ascii")))
    data.setData(KDE_CUT, QByteArray(b"1" if cut else b"0"))
    return data


def paths_from_mime(data: QMimeData | None) -> list[str]:
    """Lokale Pfade aus Zwischenablage oder Drag-Daten; fremde Adressen entfallen."""
    if data is None:
        return []
    uris: list[str] = []
    if data.hasFormat(GNOME):
        lines = bytes(data.data(GNOME)).decode("utf-8", "surrogateescape").splitlines()
        uris = lines[1:]
    if not uris and data.hasFormat(URI_LIST):
        raw = bytes(data.data(URI_LIST)).decode("utf-8", "surrogateescape")
        uris = [line for line in raw.splitlines() if line and not line.startswith("#")]
    if not uris and data.hasUrls():
        uris = [bytes(u.toEncoded()).decode("ascii", "replace") for u in data.urls() if u.isLocalFile()]
    result = []
    for uri in uris:
        uri = uri.strip().rstrip("\0")
        path = path_from_uri(uri) if uri.startswith("file:") else None
        if path is None and uri.startswith("file:"):
            url = QUrl(uri)
            path = url.toLocalFile() if url.isLocalFile() else None
        if path:
            result.append(path)
    return result


def is_cut(data: QMimeData | None) -> bool:
    if data is None:
        return False
    if data.hasFormat(KDE_CUT):
        return bytes(data.data(KDE_CUT)).startswith(b"1")
    return data.hasFormat(GNOME) and bytes(data.data(GNOME)).startswith(b"cut")


def set_files(paths: list[str], cut: bool) -> None:
    QGuiApplication.clipboard().setMimeData(build_mime(paths, cut))


def get_files() -> tuple[list[str], bool] | None:
    data = QGuiApplication.clipboard().mimeData()
    paths = paths_from_mime(data)
    return (paths, is_cut(data)) if paths else None


def clear() -> None:
    QGuiApplication.clipboard().clear()

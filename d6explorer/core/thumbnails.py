"""Vorschaubilder: freedesktop-Cache lesen, sonst selbst erzeugen (nur eigener Cache)."""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import subprocess
import threading
from collections import deque
from pathlib import Path
from urllib.parse import quote

from PySide6.QtCore import QObject, QSize, Qt, Signal
from PySide6.QtGui import QImage, QImageReader, QPainter
from PySide6.QtSvg import QSvgRenderer

from .. import paths
from ..safety import assert_writable
from ..util import fsutil, proc
from . import mime

log = logging.getLogger(__name__)
THREADS = 4


def thumbnail_uri(path: str) -> str:
    """Kodierung wie bei GLib/KDE, damit deren Cache gefunden wird."""
    return "file://" + quote(os.fsencode(path), safe="/!$&'()*+,;=:@-._~")


def load_thumbnail(path: str, mtime: float, size: int, cache: Path | None = None) -> QImage:
    """Darf in Threads laufen (nur QImage). Leeres Bild, wenn nicht möglich."""
    digest = hashlib.md5(thumbnail_uri(path).encode("ascii")).hexdigest()
    stamp = str(int(mtime))
    bucket = 128 if size <= 128 else 256
    for folder in ("large", "normal") if bucket > 128 else ("normal", "large"):
        candidate = paths.xdg_cache_home() / "thumbnails" / folder / f"{digest}.png"
        if candidate.is_file():
            image = QImage(str(candidate))
            if not image.isNull() and image.text("Thumb::MTime") == stamp:
                return image
    own = (cache or paths.cache_dir() / "thumbs") / f"{digest}_{bucket}.png"
    if own.is_file():
        image = QImage(str(own))
        if not image.isNull() and image.text("Thumb::MTime") == stamp:
            return image
    image = _render(path, bucket)
    if not image.isNull():
        try:
            assert_writable(own)
            own.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            image.setText("Thumb::MTime", stamp)
            image.save(str(own), "PNG")
        except OSError:
            log.debug("Vorschaubild nicht speicherbar", exc_info=True)
    return image


def _video_frame(path: str, size: int) -> QImage:
    """Ein Standbild aus dem Video, mit ffmpeg."""
    tool = shutil.which("ffmpeg")
    if not tool:
        return QImage()
    scale = f"thumbnail=30,scale={size}:{size}:force_original_aspect_ratio=decrease"
    # Erst bei Sekunde 5 (Anfänge sind oft schwarz), bei kürzeren Videos von vorn.
    for start in ("5", "0"):
        command = [tool, "-nostdin", "-v", "error", "-threads", "1", "-ss", start,
                   # Nur lokale Dateien: ein präpariertes Video darf nichts aus dem Netz laden.
                   "-protocol_whitelist", "file,pipe", "-i", "file:" + path,
                   "-map", "0:V:0", "-frames:v", "1", "-vf", scale,
                   "-f", "image2pipe", "-c:v", "png", "pipe:1"]
        try:
            result = subprocess.run(command, capture_output=True, timeout=15, check=False,
                                    env=proc.host_env())
        except (OSError, subprocess.TimeoutExpired):
            return QImage()
        image = QImage.fromData(result.stdout, "PNG")
        if not image.isNull():
            return image
    return QImage()


def _render(path: str, size: int) -> QImage:
    if path.lower().endswith((".svg", ".svgz")):
        renderer = QSvgRenderer(path)
        if not renderer.isValid():
            return QImage()
        wanted = renderer.defaultSize()
        if wanted.isEmpty():
            wanted = QSize(size, size)
        wanted.scale(size, size, Qt.AspectRatioMode.KeepAspectRatio)
        image = QImage(wanted, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        renderer.render(painter)
        painter.end()
        return image
    if mime.database().mimeTypeForFile(path, mime.QMimeDatabase.MatchMode.MatchExtension).name().startswith("video/"):
        return _video_frame(path, size)
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    original = reader.size()
    if original.isValid() and (original.width() > size or original.height() > size):
        reader.setScaledSize(original.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio))
    return reader.read()


class ThumbnailLoader(QObject):
    """Neueste Anfragen zuerst, damit sichtbare Elemente sofort erscheinen."""

    ready = Signal(object, object)  # Pfad, QImage

    def __init__(self, settings, parent: QObject | None = None):
        super().__init__(parent)
        self.settings = settings
        self._stack: deque = deque()
        self._queued: set[str] = set()
        self._condition = threading.Condition()
        self._threads: list[threading.Thread] = []
        self._stopped = False

    def wants(self, entry) -> bool:
        if not self.settings.get("thumbnails") or entry.is_dir or entry.extra.get("pseudo"):
            return False
        kind = mime.entry_mime(entry)
        if entry.size == 0 or not kind.startswith(("image/", "video/")):
            return False
        # Die Größengrenze gilt nur für Bilder: von Videos wird nur ein Einzelbild gelesen.
        if kind.startswith("image/") and entry.size > self.settings.get("thumb_max_mb") * 1_000_000:
            return False
        return not fsutil.is_network_fs(entry.path)

    def request(self, path: str, mtime: float, size: int) -> None:
        with self._condition:
            if self._stopped or path in self._queued:
                return
            self._queued.add(path)
            self._stack.append((path, mtime, size))
            if len(self._threads) < THREADS:
                thread = threading.Thread(target=self._work, daemon=True, name="thumbnail")
                self._threads.append(thread)
                thread.start()
            self._condition.notify()

    def clear(self) -> None:
        """Offene Anfragen verwerfen (Ordnerwechsel)."""
        with self._condition:
            self._stack.clear()
            self._queued.clear()

    def stop(self) -> None:
        with self._condition:
            self._stopped = True
            self._stack.clear()
            self._condition.notify_all()
        for thread in self._threads:
            thread.join(1.0)

    def _work(self) -> None:
        while True:
            with self._condition:
                while not self._stack and not self._stopped:
                    self._condition.wait()
                if self._stopped:
                    return
                path, mtime, size = self._stack.pop()
            try:
                image = load_thumbnail(path, mtime, size)
            except Exception:
                log.debug("Vorschaubild fehlgeschlagen", exc_info=True)
                image = QImage()
            with self._condition:
                self._queued.discard(path)
                if self._stopped:
                    return
            try:
                self.ready.emit(path, image)
            except RuntimeError:
                return

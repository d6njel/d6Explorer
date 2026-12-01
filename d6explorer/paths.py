"""XDG-Pfade, Benutzerordner und Ablageorte der App."""
from __future__ import annotations

import os
import re
from pathlib import Path

from . import APP_ID

USER_DIR_KEYS = {
    "desktop": ("XDG_DESKTOP_DIR", "DesktopLocation"),
    "documents": ("XDG_DOCUMENTS_DIR", "DocumentsLocation"),
    "downloads": ("XDG_DOWNLOAD_DIR", "DownloadLocation"),
    "pictures": ("XDG_PICTURES_DIR", "PicturesLocation"),
    "videos": ("XDG_VIDEOS_DIR", "MoviesLocation"),
    "music": ("XDG_MUSIC_DIR", "MusicLocation"),
    "templates": ("XDG_TEMPLATES_DIR", "TemplatesLocation"),
    "publicshare": ("XDG_PUBLICSHARE_DIR", "PublicShareLocation"),
}


def home() -> Path:
    return Path(os.environ.get("HOME") or os.path.expanduser("~"))


def _xdg(variable: str, fallback: str) -> Path:
    value = os.environ.get(variable, "")
    if value and os.path.isabs(value):
        return Path(value)
    return home() / fallback


def xdg_config_home() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config")


def xdg_data_home() -> Path:
    return _xdg("XDG_DATA_HOME", ".local/share")


def xdg_cache_home() -> Path:
    return _xdg("XDG_CACHE_HOME", ".cache")


def xdg_data_dirs() -> list[Path]:
    value = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    return [Path(p) for p in value.split(":") if p]


def _ensure(path: Path) -> Path:
    from .safety import assert_writable

    if not path.is_dir():
        assert_writable(path)
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def config_dir() -> Path:
    return _ensure(xdg_config_home() / APP_ID)


def data_dir() -> Path:
    return _ensure(xdg_data_home() / APP_ID)


def cache_dir() -> Path:
    return _ensure(xdg_cache_home() / APP_ID)


def trash_home() -> Path:
    return xdg_data_home() / "Trash"


def user_dirs() -> dict[str, Path]:
    """Existierende Benutzerordner (Arbeitsfläche, Dokumente, ...)."""
    configured: dict[str, str] = {}
    try:
        text = (xdg_config_home() / "user-dirs.dirs").read_text(encoding="utf-8", errors="surrogateescape")
        for match in re.finditer(r'^\s*(XDG_\w+_DIR)="((?:[^"\\]|\\.)*)"', text, re.MULTILINE):
            configured[match.group(1)] = re.sub(r"\\(.)", r"\1", match.group(2))
    except OSError:
        pass
    result: dict[str, Path] = {}
    for key, (variable, standard) in USER_DIR_KEYS.items():
        value = configured.get(variable)
        if value:
            value = value.replace("$HOME", str(home()))
            path = Path(value)
        else:
            from PySide6.QtCore import QStandardPaths

            location = getattr(QStandardPaths.StandardLocation, standard)
            text = QStandardPaths.writableLocation(location)
            if not text:
                continue
            path = Path(text)
        # Ein auf $HOME zeigender Eintrag bedeutet "abgeschaltet".
        if path != home() and path.is_dir():
            result[key] = path
    return result

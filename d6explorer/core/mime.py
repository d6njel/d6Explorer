"""Dateitypen, Icons, Kategorien, Standard-Programme und "Öffnen mit"."""
from __future__ import annotations

import configparser
import logging
import os
import stat
import shlex
import threading
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QMimeDatabase, QUrl

from .. import paths
from ..util import proc

log = logging.getLogger(__name__)
_local = threading.local()

ARCHIVE_MIMES = {
    "application/zip", "application/x-7z-compressed", "application/vnd.rar", "application/x-rar",
    "application/x-tar", "application/gzip", "application/x-bzip2", "application/x-xz", "application/zstd",
    "application/x-compressed-tar", "application/x-bzip-compressed-tar", "application/x-xz-compressed-tar",
    "application/x-zstd-compressed-tar", "application/x-cd-image", "application/vnd.ms-cab-compressed",
    "application/x-lzma", "application/x-java-archive", "application/java-archive", "application/x-rpm",
    "application/vnd.debian.binary-package", "application/x-deb", "application/x-cbz", "application/x-cbr",
    "application/vnd.comicbook+zip", "application/vnd.comicbook-rar",
}
DOCUMENT_MIMES = {
    "application/pdf", "application/rtf", "application/msword", "application/vnd.ms-excel",
    "application/vnd.ms-powerpoint", "application/epub+zip",
}
CODE_MIMES = {
    "application/json", "application/xml", "application/javascript", "application/x-shellscript",
    "text/x-python", "text/x-python3", "text/x-csrc", "text/x-chdr", "text/x-c++src", "text/x-c++hdr",
    "text/javascript", "text/html", "text/css", "application/x-yaml", "application/yaml", "application/toml",
    "text/x-java", "text/rust", "text/x-go", "application/x-php",
}


def database() -> QMimeDatabase:
    db = getattr(_local, "db", None)
    if db is None:
        db = _local.db = QMimeDatabase()
    return db


def mime_for(path: str, is_dir: bool | None = None, content: bool = False) -> str:
    """MIME-Typ; ohne ``content`` nur nach dem Namen (schnell, keine Dateizugriffe)."""
    if is_dir if is_dir is not None else os.path.isdir(path):
        return "inode/directory"
    mode = QMimeDatabase.MatchMode.MatchDefault if content else QMimeDatabase.MatchMode.MatchExtension
    clean = path.encode("utf-8", "replace").decode("utf-8")
    return database().mimeTypeForFile(clean, mode).name()


def entry_mime(entry) -> str:
    if not entry.mime:
        entry.mime = mime_for(entry.path, entry.is_dir)
    return entry.mime


def comment(mime: str) -> str:
    if mime == "inode/directory":
        return "Ordner"
    found = database().mimeTypeForName(mime)
    return (found.comment() if found.isValid() else "") or mime


def category(mime: str) -> str:
    if mime == "inode/directory":
        return "folder"
    if mime in ARCHIVE_MIMES:
        return "archive"
    major = mime.split("/")[0]
    if major in ("image", "video", "audio"):
        return major
    if mime in CODE_MIMES:
        return "code"
    if mime in DOCUMENT_MIMES or mime.startswith("application/vnd.oasis.opendocument") \
            or mime.startswith("application/vnd.openxmlformats"):
        return "document"
    if major == "text":
        return "text"
    return "other"


def special_folders() -> dict[str, str]:
    """Pfad -> Icon-Name für Benutzerordner."""
    names = {"desktop": "user-desktop", "documents": "folder-documents", "downloads": "folder-download",
             "pictures": "folder-pictures", "videos": "folder-videos", "music": "folder-music",
             "templates": "folder-templates", "publicshare": "folder-publicshare"}
    result = {str(path): names[key] for key, path in paths.user_dirs().items()}
    result[str(paths.home())] = "user-home"
    result[str(paths.trash_home())] = "user-trash"
    return result


def icon_name(entry, specials: dict[str, str] | None = None) -> str:
    if entry.extra.get("icon"):
        return entry.extra["icon"]
    if not entry.is_dir and entry.name.endswith(".desktop"):
        own = launcher_icon(entry.path)
        if own:
            return own
    if entry.is_dir:
        return (specials if specials is not None else special_folders()).get(entry.path, "folder")
    found = database().mimeTypeForName(entry_mime(entry))
    if found.isValid():
        return found.iconName() or found.genericIconName() or "text-x-generic"
    return "text-x-generic"


def launcher_icon(path: str) -> str:
    """Symbol einer Programmverknüpfung (Icon= in der .desktop-Datei): Themenname oder Bildpfad."""
    try:
        info = os.stat(path)
    except (OSError, ValueError):
        return ""
    # Nur kleine, normale Dateien lesen (keine Pipes oder Gerätedateien).
    if not stat.S_ISREG(info.st_mode) or info.st_size > 256 * 1024:
        return ""
    return _launcher_icon(path, info.st_mtime_ns)


@lru_cache(maxsize=512)
def _launcher_icon(path: str, mtime_ns: int) -> str:
    parser = _read(Path(path))
    if parser is None or "Desktop Entry" not in parser:
        return ""
    name = parser["Desktop Entry"].get("Icon", "").strip()
    if name.startswith("/"):
        return name if os.path.isfile(name) else ""
    stem, extension = os.path.splitext(name)
    return stem if extension.lower() in (".png", ".svg", ".xpm") else name


def generic_icon_name(mime: str) -> str:
    found = database().mimeTypeForName(mime)
    return found.genericIconName() if found.isValid() else "text-x-generic"


# ---------------------------------------------------------------- Programme

@dataclass(frozen=True)
class DesktopApp:
    id: str
    name: str
    icon: str
    path: str
    exec: str = ""


def application_dirs() -> list[Path]:
    result = [paths.xdg_data_home() / "applications"]
    result += [base / "applications" for base in paths.xdg_data_dirs()]
    return result


def _parser() -> configparser.ConfigParser:
    parser = configparser.ConfigParser(interpolation=None, strict=False, delimiters=("=",),
                                       comment_prefixes=("#",), empty_lines_in_values=False)
    parser.optionxform = str
    return parser


def _read(path: Path) -> configparser.ConfigParser | None:
    parser = _parser()
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            parser.read_file(handle)
    except (OSError, configparser.Error):
        return None
    return parser


def load_app(app_id: str) -> DesktopApp | None:
    for directory in application_dirs():
        candidates = [directory / app_id]
        if "-" in app_id:
            candidates.append(directory / app_id.replace("-", "/", 1))
        for candidate in candidates:
            if not candidate.is_file():
                continue
            parser = _read(candidate)
            if parser is None or "Desktop Entry" not in parser:
                return None
            data = parser["Desktop Entry"]
            if data.get("Hidden", "").lower() == "true" or not data.get("Exec"):
                return None
            name = data.get("Name[de_DE]") or data.get("Name[de]") or data.get("Name") or app_id
            app = DesktopApp(app_id, name, data.get("Icon", ""), str(candidate), data.get("Exec", ""))
            if data.get("NoDisplay", "").lower() == "true" and not data.get("MimeType"):
                return None
            return app
    return None


def _mimeapps_files() -> list[Path]:
    result = [paths.xdg_config_home() / "mimeapps.list"]
    result += [Path(p) / "mimeapps.list" for p in (os.environ.get("XDG_CONFIG_DIRS") or "/etc/xdg").split(":") if p]
    result += [directory / "mimeapps.list" for directory in application_dirs()]
    return result


def _split(value: str) -> list[str]:
    return [item.strip() for item in value.split(";") if item.strip()]


def _associations(mime: str) -> tuple[list[str], list[str], set[str]]:
    """(Standard-IDs, zugeordnete IDs, entfernte IDs) für einen Typ."""
    defaults: list[str] = []
    added: list[str] = []
    removed: set[str] = set()
    for path in _mimeapps_files():
        parser = _read(path)
        if parser is None:
            continue
        if parser.has_option("Default Applications", mime):
            defaults += _split(parser.get("Default Applications", mime))
        if parser.has_option("Added Associations", mime):
            added += _split(parser.get("Added Associations", mime))
        if parser.has_option("Removed Associations", mime):
            removed.update(_split(parser.get("Removed Associations", mime)))
    for directory in application_dirs():
        parser = _read(directory / "mimeinfo.cache")
        if parser is not None and parser.has_option("MIME Cache", mime):
            added += _split(parser.get("MIME Cache", mime))
    return defaults, added, removed


def _mime_chain(mime: str) -> list[str]:
    chain = [mime]
    found = database().mimeTypeForName(mime)
    if found.isValid():
        chain += [m for m in found.parentMimeTypes() if m != "application/octet-stream"]
    return chain


def apps_for(mime: str) -> list[DesktopApp]:
    result: list[DesktopApp] = []
    seen: set[str] = set()
    for current in _mime_chain(mime):
        defaults, added, removed = _associations(current)
        for app_id in defaults + added:
            if app_id in seen or app_id in removed:
                continue
            seen.add(app_id)
            app = load_app(app_id)
            if app:
                result.append(app)
    return result


def default_app(mime: str) -> DesktopApp | None:
    for current in _mime_chain(mime):
        defaults, added, removed = _associations(current)
        for app_id in defaults + added:
            if app_id not in removed:
                app = load_app(app_id)
                if app:
                    return app
    return None


def all_apps() -> list[DesktopApp]:
    result: dict[str, DesktopApp] = {}
    for directory in application_dirs():
        if not directory.is_dir():
            continue
        for item in directory.glob("*.desktop"):
            if item.name in result:
                continue
            parser = _read(item)
            if parser is None or "Desktop Entry" not in parser:
                continue
            data = parser["Desktop Entry"]
            if data.get("NoDisplay", "").lower() == "true" or data.get("Type", "Application") != "Application":
                continue
            app = load_app(item.name)
            if app:
                result[item.name] = app
    return sorted(result.values(), key=lambda a: a.name.casefold())


def set_default_app(app_id: str, mime: str) -> bool:
    """Nur nach ausdrücklichem Klick des Nutzers aufrufen."""
    from ..safety import assert_writable

    assert_writable(paths.xdg_config_home() / "mimeapps.list")
    tool = proc.which("xdg-mime")
    if not tool:
        return False
    return proc.run([tool, "default", app_id, mime]).returncode == 0


def open_default(files: list[str]) -> bool:
    """Dateien mit dem Standardprogramm öffnen. Ordner werden nie hierüber geöffnet."""
    from PySide6.QtGui import QDesktopServices

    success = True
    for path in files:
        if os.path.isdir(path):
            continue
        # Aus der AppImage heraus bekommt xdg-open die ursprüngliche Umgebung.
        direct = proc.in_appimage() and proc.which("xdg-open") is not None
        try:
            path.encode("utf-8")
        except UnicodeEncodeError:
            direct = True
        if direct:
            opened = proc.spawn_detached("xdg-open", [path.encode("utf-8", "replace").decode()])
        else:
            opened = QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        success = success and bool(opened)
    return success


def command_for(app: DesktopApp, files: list[str]) -> list[str]:
    """Ersetzt die Feldcodes der Exec-Zeile."""
    from .location import file_uri

    result: list[str] = []
    used = False
    for token in shlex.split(app.exec):
        if token in ("%f", "%u"):
            result.append(files[0] if token == "%f" else file_uri(files[0]))
            used = True
        elif token in ("%F", "%U"):
            result.extend(files if token == "%F" else [file_uri(f) for f in files])
            used = True
        elif token in ("%i", "%c", "%k"):
            continue
        else:
            result.append(token.replace("%%", "%"))
    if not used:
        result.extend(files)
    return result


def open_with(app: DesktopApp, files: list[str]) -> bool:
    gio = proc.which("gio")
    if gio and app.path:
        return proc.spawn_detached(gio, ["launch", app.path, *files])
    command = command_for(app, files)
    return proc.spawn_detached(command[0], command[1:])


# Programm und Argumente; {} wird durch den Ordner ersetzt.
TERMINALS = (
    ("xdg-terminal-exec", ()),
    ("konsole", ("--workdir", "{}")),
    ("gnome-terminal", ("--working-directory={}",)),
    ("ptyxis", ("--new-window", "--working-directory={}")),
    ("kgx", ("--working-directory={}",)),
    ("xfce4-terminal", ("--working-directory={}",)),
    ("mate-terminal", ("--working-directory={}",)),
    ("lxterminal", ("--working-directory={}",)),
    ("kitty", ("--directory", "{}")),
    ("alacritty", ("--working-directory", "{}")),
    ("wezterm", ("start", "--cwd", "{}")),
    ("foot", ("-D", "{}")),
    ("x-terminal-emulator", ()),
    ("xterm", ()),
)


def terminal_commands(directory: str, desktop: str | None = None) -> list[list[str]]:
    """Vorhandene Terminals, das zur Arbeitsumgebung passende zuerst."""
    if desktop is None:
        desktop = os.environ.get("XDG_CURRENT_DESKTOP", "")
    names = desktop.upper().split(":")
    preferred: tuple[str, ...] = ()
    if "KDE" in names:
        preferred = ("konsole",)
    elif "GNOME" in names:
        preferred = ("ptyxis", "kgx", "gnome-terminal")
    ordered = sorted(TERMINALS, key=lambda item: preferred.index(item[0]) if item[0] in preferred
                     else len(preferred))
    return [[name, *(argument.replace("{}", directory) for argument in arguments)]
            for name, arguments in ordered if proc.which(name)]


def open_terminal(directory: str) -> bool:
    return any(proc.spawn_detached(command[0], command[1:], directory)
               for command in terminal_commands(directory))

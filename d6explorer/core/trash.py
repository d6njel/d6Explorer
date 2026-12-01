"""Papierkorb nach der freedesktop-Spezifikation 1.0."""
from __future__ import annotations

import errno
import logging
import os
import shutil
import stat
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, unquote_to_bytes

from .. import paths
from ..safety import assert_writable, is_allowed
from ..util import fsutil

log = logging.getLogger(__name__)

PSEUDO_FSTYPES = {"proc", "sysfs", "devtmpfs", "devpts", "tmpfs", "cgroup", "cgroup2", "securityfs", "pstore",
                  "bpf", "autofs", "mqueue", "hugetlbfs", "debugfs", "tracefs", "configfs", "fusectl",
                  "efivarfs", "squashfs", "overlay", "ramfs", "binfmt_misc", "nsfs", "fuse.portal"}


class TrashUnavailable(OSError):
    """Für diesen Ort gibt es keinen Papierkorb."""


@dataclass(frozen=True)
class TrashedItem:
    trash_root: str
    name: str
    info_path: str
    orig_path: str
    deletion_date: str = ""

    @property
    def file_path(self) -> str:
        return os.path.join(self.trash_root, "files", self.name)


def _home_trash() -> str:
    return str(paths.trash_home())


def _existing_parent(path: str) -> str:
    while not os.path.isdir(path):
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    return path


def _topdir_trash(topdir: str, create: bool) -> str | None:
    uid = os.getuid()
    shared = os.path.join(topdir, ".Trash")
    try:
        info = os.lstat(shared)
        if stat.S_ISDIR(info.st_mode) and info.st_mode & stat.S_ISVTX:
            candidate = os.path.join(shared, str(uid))
            if create and not os.path.isdir(candidate):
                assert_writable(candidate)
                os.mkdir(candidate, 0o700)
            if os.path.isdir(candidate) and not os.path.islink(candidate):
                return candidate
    except PermissionError as error:
        if "Testschutz" in str(error):
            raise
    except OSError:
        pass
    candidate = os.path.join(topdir, f".Trash-{uid}")
    if create and not os.path.lexists(candidate):
        assert_writable(candidate)
        os.mkdir(candidate, 0o700)
    if os.path.isdir(candidate) and not os.path.islink(candidate):
        return candidate
    return None


def trash_dir_for(path) -> Path:
    """Zuständiger Papierkorb für ``path``; TrashUnavailable, wenn es keinen gibt."""
    text = os.path.abspath(os.fspath(path))
    if fsutil.is_network_fs(text):
        raise TrashUnavailable("Auf Netzwerklaufwerken gibt es keinen Papierkorb")
    mount = fsutil.mount_of(text)
    home_mount = fsutil.mount_of(_existing_parent(str(paths.xdg_data_home())))
    if mount.mountpoint == home_mount.mountpoint:
        return paths.trash_home()
    try:
        found = _topdir_trash(mount.mountpoint, create=True)
    except PermissionError as error:
        if "Testschutz" in str(error):
            raise
        raise TrashUnavailable("Papierkorb kann auf diesem Laufwerk nicht angelegt werden") from error
    except OSError as error:
        raise TrashUnavailable(f"Kein Papierkorb verfügbar ({error.strerror})") from error
    if not found or not os.access(found, os.W_OK):
        raise TrashUnavailable("Kein beschreibbarer Papierkorb auf diesem Laufwerk")
    return Path(found)


def _topdir_of(trash_root: str) -> str:
    parent = os.path.dirname(trash_root)
    return os.path.dirname(parent) if os.path.basename(parent) == ".Trash" else parent


def trash(path) -> TrashedItem:
    """Verschiebt ``path`` in den Papierkorb (nur per Umbenennen, nie per Kopie)."""
    text = os.path.abspath(os.fspath(path))
    assert_writable(text, follow=False)
    if not os.path.lexists(text):
        raise FileNotFoundError(errno.ENOENT, "Datei existiert nicht", text)
    root = str(trash_dir_for(text))
    inside_trash = fsutil.is_subpath(os.path.dirname(text), root)
    contains_trash = not os.path.islink(text) and fsutil.is_subpath(root, text)
    if inside_trash or contains_trash:
        raise TrashUnavailable("Dieses Element kann nicht in den Papierkorb verschoben werden")
    assert_writable(root)
    files_dir, info_dir = os.path.join(root, "files"), os.path.join(root, "info")
    try:
        os.makedirs(files_dir, mode=0o700, exist_ok=True)
        os.makedirs(info_dir, mode=0o700, exist_ok=True)
    except OSError as error:
        raise TrashUnavailable(f"Papierkorb nicht beschreibbar ({error.strerror})") from error

    recorded = text
    if root != _home_trash():
        recorded = os.path.relpath(text, _topdir_of(root))
    deletion = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    content = f"[Trash Info]\nPath={quote(os.fsencode(recorded), safe='/')}\nDeletionDate={deletion}\n"

    base = os.path.basename(text)
    number = 1
    while True:
        suffix = "" if number == 1 else f".{number}"
        stem = base
        while len(os.fsencode(stem + suffix + ".trashinfo")) > 255:
            stem = stem[:-1]
        name = stem + suffix
        info_path = os.path.join(info_dir, name + ".trashinfo")
        number += 1
        if os.path.lexists(os.path.join(files_dir, name)):
            continue
        try:
            handle = os.open(info_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            continue
        break
    try:
        os.write(handle, content.encode("ascii"))
    finally:
        os.close(handle)
    try:
        fsutil.rename_noreplace(text, os.path.join(files_dir, name))
    except OSError as error:
        os.unlink(info_path)
        if error.errno == errno.EXDEV:
            raise TrashUnavailable("Der Papierkorb liegt auf einem anderen Teilvolume") from error
        raise
    return TrashedItem(root, name, info_path, text, deletion)


def trash_roots() -> list[str]:
    """Alle vorhandenen Papierkörbe: Home und die der eingehängten Laufwerke."""
    found = [_home_trash()]
    home_mount = fsutil.mount_of(_existing_parent(str(paths.xdg_data_home()))).mountpoint
    for mount in fsutil.mounts():
        if (mount.mountpoint == home_mount or mount.fstype in PSEUDO_FSTYPES
                or mount.fstype in fsutil.NETWORK_FSTYPES or mount.readonly):
            continue
        for candidate in (os.path.join(mount.mountpoint, ".Trash", str(os.getuid())),
                          os.path.join(mount.mountpoint, f".Trash-{os.getuid()}")):
            if os.path.isdir(candidate) and not os.path.islink(candidate) and candidate not in found:
                found.append(candidate)
    # Im Testbetrieb niemals echte Papierkörbe anfassen.
    return [root for root in found if is_allowed(root)]


def _parse_info(info_path: str, trash_root: str) -> tuple[str, str]:
    original, deletion = "", ""
    try:
        with open(info_path, "rb") as handle:
            lines = handle.read(65536).splitlines()
    except OSError:
        return original, deletion
    if not lines or lines[0].strip() != b"[Trash Info]":
        return original, deletion
    for line in lines[1:]:
        key, separator, value = line.partition(b"=")
        if not separator:
            continue
        if key.strip() == b"Path" and not original:
            decoded = os.fsdecode(unquote_to_bytes(value.strip()))
            if decoded:
                if not decoded.startswith("/"):
                    decoded = os.path.join(_topdir_of(trash_root), decoded)
                original = os.path.normpath(decoded)
        elif key.strip() == b"DeletionDate":
            deletion = value.strip().decode("ascii", "replace")
    return original, deletion


def list_items(roots: list[str] | None = None) -> list[TrashedItem]:
    items: list[TrashedItem] = []
    for root in roots if roots is not None else trash_roots():
        try:
            names = os.listdir(os.path.join(root, "files"))
        except OSError:
            continue
        for name in names:
            info_path = os.path.join(root, "info", name + ".trashinfo")
            original, deletion = _parse_info(info_path, root)
            items.append(TrashedItem(root, name, info_path, original, deletion))
    return items


def item_for_path(file_path: str) -> TrashedItem | None:
    """Papierkorb-Eintrag zu einem Pfad unter ``<Papierkorb>/files/``."""
    files_dir = os.path.dirname(file_path)
    if os.path.basename(files_dir) != "files":
        return None
    root = os.path.dirname(files_dir)
    name = os.path.basename(file_path)
    info_path = os.path.join(root, "info", name + ".trashinfo")
    original, deletion = _parse_info(info_path, root)
    return TrashedItem(root, name, info_path, original, deletion)


def contains(path: str) -> bool:
    """Liegt ``path`` in einem Papierkorb?"""
    return any(path.startswith(os.path.join(root, "files") + "/") for root in trash_roots())


def is_empty() -> bool:
    for root in trash_roots():
        try:
            with os.scandir(os.path.join(root, "files")) as iterator:
                if next(iterator, None) is not None:
                    return False
        except OSError:
            continue
    return True


def _forget_info(item: TrashedItem) -> None:
    try:
        os.unlink(item.info_path)
    except FileNotFoundError:
        pass


def restore(item: TrashedItem, conflict_resolver=None) -> str | None:
    """Stellt wieder her und liefert den Zielpfad (None = übersprungen).

    ``conflict_resolver(item, ziel)`` liefert "replace", "keep_both" oder "skip";
    ohne Resolver wird bei vorhandenem Ziel nichts überschrieben.
    """
    if not item.orig_path:
        raise OSError("Der ursprüngliche Ort ist unbekannt")
    target = item.orig_path
    assert_writable(item.file_path, follow=False)
    assert_writable(target, follow=False)
    parent = os.path.dirname(target)
    os.makedirs(parent, exist_ok=True)
    replace = False
    if os.path.lexists(target):
        choice = conflict_resolver(item, target) if conflict_resolver else "skip"
        if choice == "keep_both":
            target = os.path.join(parent, fsutil.unique_name(parent, os.path.basename(target), "number"))
        elif choice == "replace":
            if os.path.isdir(target) and not os.path.islink(target) or \
                    os.path.isdir(item.file_path) and not os.path.islink(item.file_path):
                raise IsADirectoryError("Ordner werden beim Wiederherstellen nicht ersetzt")
            replace = True
        else:
            return None
    try:
        if replace:
            os.replace(item.file_path, target)
        else:
            fsutil.rename_noreplace(item.file_path, target)
    except OSError as error:
        if error.errno == errno.EXDEV:
            raise OSError(errno.EXDEV, "Wiederherstellen über Laufwerksgrenzen ist nicht möglich. "
                                       "Bitte die Datei aus dem Papierkorb herausverschieben.") from error
        raise
    _forget_info(item)
    return target


def remove_tree(path: str) -> None:
    """Löscht Datei, Verknüpfung (nur diese) oder Ordner vollständig."""
    assert_writable(path, follow=False)
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    else:
        os.unlink(path)


def delete_forever(item: TrashedItem) -> None:
    assert_writable(item.file_path, follow=False)
    assert_writable(item.info_path, follow=False)
    if os.path.lexists(item.file_path):
        remove_tree(item.file_path)
    _forget_info(item)


def empty_all() -> list[str]:
    """Leert alle Papierkörbe; liefert Fehlermeldungen."""
    errors = []
    for item in list_items():
        try:
            delete_forever(item)
        except OSError as error:
            errors.append(f"{item.name}: {error.strerror or error}")
    for root in trash_roots():
        # Verwaiste .trashinfo-Dateien entfernen.
        info_dir = os.path.join(root, "info")
        try:
            names = os.listdir(info_dir)
        except OSError:
            continue
        for name in names:
            if name.endswith(".trashinfo") and not os.path.lexists(os.path.join(root, "files", name[:-10])):
                try:
                    assert_writable(os.path.join(info_dir, name), follow=False)
                    os.unlink(os.path.join(info_dir, name))
                except OSError as error:
                    errors.append(f"{name}: {error.strerror or error}")
    return errors

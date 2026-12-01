"""Dateisystem-Hilfen: Pfadvergleiche, freie Namen, Mounts und Laufwerkskennungen."""
from __future__ import annotations

import ctypes
import errno
import json
import logging
import os
import re
import sys
import threading
from dataclasses import dataclass

from . import proc

log = logging.getLogger(__name__)

COMPOUND_EXTENSIONS = (".tar.gz", ".tar.xz", ".tar.bz2", ".tar.zst", ".tar.lz")
NETWORK_FSTYPES = {"cifs", "smb3", "nfs", "nfs4", "fuse.sshfs", "fuse.gvfsd-fuse", "fuse.rclone", "9p", "davfs"}
_RENAME_NOREPLACE = 1
_AT_FDCWD = -100


def is_subpath(child, parent) -> bool:
    """True, wenn ``child`` gleich ``parent`` ist oder darin liegt (Verknüpfungen aufgelöst)."""
    child_real = os.path.realpath(os.fspath(child))
    parent_real = os.path.realpath(os.fspath(parent))
    return os.path.commonpath([child_real, parent_real]) == parent_real


def same_device(a, b) -> bool:
    try:
        return os.lstat(a).st_dev == os.stat(b).st_dev
    except OSError:
        return False


def split_name(name: str) -> tuple[str, str]:
    """Teilt in (Stamm, Endung); .tar.gz und Co. bleiben zusammen."""
    lower = name.lower()
    for extension in COMPOUND_EXTENSIONS:
        if lower.endswith(extension) and len(name) > len(extension):
            return name[:-len(extension)], name[-len(extension):]
    stem, extension = os.path.splitext(name)
    return stem, extension


def _fit_name(stem: str, suffix: str) -> str:
    """Kürzt den Stamm, damit der Name höchstens 255 Byte lang ist."""
    while stem and len((stem + suffix).encode("utf-8", "surrogateescape")) > 255:
        stem = stem[:-1]
    return stem + suffix


def unique_name(directory, name: str, style: str = "copy", is_dir: bool | None = None,
                taken: set[str] | None = None) -> str:
    """Ein in ``directory`` noch freier Name: "x (Kopie).txt" bzw. "x (2).txt"."""
    directory = os.fspath(directory)
    taken = taken or set()

    def free(candidate: str) -> bool:
        return candidate not in taken and not os.path.lexists(os.path.join(directory, candidate))

    if style == "number" and free(name):
        return name
    if is_dir is None:
        is_dir = os.path.isdir(os.path.join(directory, name))
    stem, extension = (name, "") if is_dir else split_name(name)
    if style == "copy":
        stem = re.sub(r" \(Kopie(?: \d+)?\)$", "", stem)
        number = 1
        while True:
            label = " (Kopie)" if number == 1 else f" (Kopie {number})"
            candidate = _fit_name(stem, label + extension)
            if free(candidate):
                return candidate
            number += 1
    number = 2
    while True:
        candidate = _fit_name(stem, f" ({number}){extension}")
        if free(candidate):
            return candidate
        number += 1


_libc = None
try:
    _libc = ctypes.CDLL(None, use_errno=True)
    _renameat2 = _libc.renameat2
    _renameat2.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
except (OSError, AttributeError):
    _renameat2 = None


def rename_noreplace(src, dst) -> None:
    """Umbenennen, das niemals ein vorhandenes Ziel überschreibt."""
    src_text, dst_text = os.fspath(src), os.fspath(dst)
    if _renameat2 is not None:
        result = _renameat2(_AT_FDCWD, os.fsencode(src_text), _AT_FDCWD, os.fsencode(dst_text), _RENAME_NOREPLACE)
        if result == 0:
            return
        code = ctypes.get_errno()
        if code not in (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP):
            raise OSError(code, os.strerror(code), src_text, None, dst_text)
    if os.path.lexists(dst_text):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), dst_text)
    os.rename(src_text, dst_text)


def valid_filename(name: str, fs_type: str = "") -> str | None:
    """Fehlertext oder None, wenn der Name auf dem Dateisystem zulässig ist."""
    if not name:
        return "Der Name darf nicht leer sein."
    if "/" in name:
        return "Der Name darf kein „/“ enthalten."
    if "\0" in name:
        return "Der Name enthält ein ungültiges Zeichen."
    if name in (".", ".."):
        return "„.“ und „..“ sind als Name nicht erlaubt."
    if len(name.encode("utf-8", "surrogateescape")) > 255:
        return "Der Name ist zu lang."
    if fs_type.lower() in {"vfat", "exfat", "ntfs", "ntfs3", "fuseblk", "msdos"}:
        if any(c in '<>:"\\|?*' or ord(c) < 32 for c in name):
            return "Dieses Laufwerk erlaubt die Zeichen < > : \" \\ | ? * nicht."
        if name.endswith((".", " ")):
            return "Dieses Laufwerk erlaubt keinen Punkt oder Leerzeichen am Namensende."
    return None


_AT_SYMLINK_NOFOLLOW = 0x100
_STATX_BTIME = 0x800


def birth_time(path) -> float:
    """Erstellzeit über den Systemaufruf statx; 0.0, wenn das Dateisystem keine kennt."""
    statx = getattr(_libc, "statx", None)
    if statx is None:
        return 0.0
    buffer = ctypes.create_string_buffer(256)  # struct statx
    if statx(_AT_FDCWD, os.fsencode(path), _AT_SYMLINK_NOFOLLOW, _STATX_BTIME, buffer) != 0:
        return 0.0
    if not int.from_bytes(buffer.raw[0:4], sys.byteorder) & _STATX_BTIME:
        return 0.0
    seconds = int.from_bytes(buffer.raw[80:88], sys.byteorder, signed=True)
    nanoseconds = int.from_bytes(buffer.raw[88:92], sys.byteorder)
    return seconds + nanoseconds / 1e9


# ---------------------------------------------------------------- Mounts

@dataclass(frozen=True)
class MountInfo:
    mountpoint: str
    fstype: str
    source: str
    major_minor: str
    root: str = "/"
    options: str = ""

    @property
    def readonly(self) -> bool:
        return "ro" in self.options.split(",")


_mount_lock = threading.Lock()
_mounts: list[MountInfo] | None = None
_uuid_by_dev: dict[str, str] | None = None


def _unescape(text: str) -> str:
    raw = re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m.group(1), 8)]), os.fsencode(text))
    return os.fsdecode(raw)


def parse_mountinfo(text: str) -> list[MountInfo]:
    result = []
    for line in text.splitlines():
        left, separator, right = line.partition(" - ")
        fields, tail = left.split(" "), right.split(" ")
        if not separator or len(fields) < 6 or len(tail) < 2:
            continue
        result.append(MountInfo(
            mountpoint=_unescape(fields[4]), fstype=tail[0], source=_unescape(tail[1]),
            major_minor=fields[2], root=_unescape(fields[3]), options=fields[5]))
    return result


def mounts() -> list[MountInfo]:
    global _mounts
    with _mount_lock:
        if _mounts is None:
            try:
                with open("/proc/self/mountinfo", encoding="utf-8", errors="surrogateescape") as handle:
                    _mounts = parse_mountinfo(handle.read())
            except OSError:
                _mounts = [MountInfo("/", "unknown", "/", "0:0")]
        return list(_mounts)


def invalidate_mount_cache() -> None:
    global _mounts
    with _mount_lock:
        _mounts = None


def mount_of(path) -> MountInfo:
    text = os.path.abspath(os.fspath(path))
    parent = os.path.realpath(os.path.dirname(text))
    real = os.path.join(parent, os.path.basename(text)) if text != "/" else "/"
    best = None
    for info in mounts():
        point = info.mountpoint
        if real == point or real.startswith(point.rstrip("/") + "/"):
            # Spätere Einträge überdecken frühere am selben Punkt.
            if best is None or len(point) >= len(best.mountpoint):
                best = info
    return best or MountInfo("/", "unknown", "/", "0:0")


def _uuid_map() -> dict[str, str]:
    cached = _uuid_by_dev
    return cached if cached is not None else refresh_uuid_map()


def refresh_uuid_map() -> dict[str, str]:
    """Liest die Laufwerks-UUIDs neu (ruft lsblk auf, daher aus Hintergrund-Threads)."""
    global _uuid_by_dev
    result: dict[str, str] = {}
    try:
        output = proc.run([proc.which("lsblk") or "lsblk", "-J", "-o", "PATH,UUID"], timeout=5).stdout
        stack = list(json.loads(output).get("blockdevices", []))
        while stack:
            item = stack.pop()
            if item.get("uuid") and item.get("path"):
                result[item["path"]] = item["uuid"]
            stack.extend(item.get("children") or [])
    except (OSError, ValueError, TypeError):
        log.info("lsblk nicht verfügbar, verwende Mountpunkte als Laufwerkskennung")
    except Exception:  # Zeitüberschreitung u. ä.
        log.exception("lsblk fehlgeschlagen")
    _uuid_by_dev = result
    return result


def volume_id(info: MountInfo) -> str:
    uuid = _uuid_map().get(info.source)
    if not uuid:
        return "mnt:" + info.mountpoint
    if info.root != "/":
        return f"{uuid}:{info.root}"
    return uuid


def volume_key(path) -> tuple[str, str]:
    """(Laufwerkskennung, Pfad relativ zum Mountpunkt) - stabil bei wechselndem Mountpunkt."""
    text = os.path.abspath(os.fspath(path))
    info = mount_of(text)
    parent = os.path.realpath(os.path.dirname(text))
    real = os.path.join(parent, os.path.basename(text)) if text != "/" else "/"
    relative = os.path.relpath(real, info.mountpoint)
    return volume_id(info), "" if relative == "." else relative


def mountpoints_by_volume() -> dict[str, str]:
    result: dict[str, str] = {}
    for info in mounts():
        result.setdefault(volume_id(info), info.mountpoint)
    return result


def is_network_fs(path) -> bool:
    text = os.path.abspath(os.fspath(path))
    gvfs = f"/run/user/{os.getuid()}/gvfs"
    if text == gvfs or text.startswith(gvfs + "/"):
        return True
    return mount_of(text).fstype in NETWORK_FSTYPES

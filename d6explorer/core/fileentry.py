"""Ein Eintrag in der Dateiansicht."""
from __future__ import annotations

import os
import stat as _stat
from dataclasses import dataclass, field

from ..util.natsort import nat_key


@dataclass(slots=True, eq=False)
class FileEntry:
    path: str
    name: str
    is_dir: bool = False
    is_symlink: bool = False
    link_target: str = ""
    size: int = 0
    mtime: float = 0.0
    mode: int = 0
    uid: int = 0
    mime: str = ""
    hidden: bool = False
    sort_key: tuple = ()
    tags: tuple = ()
    extra: dict = field(default_factory=dict)

    @property
    def broken(self) -> bool:
        return bool(self.extra.get("broken"))

    @classmethod
    def build(cls, path: str, name: str, info: os.stat_result) -> "FileEntry":
        """Aus Pfad und lstat-Ergebnis; Verknüpfungen werden zusätzlich verfolgt."""
        is_link = _stat.S_ISLNK(info.st_mode)
        target, extra, shown = "", {}, info
        if is_link:
            try:
                target = os.readlink(path)
                shown = os.stat(path)
            except OSError:
                extra["broken"] = True
        return cls(
            path=path, name=name, is_dir=_stat.S_ISDIR(shown.st_mode), is_symlink=is_link, link_target=target,
            size=shown.st_size, mtime=shown.st_mtime, mode=shown.st_mode, uid=info.st_uid,
            hidden=name.startswith("."), sort_key=nat_key(name), extra=extra)

    @classmethod
    def from_path(cls, path) -> "FileEntry":
        text = os.fspath(path)
        return cls.build(text, os.path.basename(text) or text, os.lstat(text))

    @classmethod
    def from_dirent(cls, item: os.DirEntry) -> "FileEntry":
        return cls.build(item.path, item.name, item.stat(follow_symlinks=False))

    def signature(self) -> tuple:
        return (self.mtime, self.size, self.mode, self.link_target, self.tags)

"""Archive: Erkennung, Auflisten, sicheres Entpacken und Komprimieren.

RAR läuft immer über unar/lsar (manche 7-Zip-Builds können kein RAR), alles andere
über 7-Zip. Passwörter werden nie protokolliert oder gespeichert.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import stat
import subprocess
from dataclasses import dataclass, field

from ..safety import assert_writable
from ..util import fsutil, helpers, proc
from ..util.format import display_name, format_count
from .fileops import FileJob, describe_error, hooks, part_path
from .jobs import Cancelled, Question

TAR_DOUBLE = (".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tbz", ".tar.xz", ".txz", ".tar.zst", ".tzst", ".tar.lz")
SEVEN_ENDINGS = TAR_DOUBLE + (
    ".7z", ".zip", ".cbz", ".jar", ".tar", ".gz", ".bz2", ".xz", ".zst", ".lzma", ".iso", ".cab", ".arj",
    ".lzh", ".wim", ".deb", ".rpm", ".001")
RAR_ENDINGS = (".rar", ".r00", ".cbr")
COMPRESS_FORMATS = ("zip", "7z", "tar.gz", "tar.xz")
PASSWORD_ATTEMPTS = 3
STAGING_PREFIX = ".d6x-"

_PART_RAR = re.compile(r"\.part(\d+)\.rar$", re.IGNORECASE)
_PERCENT = re.compile(r"(\d+)%")
_LINK_ATTR = re.compile(r"(^| )l[r-][w-][xsS-][r-][w-][xsS-][r-][w-][xtT-]")
_DANGEROUS_LINK = re.compile(r"ERROR: Dangerous (?:symbolic )?link path was ignored : (.*?) : (.*)$")


class ArchiveError(Exception):
    def __init__(self, message: str, details: str = ""):
        super().__init__(message)
        self.details = details


class PasswordRequired(ArchiveError):
    pass


class WrongPassword(ArchiveError):
    pass


class UnsafeArchive(ArchiveError):
    pass


@dataclass
class ArchiveEntry:
    path: str
    size: int = 0
    is_dir: bool = False
    is_link: bool = False
    link_target: str = ""
    encrypted: bool = False


@dataclass
class ArchiveInfo:
    entries: list = field(default_factory=list)

    @property
    def total_size(self) -> int:
        return sum(e.size for e in self.entries)

    @property
    def encrypted(self) -> bool:
        return any(e.encrypted for e in self.entries)

    @property
    def top_level_names(self) -> list[str]:
        names = (e.path.replace("\\", "/").lstrip("./").split("/")[0] for e in self.entries)
        return list(dict.fromkeys(n for n in names if n))


# ---------------------------------------------------------------- Erkennung

def archive_kind(path: str) -> str | None:
    name = os.path.basename(path).lower()
    if name.endswith(RAR_ENDINGS):
        return "rar"
    if name.endswith(SEVEN_ENDINGS):
        return "7z"
    return None


def first_volume(path: str) -> str:
    """Bei mehrteiligen RAR-Archiven immer beim ersten Teil beginnen."""
    directory, name = os.path.split(path)
    match = _PART_RAR.search(name)
    if match:
        number = "1".zfill(len(match.group(1)))
        candidate = os.path.join(directory, name[:match.start()] + f".part{number}.rar")
        return candidate if os.path.exists(candidate) else path
    if re.search(r"\.r\d\d$", name, re.IGNORECASE):
        candidate = os.path.join(directory, name[:-4] + ".rar")
        return candidate if os.path.exists(candidate) else path
    return path


def base_name(path: str) -> str:
    """"foto.tar.gz" -> "foto", "film.part1.rar" -> "film"."""
    name = os.path.basename(path)
    match = _PART_RAR.search(name)
    if match:
        return name[:match.start()] or name
    lower = name.lower()
    for ending in sorted(TAR_DOUBLE + SEVEN_ENDINGS + RAR_ENDINGS, key=len, reverse=True):
        if lower.endswith(ending) and len(name) > len(ending):
            stem = name[:-len(ending)]
            if ending == ".001":
                return base_name(stem) if archive_kind(stem) else stem
            return stem
    return os.path.splitext(name)[0] or name


def old_p7zip() -> bool:
    """p7zip 16.x (Ubuntu 22.04) verliert beim Entpacken von tar die Symlinks und legt @PaxHeader an."""
    tool = proc.which("7zz", "7z", "7za")
    if not tool or os.path.basename(tool) != "7z":
        return False
    try:
        out = subprocess.run([tool], capture_output=True, text=True, timeout=30)
    except Exception:
        return False
    return "p7zip Version 16" in out.stdout + out.stderr


def seven_tool() -> str:
    tool = proc.which("7zz", "7z", "7za")
    if not tool:
        raise ArchiveError(helpers.install_hint("7z"))
    return tool


def unar_tool(name: str = "unar") -> str:
    tool = proc.which(name)
    if not tool:
        raise ArchiveError(helpers.install_hint(name))
    return tool


# ---------------------------------------------------------------- Prüfungen

def unsafe_path(path: str) -> bool:
    normalized = path.replace("\\", "/")
    if not normalized.strip():
        return True
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        return True
    return ".." in normalized.split("/")


def unsafe_link_target(entry_path: str, target: str) -> bool:
    """Zeigt die Verknüpfung (laut Archivliste) aus dem Archiv hinaus?"""
    if not target:
        return False
    if target.startswith("/"):
        return True
    joined = os.path.normpath(os.path.join(os.path.dirname(entry_path), target))
    return joined == ".." or joined.startswith("../")


def check_entries(info: ArchiveInfo) -> None:
    """Lehnt das ganze Archiv bei gefährlichen Pfaden ab."""
    links = set()
    for entry in info.entries:
        if unsafe_path(entry.path):
            raise UnsafeArchive("Archiv enthält unsichere Pfade", f"Eintrag: {entry.path!r}")
        if entry.is_link:
            links.add(os.path.normpath(entry.path))
    if not links:
        return
    for entry in info.entries:
        parts = os.path.normpath(entry.path).split("/")
        for end in range(1, len(parts)):
            if "/".join(parts[:end]) in links:
                # Sonst könnte über die Verknüpfung hindurch geschrieben werden.
                raise UnsafeArchive("Archiv enthält unsichere Pfade",
                                    f"Eintrag liegt hinter einer Verknüpfung: {entry.path!r}")


# ---------------------------------------------------------------- Fehlertexte

def classify_error(output: str, password: str | None) -> ArchiveError:
    lower = output.lower()
    details = "\n".join(output.strip().splitlines()[-30:])
    if any(t in lower for t in ("wrong password", "incorrect password", "requires a password",
                                "missing or wrong password", "cannot open encrypted archive", "enter password")):
        if password is None:
            return PasswordRequired("Dieses Archiv ist mit einem Passwort geschützt", details)
        return WrongPassword("Falsches Passwort", details)
    if "no space left" in lower or "not enough space" in lower or "enospc" in lower:
        return ArchiveError("Nicht genug Speicherplatz", details)
    if any(t in lower for t in ("crc failed", "data error", "unexpected end", "headers error", "wrong checksum")):
        return ArchiveError("Archiv ist beschädigt", details)
    if any(t in lower for t in ("is not archive", "cannot open the file as", "unsupported method",
                                "couldn't recognize", "can't open as archive")):
        return ArchiveError("Format nicht unterstützt oder Datei ist kein Archiv", details)
    return ArchiveError("Das Archiv konnte nicht verarbeitet werden", details)


# ---------------------------------------------------------------- Auflisten

def parse_slt(output: str, archive: str) -> ArchiveInfo:
    info = ArchiveInfo()
    for block in re.split(r"\n\s*\n", output.replace("\r\n", "\n")):
        values = {}
        for line in block.splitlines():
            key, separator, value = line.partition(" = ")
            if separator:
                values[key] = value
            elif line.endswith(" ="):
                values[line[:-2]] = ""
        if "Path" not in values and "Size" not in values:
            continue
        path = values.get("Path", base_name(archive))  # .xz/.bz2 kennen keinen Namen
        attributes = values.get("Attributes", "")
        mode = values.get("Mode", "")
        target = values.get("Symbolic Link", "")
        info.entries.append(ArchiveEntry(
            path=path,
            size=int(values.get("Size") or 0),
            is_dir=values.get("Folder") == "+" or attributes.startswith("D") or mode.startswith("d"),
            is_link=bool(target) or bool(_LINK_ATTR.search(attributes) or _LINK_ATTR.search(mode)),
            link_target=target,
            encrypted=values.get("Encrypted") == "+"))
    return info


def parse_lsar(output: str) -> ArchiveInfo:
    data = json.loads(output)
    info = ArchiveInfo()
    for item in data.get("lsarContents", []):
        info.entries.append(ArchiveEntry(
            path=item.get("XADFileName", ""),
            size=int(item.get("XADFileSize", 0) or 0),
            is_dir=bool(item.get("XADIsDirectory")),
            is_link=bool(item.get("XADIsLink")),
            link_target=item.get("XADLinkDestination", "") or "",
            encrypted=bool(item.get("XADIsEncrypted"))))
    return info


def _capture(args: list[str], register=None) -> tuple[int, str, str]:
    process = proc.CancellableProcess(args, stderr=subprocess.PIPE)
    if register:
        register(process)
    try:
        output, errors = process.read_all()
        return process.process.returncode, output, errors
    finally:
        if register:
            register(None)


def list_archive(path: str, password: str | None = None, kind: str | None = None,
                 register=None) -> ArchiveInfo:
    path = os.path.abspath(path)
    kind = kind or archive_kind(path) or "7z"
    if kind == "rar":
        args = [unar_tool("lsar"), "-j", *(["-p", password] if password is not None else []), path]
        code, output, errors = _capture(args, register)
        try:
            data = json.loads(output)
        except ValueError:
            raise classify_error(errors + output, password) from None
        if code != 0 or data.get("lsarError"):
            raise classify_error(errors + "\n" + str(data.get("lsarError", "")), password)
        return parse_lsar(output)
    args = [seven_tool(), "l", "-slt", "-ba", f"-p{password}" if password is not None else "-p-", "--", path]
    code, output, errors = _capture(args, register)
    if code != 0:
        raise classify_error(errors + "\n" + output, password)
    return parse_slt(output, path)


# ---------------------------------------------------------------- Nachprüfung

def _is_inside(path: str, root: str) -> bool:
    return path.startswith(root.rstrip("/") + "/")


def link_is_safe(link: str, root: str) -> bool:
    """Bleibt das Ziel der Verknüpfung innerhalb von ``root``?"""
    target = os.readlink(link)
    if os.path.isabs(target):
        return False
    lexical = os.path.normpath(os.path.join(os.path.dirname(link), target))
    if not _is_inside(lexical, root) or not _is_inside(os.path.realpath(link), os.path.realpath(root)):
        return False
    first = os.path.relpath(lexical, root).split("/")[0]
    return os.path.lexists(os.path.join(root, first))


def sanitize(root: str, listed_unsafe: set[str] | None = None) -> list[str]:
    """Entfernt unsichere Verknüpfungen, Sonderdateien und setuid-Bits; liefert Meldungen."""
    messages = []

    def drop(path: str, text: str) -> None:
        os.unlink(path)
        messages.append(f"{text}: {display_name(os.path.relpath(path, root))}")

    for relative in sorted(listed_unsafe or ()):
        path = os.path.join(root, relative)
        parent = os.path.realpath(os.path.dirname(path))
        if parent != os.path.realpath(root) and not _is_inside(parent, os.path.realpath(root)):
            continue
        if os.path.islink(path) or os.path.isfile(path):
            drop(path, "Unsichere Verknüpfung entfernt")
        else:
            messages.append(f"Unsichere Verknüpfung entfernt: {display_name(relative)}")

    links = []
    stack = [root]
    while stack:
        current = stack.pop()
        os.chmod(current, (stat.S_IMODE(os.lstat(current).st_mode) | stat.S_IRWXU) & ~(stat.S_ISUID | stat.S_ISGID))
        with os.scandir(current) as iterator:
            entries = list(iterator)
        for entry in entries:
            mode = entry.stat(follow_symlinks=False).st_mode
            if stat.S_ISLNK(mode):
                links.append(entry.path)
            elif stat.S_ISDIR(mode):
                stack.append(entry.path)
            elif not stat.S_ISREG(mode):
                drop(entry.path, "Sonderdatei entfernt")
            else:
                os.chmod(entry.path, (stat.S_IMODE(mode) | stat.S_IRUSR | stat.S_IWUSR)
                         & ~(stat.S_ISUID | stat.S_ISGID))
    # Mehrfach prüfen: das Entfernen eines Glieds kann andere Ketten verändern.
    changed = True
    while changed:
        changed = False
        for link in list(links):
            if not link_is_safe(link, root):
                drop(link, "Unsichere Verknüpfung entfernt")
                links.remove(link)
                changed = True
    return messages


def remove_staging(path: str) -> None:
    if not os.path.isdir(path):
        return
    assert_writable(path, follow=False)
    for current, folders, _files in os.walk(path):
        for folder in folders:
            full = os.path.join(current, folder)
            if not os.path.islink(full):
                try:
                    os.chmod(full, 0o700)
                except OSError:
                    pass
    shutil.rmtree(path, ignore_errors=True)


# ---------------------------------------------------------------- Vorgänge

class _ArchiveJob(FileJob):
    def __init__(self, title: str):
        super().__init__(title)
        self.warnings: list[str] = []
        self._processes: list[proc.CancellableProcess] = []

    def cancel(self) -> None:
        super().cancel()
        for process in list(self._processes):
            process.cancel()

    def _register(self, process) -> None:
        if process is None:
            self._processes.clear()
        else:
            self._processes.append(process)
            if self.cancelled:
                process.cancel()


class ExtractJob(_ArchiveJob):
    """mode="here" (direkt in den Zielordner) oder "subfolder" (eigener Ordner)."""

    def __init__(self, archives: list[str], destination: str, mode: str = "here", password: str | None = None,
                 kind: str | None = None):
        unique = list(dict.fromkeys(first_volume(os.path.abspath(a)) for a in archives))
        what = f"„{display_name(os.path.basename(unique[0]))}“" if len(unique) == 1 \
            else format_count(len(unique), "Archiv", "Archive")
        super().__init__(f"Entpacke {what}")
        self.archives = unique
        self.destination = os.path.abspath(destination)
        self.mode = mode
        self.password = password
        self.kind = kind  # erzwingt ein Werkzeug (Tests)
        self.open_folder = self.destination
        self._staging: str | None = None
        self._index = 0

    def busy(self) -> list[str]:
        return [*self.archives, self.destination]

    def execute(self) -> None:
        assert_writable(self.destination)
        done = []
        for index, archive in enumerate(self.archives):
            self.check()
            self._index = index
            try:
                self._extract(archive)
                done.append(archive)
            except ArchiveError as error:
                self.check()
                self.error(f"{display_name(os.path.basename(archive))}: {error}")
                self.details = "\n".join(filter(None, [self.details, error.details]))
            finally:
                self.cleanup()
        if done:
            names = f"„{display_name(os.path.basename(done[0]))}“" if len(done) == 1 \
                else format_count(len(done), "Archiv", "Archive")
            folder = os.path.basename(self.open_folder) or self.open_folder
            self.summary = f"{names} entpackt nach „{display_name(folder)}“"
            if self.warnings:
                self.summary += f" ({len(self.warnings)} unsichere Einträge entfernt)"
                self.details = "\n".join(filter(None, [self.details, *self.warnings]))

    def cleanup(self) -> None:
        if self._staging:
            remove_staging(self._staging)
            self._staging = None

    def _ask_password(self, archive: str, wrong: bool) -> str:
        reply = self.ask(Question("password", {"archive": display_name(os.path.basename(archive)), "wrong": wrong}))
        if reply is None:
            if self.resolver is None and not self.interactive:
                raise PasswordRequired("Dieses Archiv ist mit einem Passwort geschützt")
            raise Cancelled
        return reply

    def _with_password(self, archive: str, action):
        """Führt ``action(passwort)`` aus und fragt bei Bedarf bis zu dreimal nach."""
        password = self.password
        attempts = 0
        while True:
            try:
                result = action(password)
                self.password = password
                return result
            except (PasswordRequired, WrongPassword) as error:
                if attempts >= PASSWORD_ATTEMPTS:
                    raise WrongPassword("Falsches Passwort", error.details) from None
                attempts += 1
                try:
                    password = self._ask_password(archive, isinstance(error, WrongPassword))
                except PasswordRequired:
                    raise error from None

    def _extract(self, archive: str) -> None:
        if not os.path.isfile(archive):
            raise ArchiveError("Archiv nicht gefunden")
        kind = self.kind or archive_kind(archive) or "7z"
        self.report(-1.0, "Inhalt wird gelesen …", force=True)
        info = self._with_password(
            archive, lambda pw: list_archive(archive, pw, kind, self._register))
        self.check()
        check_entries(info)
        self.check_space(self.destination, info.total_size)

        self._staging = os.path.join(self.destination, STAGING_PREFIX + secrets.token_hex(6))
        assert_writable(self._staging)
        try:
            os.mkdir(self._staging, 0o700)
        except OSError as error:
            raise ArchiveError(f"Im Zielordner kann nicht geschrieben werden: {describe_error(error)}") from None
        out = os.path.join(self._staging, "out")

        def unpack(password):
            remove_staging(out)
            os.mkdir(out, 0o700)
            if info.encrypted and password is None:
                raise PasswordRequired("Dieses Archiv ist mit einem Passwort geschützt")
            if kind == "rar":
                self._run_unar(archive, out, password, len(info.entries))
                return info
            if os.path.basename(archive).lower().endswith(TAR_DOUBLE):
                return self._run_tar(archive, out, password)
            if archive.lower().endswith(".tar") and old_p7zip() and shutil.which("tar"):
                self._run_gnu_tar(archive, out)
                return info
            self._run_seven(archive, out, password)
            return info

        listed = self._with_password(archive, unpack)
        self.check()
        unsafe = {os.path.normpath(e.path) for e in listed.entries
                  if e.is_link and unsafe_link_target(e.path, e.link_target)}
        self.warnings += sanitize(out, unsafe)
        self._deliver(archive, out)
        # 7-Zip und Nachprüfung können denselben Eintrag melden.
        self.warnings = list(dict.fromkeys(self.warnings))

    def _progress(self, fraction: float, archive: str) -> None:
        overall = (self._index + min(1.0, fraction)) / len(self.archives)
        self.report(overall, display_name(os.path.basename(archive)))

    def _run(self, args: list[str], on_line) -> tuple[int, str]:
        self.check()
        process = proc.CancellableProcess(args)
        self._register(process)
        try:
            for line in process.read_lines():
                on_line(line)
            code = process.wait()
        finally:
            self._register(None)
        self.check()
        return code, "\n".join(process.tail)

    def _run_seven(self, archive: str, out: str, password: str | None, extra: list[str] | None = None,
                   start: float = 0.0, span: float = 1.0) -> None:
        args = [seven_tool(), "x", "-y", "-bsp1", "-bso1", "-bse2", "-bb0", *(extra or []), f"-o{out}",
                f"-p{password}" if password is not None else "-p-", "--", archive]

        def on_line(line: str) -> None:
            match = _PERCENT.search(line)
            if match:
                self._progress(start + span * int(match.group(1)) / 100, archive)

        code, output = self._run(args, on_line)
        if code == 0:
            return
        errors = [line for line in output.splitlines() if "ERROR:" in line]
        ignored = [m for line in errors if (m := _DANGEROUS_LINK.search(line))]
        if errors and len(ignored) == len(errors):
            # 7-Zip hat nur gefährliche Verknüpfungen ausgelassen: Platzhalter entfernen und melden.
            for match in ignored:
                relative = os.path.normpath(match.group(1).strip())
                placeholder = os.path.join(out, relative)
                if not unsafe_path(relative) and os.path.isfile(placeholder) and not os.path.getsize(placeholder):
                    os.unlink(placeholder)
                self.warnings.append(f"Unsichere Verknüpfung entfernt: {relative}")
            return
        raise classify_error(output, password)

    def _run_gnu_tar(self, tar: str, out: str) -> None:
        """Nur bei p7zip 16 (Ubuntu 22.04): systemeigenes tar statt 7-Zip, damit Symlinks erhalten bleiben."""
        code, output = self._run([shutil.which("tar"), "-xf", tar, "-C", out, "--no-same-owner",
                                  "--no-same-permissions"], lambda line: None)
        if code != 0:
            raise classify_error(output, None)
        self._progress(1.0, tar)

    def _run_tar(self, archive: str, out: str, password: str | None) -> ArchiveInfo:
        """Doppelformate in zwei Stufen: erst entpressen, dann das tar entpacken."""
        stage = os.path.join(self._staging, ".stage1")
        remove_staging(stage)
        os.mkdir(stage, 0o700)
        self._run_seven(archive, stage, password, start=0.0, span=0.5)
        inner = os.listdir(stage)
        if len(inner) != 1 or not os.path.isfile(os.path.join(stage, inner[0])):
            raise ArchiveError("Archiv ist beschädigt")
        tar = os.path.join(stage, inner[0])
        info = list_archive(tar, None, "7z", self._register)
        check_entries(info)
        self.check_space(self.destination, info.total_size)
        if old_p7zip() and shutil.which("tar"):
            self._run_gnu_tar(tar, out)
        else:
            self._run_seven(tar, out, None, extra=["-ttar"], start=0.5, span=0.5)
        remove_staging(stage)
        return info

    def _run_unar(self, archive: str, out: str, password: str | None, total: int) -> None:
        args = [unar_tool(), "-o", out, "-D", "-f", *(["-p", password] if password is not None else []), archive]
        count = [0]

        def on_line(line: str) -> None:
            if line.rstrip().endswith("OK."):
                count[0] += 1
                self._progress(count[0] / max(1, total), archive)

        code, output = self._run(args, on_line)
        if code != 0:
            raise classify_error(output, password)

    def _deliver(self, archive: str, out: str) -> None:
        names = sorted(os.listdir(out))
        if self.mode == "here":
            for name in names:
                self.check()
                state = self.transfer(os.path.join(out, name), os.path.join(self.destination, name), True)
                if state is not None:
                    target = os.path.join(self.destination, name)
                    if os.path.lexists(target):
                        self.results.append(target)
            return
        wanted = base_name(archive)
        source = out
        single = os.path.join(out, wanted)
        if names == [wanted] and os.path.isdir(single) and not os.path.islink(single):
            source = single  # kein "foto/foto"
            self.warnings += sanitize(source)
        else:
            mask = os.umask(0)
            os.umask(mask)
            os.chmod(out, 0o777 & ~mask)
        while True:
            target = os.path.join(self.destination, fsutil.unique_name(self.destination, wanted, "number", True))
            assert_writable(target, follow=False)
            try:
                fsutil.rename_noreplace(source, target)
                break
            except FileExistsError:
                continue
        hooks.created(target)
        self.results.append(target)
        self.open_folder = target


class CompressJob(_ArchiveJob):
    def __init__(self, sources: list[str], destination: str, name: str, fmt: str = "zip",
                 password: str | None = None):
        super().__init__(f"Komprimiere {format_count(len(sources))}")
        self.sources = [os.path.abspath(s) for s in sources]
        self.destination = os.path.abspath(destination)
        self.name = name
        self.format = fmt
        self.password = password or None
        self.open_folder = self.destination
        self._temporary: str | None = None

    def busy(self) -> list[str]:
        return [*self.sources, self.destination]

    def cleanup(self) -> None:
        if self._temporary and os.path.lexists(self._temporary):
            os.unlink(self._temporary)

    def execute(self) -> None:
        if self.format not in COMPRESS_FORMATS:
            self.error("Unbekanntes Archivformat")
            return
        if self.password and self.format.startswith("tar"):
            self.error("Passwörter gehen nur bei .zip und .7z")
            return
        filename = f"{self.name}.{self.format}"
        problem = fsutil.valid_filename(filename, fsutil.mount_of(self.destination).fstype)
        if problem:
            self.error(problem)
            return
        target = os.path.join(self.destination, filename)
        assert_writable(target, follow=False)
        if os.path.lexists(target):
            suggestion = fsutil.unique_name(self.destination, filename, "number", is_dir=False)
            if not self.confirm(f"„{display_name(filename)}“ existiert bereits.",
                                f"Als „{display_name(suggestion)}“ speichern (beide behalten)?", "Beide behalten"):
                raise Cancelled
            target = os.path.join(self.destination, suggestion)
        parent = os.path.commonpath([os.path.dirname(s) for s in self.sources])
        relative = [os.path.relpath(s, parent) for s in self.sources]
        self._temporary = part_path(self.destination, os.path.basename(target))
        self.report(-1.0, "Wird komprimiert …", force=True)
        try:
            if self.format.startswith("tar."):
                self._run_tar(parent, relative)
            else:
                self._run_zip(parent, relative)
        except ArchiveError as error:
            self.check()
            self.error(str(error))
            self.details = error.details
            return
        self.check()
        while True:
            try:
                fsutil.rename_noreplace(self._temporary, target)
                break
            except FileExistsError:
                target = os.path.join(self.destination, fsutil.unique_name(
                    self.destination, os.path.basename(target), "number", is_dir=False))
        hooks.created(target)
        self.results.append(target)
        self.summary = f"„{display_name(os.path.basename(target))}“ erstellt"

    def _run_zip(self, parent: str, relative: list[str]) -> None:
        args = [seven_tool(), "a", f"-t{self.format}", "-bsp1", "-bso1", "-bb0", "-snl"]
        if self.password:
            args.append(f"-p{self.password}")
            args.append("-mem=AES256" if self.format == "zip" else "-mhe=on")
        args += [self._temporary, "--", *relative]
        process = proc.CancellableProcess(args, cwd=parent)
        self._register(process)
        try:
            for line in process.read_lines():
                match = _PERCENT.search(line)
                if match:
                    self.report(int(match.group(1)) / 100, "Wird komprimiert …")
            code = process.wait()
        finally:
            self._register(None)
        self.check()
        if code != 0:
            raise ArchiveError("Komprimieren fehlgeschlagen (nicht alle Dateien lesbar oder Platte voll)",
                               "\n".join(process.tail[-30:]))

    def _run_tar(self, parent: str, relative: list[str]) -> None:
        compression = "-tgzip" if self.format == "tar.gz" else "-txz"
        tool = seven_tool()
        gnu_tar = shutil.which("tar") if old_p7zip() else None  # p7zip 16 verliert Symlinks
        pack_args = ([gnu_tar, "-cf", "-", "--", *relative] if gnu_tar
                     else [tool, "a", "-ttar", "-snl", "-so", "-an", "--", *relative])
        packer = proc.CancellableProcess(pack_args, cwd=parent, stderr=subprocess.DEVNULL)
        self._register(packer)
        try:
            compressor = proc.CancellableProcess([tool, "a", "-si", compression, self._temporary],
                                                 stdin=packer.process.stdout)
            self._register(compressor)
            packer.process.stdout.close()
            output, _errors = compressor.read_all()
            codes = (packer.process.wait(), compressor.process.returncode)
        finally:
            self._register(None)
        self.check()
        if codes != (0, 0):
            raise ArchiveError("Komprimieren fehlgeschlagen (nicht alle Dateien lesbar oder Platte voll)",
                               "\n".join(output.splitlines()[-30:]))

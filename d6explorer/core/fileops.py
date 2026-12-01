"""Sichere Dateioperationen.

Grundsatz: Nie stillschweigend überschreiben, Quellen erst nach erfolgreicher Kopie
löschen, Abbruch hinterlässt keine halben Dateien unter dem Zielnamen.
"""
from __future__ import annotations

import errno
import fcntl
import logging
import os
import secrets
import shutil
import stat

from .. import paths
from ..safety import assert_writable
from ..util import fsutil
from ..util.format import display_name, format_count, format_size
from . import trash
from .jobs import Cancelled, Job, Question
from .undo import UndoRecord

log = logging.getLogger(__name__)

FICLONE = 0x40049409
BLOCK_SIZE = 4 * 1024 * 1024
PART_PREFIX = ".d6part-"


class _Hooks:
    """Dienste, die über Änderungen informiert werden (Tags, Suchindex)."""

    def __init__(self):
        self.tags = None
        self.index = None

    def _call(self, target, method: str, *args) -> None:
        if target is None:
            return
        try:
            getattr(target, method)(*args)
        except PermissionError:
            raise
        except Exception:
            log.exception("%s.%s fehlgeschlagen", type(target).__name__, method)

    def moved(self, old: str, new: str, recursive: bool = True) -> None:
        self._call(self.tags, "on_moved", old, new, recursive)
        self._call(self.index, "notify_moved", old, new)

    def copied(self, source: str, target: str) -> None:
        self._call(self.tags, "on_copied", source, target)
        self._call(self.index, "notify_created", target)

    def created(self, path: str) -> None:
        self._call(self.index, "notify_created", path)

    def deleted(self, path: str) -> None:
        self._call(self.tags, "on_deleted", path)
        self._call(self.index, "notify_removed", path)

    def trashed(self, original: str, location: str) -> None:
        self._call(self.tags, "on_trashed", original, location)
        self._call(self.index, "notify_removed", original)

    def restored(self, location: str, original: str) -> None:
        self._call(self.tags, "on_restored", location, original)
        self._call(self.index, "notify_created", original)


hooks = _Hooks()


def set_hooks(tags=None, index=None) -> None:
    hooks.tags, hooks.index = tags, index


def describe_error(error: Exception) -> str:
    code = getattr(error, "errno", None)
    texts = {
        errno.EACCES: "Zugriff verweigert", errno.EPERM: "Zugriff verweigert",
        errno.ENOSPC: "Der Datenträger ist voll", errno.EDQUOT: "Das Speicherkontingent ist ausgeschöpft",
        errno.ENAMETOOLONG: "Der Name ist zu lang",
        errno.ENOENT: "Nicht gefunden (wurde die Datei entfernt oder der Datenträger abgezogen?)",
        errno.EROFS: "Der Datenträger ist schreibgeschützt", errno.EIO: "Lese- oder Schreibfehler am Datenträger",
        errno.ENODEV: "Der Datenträger wurde entfernt", errno.ENXIO: "Der Datenträger wurde entfernt",
        errno.EEXIST: "Es gibt bereits ein Element mit diesem Namen",
        errno.ENOTEMPTY: "Der Ordner ist nicht leer", errno.EBUSY: "Wird gerade von einem Programm benutzt",
        errno.EFBIG: "Die Datei ist für dieses Dateisystem zu groß",
    }
    if code in texts:
        return texts[code]
    return getattr(error, "strerror", None) or str(error)


def protected_reason(path: str) -> str | None:
    """Warum ``path`` nie gelöscht oder in den Papierkorb gelegt werden darf."""
    text = os.path.abspath(path)
    real = os.path.join(os.path.realpath(os.path.dirname(text)), os.path.basename(text)) if text != "/" else "/"
    home = os.path.realpath(paths.home())
    if real == "/":
        return "Das Wurzelverzeichnis kann nicht gelöscht werden."
    if real == home or home.startswith(real + "/"):
        return "Der persönliche Ordner kann nicht gelöscht werden."
    if any(real == os.path.realpath(folder) for folder in paths.user_dirs().values()):
        return f"„{os.path.basename(real)}“ ist ein Standardordner und wird nicht gelöscht."
    if any(real == mount.mountpoint for mount in fsutil.mounts()):
        return f"„{os.path.basename(real)}“ ist ein eingehängtes Laufwerk und wird nicht gelöscht."
    return None


def part_path(directory: str, name: str) -> str:
    """Zufälliger Name für unfertige Dateien im Zielordner."""
    raw = os.fsencode(name)[:180]
    return os.path.join(directory, f"{PART_PREFIX}{secrets.token_hex(4)}-{os.fsdecode(raw)}")


def _try_reflink(source_fd: int, target_fd: int) -> bool:
    try:
        fcntl.ioctl(target_fd, FICLONE, source_fd)
        return True
    except OSError:
        return False


def _is_removable_target(directory: str) -> bool:
    point = fsutil.mount_of(directory).mountpoint
    return point.startswith(("/run/media/", "/media/"))


class _ElementFailed(Exception):
    """Ein Element eines laufwerksübergreifenden Verschiebens ist gescheitert."""


class _Transfer:
    """Buchführung über ein Element der obersten Ebene."""

    def __init__(self, move: bool):
        self.move = move
        self.cross = False
        self.created: list[str] = []                     # neu angelegte Pfade (Elternordner zuerst)
        self.replaced: set[str] = set()
        self.renamed: list[tuple[str, str, bool]] = []   # (Quelle, Ziel, ersetzt)
        self.copied: list[tuple[str, str, os.stat_result, bool]] = []  # Dateien/Verknüpfungen
        self.directories: list[tuple[str, str, bool]] = []  # (Quelle, Ziel, neu angelegt)
        self.skipped = False

    def roots(self) -> list[str]:
        made = set(self.created)
        return [p for p in self.created if os.path.dirname(p) not in made]


class FileJob(Job):
    """Gemeinsame Logik: Rückfragen, Konflikte, Kopieren und Verschieben."""

    def __init__(self, title: str):
        super().__init__(title)
        self._apply_all: dict[str, str] = {}
        self._skip_all = False
        self._total_bytes = 0
        self._done_bytes = 0

    # -- Rückfragen
    def confirm(self, text: str, detail: str = "", accept: str = "Fortfahren") -> bool:
        return bool(self.ask(Question("confirm", {"text": text, "detail": detail, "accept": accept})))

    def on_error(self, path: str, error: Exception) -> str:
        """"retry" oder "skip"; Abbruch wirft Cancelled."""
        if isinstance(error, PermissionError) and "Testschutz" in str(error):
            raise error
        message = describe_error(error)
        label = display_name(os.path.basename(path) or path)
        if not self._skip_all:
            reply = self.ask(Question("error", {"path": path, "message": message}))
            if reply == "retry":
                return "retry"
            if reply == "cancel":
                raise Cancelled
            if reply == "skip_all":
                self._skip_all = True
        self.error(f"{label}: {message}")
        return "skip"

    def attempt(self, path: str, function) -> bool:
        """Führt ``function`` aus; bei Fehlern Rückfrage. False = übersprungen."""
        while True:
            self.check()
            try:
                function()
                return True
            except OSError as error:
                if self.on_error(path, error) != "retry":
                    return False

    def resolve_conflict(self, source: str, target: str) -> tuple[str, str]:
        """(Aktion, Zielpfad) mit Aktion replace | merge | skip | keep_both."""
        source_dir = os.path.isdir(source) and not os.path.islink(source)
        target_dir = os.path.isdir(target) and not os.path.islink(target)
        if source_dir and target_dir:
            kind, allowed = "dir", ("merge", "skip", "keep_both")
        elif not source_dir and not target_dir:
            kind, allowed = "file", ("replace", "skip", "keep_both")
        else:
            kind, allowed = "mixed", ("skip", "keep_both")
        parent, name = os.path.dirname(target), os.path.basename(target)
        suggestion = fsutil.unique_name(parent, name, "number", is_dir=source_dir)
        action = self._apply_all.get(kind)
        chosen = None
        if action is None:
            reply = self.ask(Question("conflict", {
                "source": source, "target": target, "kind": kind, "allowed": allowed,
                "suggestion": suggestion})) or {"action": "skip"}
            action = reply.get("action", "skip")
            if action == "cancel":
                raise Cancelled
            if reply.get("apply_all"):
                if action in ("skip", "keep_both"):
                    for other in ("file", "dir", "mixed"):
                        self._apply_all[other] = action
                else:
                    self._apply_all[kind] = action
            else:
                chosen = reply.get("name")
        if action not in allowed:
            action = "skip"
        if action == "keep_both":
            if not chosen or fsutil.valid_filename(chosen) or os.path.lexists(os.path.join(parent, chosen)):
                chosen = suggestion
            target = os.path.join(parent, chosen)
        return action, target

    # -- Fortschritt
    def scan_size(self, path: str) -> tuple[int, int]:
        """(Bytes, Anzahl) ohne Verknüpfungen zu folgen."""
        total, count = 0, 0
        stack = [path]
        while stack:
            self.check()
            current = stack.pop()
            try:
                info = os.lstat(current)
                count += 1
                if stat.S_ISDIR(info.st_mode):
                    with os.scandir(current) as iterator:
                        stack.extend(item.path for item in iterator)
                elif stat.S_ISREG(info.st_mode):
                    total += info.st_size
            except OSError:
                continue  # wird beim Kopieren gemeldet
        return total, count

    def _advance(self, amount: int, label: str) -> None:
        self._done_bytes += amount
        if self._total_bytes > 0:
            fraction = min(1.0, self._done_bytes / self._total_bytes)
            detail = f"{label} – {format_size(self._done_bytes)} von {format_size(self._total_bytes)}"
        else:
            fraction, detail = -1.0, label
        self.report(fraction, detail)

    def check_space(self, directory: str, needed: int) -> None:
        try:
            info = os.statvfs(directory)
        except OSError:
            return
        free = info.f_bavail * info.f_frsize
        if needed > free:
            text = (f"Nicht genug Platz ({format_size(needed)} benötigt, {format_size(free)} frei). "
                    "Trotzdem versuchen?")
            if not self.confirm(text, accept="Trotzdem versuchen"):
                raise Cancelled

    # -- Kopieren
    def copy_file(self, source: str, target: str, replace: bool = False) -> None:
        """Atomar: erst in eine .d6part-Datei, dann umbenennen."""
        assert_writable(target, follow=False)
        directory, name = os.path.dirname(target), os.path.basename(target)
        temporary = part_path(directory, name)
        label = display_name(name)
        try:
            source_fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
            try:
                size = os.fstat(source_fd).st_size
                target_fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                try:
                    if _try_reflink(source_fd, target_fd):
                        self._advance(size, label)
                    else:
                        while True:
                            self.check()
                            block = os.read(source_fd, BLOCK_SIZE)
                            if not block:
                                break
                            view = memoryview(block)
                            while view:
                                view = view[os.write(target_fd, view):]
                            self._advance(len(block), label)
                    if _is_removable_target(directory):
                        os.fsync(target_fd)
                finally:
                    os.close(target_fd)
            finally:
                os.close(source_fd)
            self._copy_metadata(source, temporary)
            self.check()
            self._commit(temporary, target, replace)
        finally:
            if os.path.lexists(temporary):
                os.unlink(temporary)

    @staticmethod
    def _commit(temporary: str, target: str, replace: bool) -> None:
        if replace:
            os.replace(temporary, target)
        else:
            fsutil.rename_noreplace(temporary, target)

    @staticmethod
    def _copy_metadata(source: str, target: str) -> None:
        """Zeiten, Rechte und erweiterte Attribute, soweit das Ziel das kann."""
        try:
            shutil.copystat(source, target, follow_symlinks=False)
        except OSError as error:
            log.debug("Metadaten nicht übertragbar: %s", error)

    def copy_link(self, source: str, target: str, replace: bool = False) -> None:
        assert_writable(target, follow=False)
        temporary = part_path(os.path.dirname(target), os.path.basename(target))
        try:
            os.symlink(os.readlink(source), temporary)
            self._commit(temporary, target, replace)
        finally:
            if os.path.lexists(temporary):
                os.unlink(temporary)

    # -- Übertragung eines Elements
    def transfer(self, source: str, target: str, move: bool) -> _Transfer | None:
        """Kopiert/verschiebt ein Element samt Unterbaum. None = gescheitert (zurückgerollt)."""
        state = _Transfer(move)
        try:
            self._walk(source, target, state)
            if move and state.cross:
                self._verify(state)
        except (Cancelled, _ElementFailed) as problem:
            if state.move and state.cross:
                self._rollback(state)
            else:
                self._finish(state)  # fertige Elemente bleiben bestehen
            if isinstance(problem, Cancelled):
                raise
            return None
        if move and state.cross:
            self._remove_sources(state)
        self._finish(state)
        return state

    def _walk(self, source: str, target: str, state: _Transfer) -> None:
        stack: list[tuple[str, str, str]] = [("item", source, target)]
        while stack:
            kind, src, dst = stack.pop()
            if kind == "metadata":
                self._copy_metadata(src, dst)
                continue
            while True:
                self.check()
                try:
                    self._step(src, dst, state, stack)
                    break
                except OSError as error:
                    if self.on_error(src, error) == "retry":
                        continue
                    state.skipped = True
                    if state.move and state.cross:
                        raise _ElementFailed from error
                    break

    def _step(self, src: str, dst: str, state: _Transfer, stack: list) -> None:
        info = os.lstat(src)
        is_dir = stat.S_ISDIR(info.st_mode)
        if not (is_dir or stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode)):
            self.error(f"{display_name(os.path.basename(src))}: Sonderdatei (Gerät, Pipe, Socket) übersprungen")
            state.skipped = True
            return
        name = os.path.basename(dst)
        problem = fsutil.valid_filename(name, fsutil.mount_of(os.path.dirname(dst)).fstype)
        if problem:
            raise OSError(errno.EINVAL, problem, dst)
        assert_writable(dst, follow=False)
        if state.move:
            assert_writable(src, follow=False)

        replace = merge = False
        if os.path.lexists(dst):
            if os.path.samestat(info, os.lstat(dst)):
                state.skipped = True
                return
            action, dst = self.resolve_conflict(src, dst)
            if action == "skip":
                state.skipped = True
                return
            replace, merge = action == "replace", action == "merge"

        if state.move and not merge:
            try:
                if replace:
                    os.replace(src, dst)
                else:
                    fsutil.rename_noreplace(src, dst)
            except OSError as error:
                if error.errno != errno.EXDEV:
                    raise
                state.cross = True
            else:
                state.renamed.append((src, dst, replace))
                self._advance(0, display_name(name))
                return

        if is_dir:
            with os.scandir(src) as iterator:  # zuerst lesen: ohne Leserecht nichts anlegen
                children = sorted(item.name for item in iterator)
            if not merge:
                os.mkdir(dst, 0o700)
                state.created.append(dst)
                stack.append(("metadata", src, dst))
            state.directories.append((src, dst, not merge))
            for child in reversed(children):
                stack.append(("item", os.path.join(src, child), os.path.join(dst, child)))
            return

        if stat.S_ISLNK(info.st_mode):
            self.copy_link(src, dst, replace)
        else:
            self.copy_file(src, dst, replace)
        if replace:
            state.replaced.add(dst)
        else:
            state.created.append(dst)
        state.copied.append((src, dst, info, replace))

    def _verify(self, state: _Transfer) -> None:
        for src, dst, info, _replaced in state.copied:
            if stat.S_ISREG(info.st_mode) and os.lstat(dst).st_size != info.st_size:
                self.error(f"{display_name(os.path.basename(src))}: Kopie unvollständig, Original bleibt erhalten")
                raise _ElementFailed

    def _rollback(self, state: _Transfer) -> None:
        """Entfernt die unfertige Zielkopie; die Quelle bleibt unangetastet."""
        for path in reversed(state.created):
            try:
                if os.path.isdir(path) and not os.path.islink(path):
                    os.chmod(path, 0o700)
                    os.rmdir(path)
                else:
                    os.unlink(path)
            except OSError:
                log.warning("Unfertiges Ziel bleibt liegen: %r", path)
        for src, dst, replaced in reversed(state.renamed):
            if not replaced:
                try:
                    fsutil.rename_noreplace(dst, src)
                except OSError:
                    log.warning("Konnte %r nicht zurückbewegen", dst)

    def _remove_sources(self, state: _Transfer) -> None:
        for src, _dst, info, _replaced in state.copied:
            try:
                now = os.lstat(src)
                if (now.st_size, now.st_mtime_ns) != (info.st_size, info.st_mtime_ns):
                    self.error(f"{display_name(os.path.basename(src))}: wurde währenddessen geändert, "
                               "Original bleibt erhalten")
                    state.skipped = True
                    continue
                os.unlink(src)
            except OSError as error:
                self.error(f"{display_name(os.path.basename(src))}: Original nicht löschbar "
                           f"({describe_error(error)})")
                state.skipped = True
        self._remove_empty_sources(state)

    def _remove_empty_sources(self, state: _Transfer) -> None:
        for src, _dst, _new in reversed(state.directories):
            try:
                os.rmdir(src)
            except OSError as error:
                if error.errno != errno.ENOTEMPTY:
                    self.error(f"{display_name(os.path.basename(src))}: {describe_error(error)}")
                state.skipped = True

    def _finish(self, state: _Transfer) -> None:
        """Verschiebereste aufräumen und Tags/Index informieren."""
        if not state.move:
            origin = {dst: src for src, dst, *_rest in state.directories + state.copied}
            for root in state.roots():
                if root in origin:
                    hooks.copied(origin[root], root)
            for src, dst, _info, replaced in state.copied:
                if replaced:
                    hooks.copied(src, dst)
            return
        if not state.cross:
            self._remove_empty_sources(state)  # zusammengeführte Quellordner
        for src, dst, _replaced in state.renamed:
            hooks.moved(src, dst)
        for src, dst, _info, _replaced in state.copied:
            if not os.path.lexists(src):
                hooks.moved(src, dst, False)
        for src, dst, _new in state.directories:
            if not os.path.lexists(src):
                hooks.moved(src, dst, False)


class _TransferJob(FileJob):
    MOVE = False

    def __init__(self, sources: list[str], destination: str):
        verb = "Verschiebe" if self.MOVE else "Kopiere"
        what = f"„{display_name(os.path.basename(sources[0]))}“" if len(sources) == 1 \
            else format_count(len(sources))
        super().__init__(f"{verb} {what} nach {display_name(os.path.basename(destination) or '/')}")
        self.sources = [os.path.abspath(s) for s in sources]
        self.destination = os.path.abspath(destination)
        self.open_folder = self.destination

    def busy(self) -> list[str]:
        return [*self.sources, self.destination]

    def _precheck(self, source: str) -> str | None:
        """Zielpfad oder None, wenn das Element nicht übertragen wird."""
        label = display_name(os.path.basename(source))
        if not os.path.lexists(source):
            self.error(f"{label}: Nicht gefunden")
            return None
        if os.path.isdir(source) and not os.path.islink(source) and fsutil.is_subpath(self.destination, source):
            self.error(f"{label}: Ein Ordner kann nicht in sich selbst kopiert/verschoben werden")
            return None
        name = os.path.basename(source)
        if os.path.realpath(os.path.dirname(source)) == os.path.realpath(self.destination):
            if self.MOVE:
                return None
            name = fsutil.unique_name(self.destination, name, "copy")
        return os.path.join(self.destination, name)

    def execute(self) -> None:
        assert_writable(self.destination)
        if not os.path.isdir(self.destination):
            self.error("Der Zielordner existiert nicht")
            return
        plan = [(source, target) for source in self.sources if (target := self._precheck(source))]
        self.report(-1.0, "Größe wird ermittelt …", force=True)
        needed = 0
        for source, _target in plan:
            if not self.MOVE or not fsutil.same_device(source, self.destination):
                needed += self.scan_size(source)[0]
        self._total_bytes = needed
        if needed:
            self.check_space(self.destination, needed)

        undo_items: list = []
        done = 0
        try:
            for source, target in plan:
                self.check()
                state = self.transfer(source, target, self.MOVE)
                if state is None:
                    continue
                done += self._record(source, target, state, undo_items)
        finally:
            verb = "verschoben" if self.MOVE else "kopiert"
            self.summary = f"{format_count(done)} {verb}"
            if undo_items:
                self.undo = UndoRecord("move" if self.MOVE else "copy", undo_items, self.summary)

    def _record(self, source: str, target: str, state: _Transfer, undo_items: list) -> int:
        """Merkt Rückgängig-Informationen; liefert 1, wenn etwas übertragen wurde."""
        if not (state.renamed or state.copied or state.created):
            return 0
        if not self.MOVE:
            for root in state.roots():
                undo_items.append((root, os.lstat(root).st_mtime_ns))
                self.results.append(root)
            if not state.roots():
                self.results.append(target)
            return 1
        whole = state.cross and not state.skipped and state.created[:1] == [target] and not state.replaced
        if whole:
            pairs = [(target, source)]
        else:
            pairs = [(dst, src) for src, dst, replaced in state.renamed if not replaced]
            pairs += [(dst, src) for src, dst, _info, replaced in state.copied
                      if not replaced and not os.path.lexists(src)]
        for new, old in pairs:
            if os.path.lexists(new):
                undo_items.append((new, old, os.lstat(new).st_mtime_ns))
        if os.path.lexists(target):
            self.results.append(target)
        else:
            self.results.extend(new for new, _old in pairs)
        return 1


class CopyJob(_TransferJob):
    MOVE = False


class MoveJob(_TransferJob):
    MOVE = True


class LinkJob(FileJob):
    def __init__(self, sources: list[str], destination: str):
        super().__init__(f"Verknüpfe {format_count(len(sources))}")
        self.sources = [os.path.abspath(s) for s in sources]
        self.destination = os.path.abspath(destination)

    def busy(self) -> list[str]:
        return [*self.sources, self.destination]

    def execute(self) -> None:
        items = []
        for source in self.sources:
            name = fsutil.unique_name(self.destination, f"Verknüpfung zu {os.path.basename(source)}", "number")
            target = os.path.join(self.destination, name)

            def make(source=source, target=target):
                assert_writable(target, follow=False)
                os.symlink(source, target)

            if self.attempt(source, make):
                hooks.created(target)
                items.append((target, os.lstat(target).st_mtime_ns))
                self.results.append(target)
        self.summary = f"{format_count(len(items), 'Verknüpfung', 'Verknüpfungen')} erstellt"
        if items:
            self.undo = UndoRecord("create", items, self.summary)


class RenameJob(FileJob):
    def __init__(self, path: str, new_name: str):
        super().__init__(f"Benenne „{display_name(os.path.basename(path))}“ um")
        self.path = os.path.abspath(path)
        self.new_name = new_name

    def busy(self) -> list[str]:
        return [self.path]

    def execute(self) -> None:
        parent = os.path.dirname(self.path)
        problem = fsutil.valid_filename(self.new_name, fsutil.mount_of(parent).fstype)
        if problem:
            self.error(problem)
            return
        target = os.path.join(parent, self.new_name)
        if target == self.path:
            return
        assert_writable(self.path, follow=False)
        assert_writable(target, follow=False)
        try:
            same = os.path.lexists(target) and os.path.samestat(os.lstat(self.path), os.lstat(target))
            if same and os.path.basename(self.path).casefold() == self.new_name.casefold():
                os.rename(self.path, target)  # nur Groß/Klein auf vfat/exfat
            else:
                fsutil.rename_noreplace(self.path, target)
        except FileExistsError:
            self.error(f"„{display_name(self.new_name)}“ existiert bereits. Es wurde nichts überschrieben.")
            return
        except OSError as error:
            self.error(f"Umbenennen fehlgeschlagen: {describe_error(error)}")
            return
        hooks.moved(self.path, target)
        self.results.append(target)
        self.summary = f"Umbenannt in „{display_name(self.new_name)}“"
        self.undo = UndoRecord("rename", [(target, self.path, os.lstat(target).st_mtime_ns)], self.summary)


class _CreateJob(FileJob):
    def __init__(self, title: str, parent: str, name: str):
        super().__init__(title)
        self.parent_dir = os.path.abspath(parent)
        self.name = name

    def busy(self) -> list[str]:
        return [self.parent_dir]

    def create(self, target: str) -> None:
        raise NotImplementedError

    def execute(self) -> None:
        problem = fsutil.valid_filename(self.name, fsutil.mount_of(self.parent_dir).fstype)
        if problem:
            self.error(problem)
            return
        name = fsutil.unique_name(self.parent_dir, self.name, "number", is_dir=isinstance(self, CreateFolderJob))
        target = os.path.join(self.parent_dir, name)
        assert_writable(target, follow=False)
        try:
            self.create(target)
        except OSError as error:
            self.error(f"{display_name(name)}: {describe_error(error)}")
            return
        hooks.created(target)
        self.results.append(target)
        self.summary = f"„{display_name(name)}“ erstellt"
        self.undo = UndoRecord("create", [(target, os.lstat(target).st_mtime_ns)], self.summary)


class CreateFolderJob(_CreateJob):
    def __init__(self, parent: str, name: str = "Neuer Ordner"):
        super().__init__("Erstelle Ordner", parent, name)

    def create(self, target: str) -> None:
        os.mkdir(target)


class CreateFileJob(_CreateJob):
    def __init__(self, parent: str, name: str = "Neue Datei", template: str | None = None):
        super().__init__("Erstelle Datei", parent, name)
        self.template = template

    def create(self, target: str) -> None:
        data = None
        if self.template:
            data = open(self.template, "rb")
        try:
            with open(target, "xb") as handle:
                if data:
                    shutil.copyfileobj(data, handle)
        finally:
            if data:
                data.close()


class TrashJob(FileJob):
    def __init__(self, sources: list[str]):
        super().__init__(f"In den Papierkorb: {format_count(len(sources))}")
        self.sources = [os.path.abspath(s) for s in sources]

    def busy(self) -> list[str]:
        return self.sources

    def execute(self) -> None:
        moved, unavailable = [], []
        try:
            for number, source in enumerate(self.sources):
                self.report(number / len(self.sources), display_name(os.path.basename(source)))
                reason = protected_reason(source)
                if reason:
                    self.error(reason)
                    continue

                def put(source=source):
                    try:
                        item = trash.trash(source)
                    except trash.TrashUnavailable:
                        unavailable.append(source)
                        return
                    moved.append(item)
                    hooks.trashed(source, item.file_path)

                self.attempt(source, put)
            if unavailable:
                self._offer_delete(unavailable)
        finally:
            self.summary = f"{format_count(len(moved))} in den Papierkorb verschoben"
            if moved:
                self.undo = UndoRecord("trash", moved, self.summary)

    def _offer_delete(self, sources: list[str]) -> None:
        what = f"„{display_name(os.path.basename(sources[0]))}“" if len(sources) == 1 else format_count(len(sources))
        if not self.confirm(f"Kein Papierkorb verfügbar. {what} endgültig löschen?",
                            "Dies kann nicht rückgängig gemacht werden.", "Endgültig löschen"):
            return
        for source in sources:
            if self.attempt(source, lambda source=source: trash.remove_tree(source)):
                hooks.deleted(source)


class DeleteJob(FileJob):
    """Endgültiges Löschen (die Bestätigung holt die Oberfläche vorher ein)."""

    def __init__(self, sources: list[str]):
        super().__init__(f"Lösche {format_count(len(sources))}")
        self.sources = [os.path.abspath(s) for s in sources]

    def busy(self) -> list[str]:
        return self.sources

    def execute(self) -> None:
        count = 0
        trashed_files = {item.file_path for item in trash.list_items()}
        for number, source in enumerate(self.sources):
            self.check()
            self.report(number / len(self.sources), display_name(os.path.basename(source)))
            reason = protected_reason(source)
            if reason:
                self.error(reason)
                continue
            item = trash.item_for_path(source) if source in trashed_files else None

            def remove(source=source, item=item):
                if item:
                    trash.delete_forever(item)
                else:
                    trash.remove_tree(source)

            if self.attempt(source, remove):
                hooks.deleted(source)
                count += 1
        self.summary = f"{format_count(count)} endgültig gelöscht"


class RestoreJob(FileJob):
    def __init__(self, items: list[trash.TrashedItem]):
        super().__init__(f"Stelle {format_count(len(items))} wieder her")
        self.items = list(items)

    def busy(self) -> list[str]:
        return [item.file_path for item in self.items]

    def execute(self) -> None:
        count = 0
        for item in self.items:

            def resolver(entry, target):
                return self.resolve_conflict(entry.file_path, target)[0]

            def put_back(item=item, resolver=resolver):
                nonlocal count
                target = trash.restore(item, resolver)
                if target:
                    hooks.restored(item.file_path, target)
                    self.results.append(target)
                    count += 1

            self.attempt(item.orig_path or item.file_path, put_back)
        self.summary = f"{format_count(count)} wiederhergestellt"


class EmptyTrashJob(FileJob):
    def __init__(self):
        super().__init__("Leere den Papierkorb")

    def execute(self) -> None:
        items = trash.list_items()
        for number, item in enumerate(items):
            self.check()
            self.report(number / len(items), display_name(item.name))
            if self.attempt(item.file_path, lambda item=item: trash.delete_forever(item)):
                hooks.deleted(item.file_path)
        for message in trash.empty_all():
            self.error(message)
        self.summary = "Papierkorb geleert"


class ChmodJob(FileJob):
    def __init__(self, path: str, mode: int):
        super().__init__("Ändere Rechte")
        self.path = os.path.abspath(path)
        self.mode = mode

    def execute(self) -> None:
        assert_writable(self.path)
        try:
            info = os.lstat(self.path)
            if stat.S_ISLNK(info.st_mode):
                self.error("Rechte von Verknüpfungen können nicht geändert werden")
            elif info.st_uid != os.getuid():
                self.error("Nur eigene Dateien können geändert werden")
            else:
                os.chmod(self.path, stat.S_IMODE(self.mode))
                self.summary = "Rechte geändert"
        except OSError as error:
            self.error(f"Rechte ändern fehlgeschlagen: {describe_error(error)}")


class UndoJob(FileJob):
    """Nimmt einen Eintrag zurück; prüft vorher, dass der Zustand noch passt."""

    def __init__(self, record: UndoRecord):
        super().__init__(f"Rückgängig: {record.title}")
        self.record = record
        self.summary = f"Rückgängig: {record.title}"

    def busy(self) -> list[str]:
        if self.record.kind == "trash":
            return [item.file_path for item in self.record.items]
        return [item[0] for item in self.record.items]

    def _refuse(self, path: str, reason: str) -> None:
        self.error(f"Kann nicht rückgängig gemacht werden: „{display_name(os.path.basename(path))}“ {reason}")
        self.summary = ""

    def _unchanged(self, path: str, mtime_ns: int) -> bool:
        if not os.path.lexists(path):
            self._refuse(path, "ist nicht mehr am erwarteten Ort.")
            return False
        if os.lstat(path).st_mtime_ns != mtime_ns:
            self._refuse(path, "wurde inzwischen geändert.")
            return False
        return True

    def execute(self) -> None:
        kind, items = self.record.kind, self.record.items
        if kind in ("move", "rename"):
            sources = {new for new, _old, _time in items}
            for new, old, mtime_ns in items:
                if not self._unchanged(new, mtime_ns):
                    return
                if os.path.lexists(old) and old not in sources:
                    self._refuse(old, "existiert inzwischen wieder.")
                    return
            if kind == "rename" and len(items) > 1:
                from .batchrename import rename_two_phase

                rename_two_phase([(new, old) for new, old, _time in items])
                return
            for new, old, _time in reversed(items):
                self.check()
                assert_writable(old, follow=False)
                os.makedirs(os.path.dirname(old), exist_ok=True)
                if self.transfer(new, old, True) is None:
                    return
        elif kind in ("create", "copy"):
            if not all(self._unchanged(path, mtime_ns) for path, mtime_ns in items):
                return
            for path, _time in items:
                self.check()

                def put(path=path):
                    item = trash.trash(path)
                    hooks.trashed(path, item.file_path)

                self.attempt(path, put)
        elif kind == "trash":
            for item in items:
                if not os.path.lexists(item.file_path):
                    self._refuse(item.orig_path, "liegt nicht mehr im Papierkorb.")
                    return
                if os.path.lexists(item.orig_path):
                    self._refuse(item.orig_path, "existiert inzwischen wieder.")
                    return
            for item in items:

                def put_back(item=item):
                    target = trash.restore(item)
                    if target:
                        hooks.restored(item.file_path, target)

                self.attempt(item.orig_path, put_back)
        elif kind == "tag":
            if hooks.tags is None:
                self.error("Tags sind nicht verfügbar")
                return
            for path, previous in items:
                hooks.tags.replace_tags(path, previous)

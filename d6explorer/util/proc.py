"""Sicheres Ausführen externer Programme (immer Argumentliste, nie über eine Shell)."""
from __future__ import annotations

import logging
import os
import re
import shutil
import signal
import subprocess
import threading

log = logging.getLogger(__name__)

_SPLIT = re.compile(rb"[\r\n\x08]+")


def which(*names: str) -> str | None:
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


_APPIMAGE_VARS = ("D6X_APPIMAGE", "APPDIR", "APPIMAGE", "ARGV0", "OWD")


def in_appimage() -> bool:
    return os.environ.get("D6X_APPIMAGE") == "1" and bool(os.environ.get("APPIMAGE"))


def host_env(env: dict | None = None) -> dict:
    """Umgebung für fremde Programme: von der AppImage veränderte Variablen zurücksetzen."""
    result = dict(os.environ if env is None else env)
    if "D6X_APPIMAGE" not in result and "D6X_HOST_SAVED" not in result:
        return result
    for name in result.get("D6X_HOST_SAVED", "").split():
        original = result.get(f"D6X_HOST_{name}")
        if original is None:
            result.pop(name, None)
        else:
            result[name] = original
    for name in list(result):
        if name.startswith("D6X_HOST_") or name in _APPIMAGE_VARS:
            del result[name]
    return result


def spawn_detached(program: str, args: list[str], cwd: str | None = None) -> bool:
    """Startet ein fremdes Programm unabhängig von d6Explorer."""
    from PySide6.QtCore import QProcess, QProcessEnvironment

    environment = QProcessEnvironment()
    for key, value in host_env().items():
        environment.insert(key, value)
    process = QProcess()
    process.setProgram(program)
    process.setArguments(list(args))
    if cwd:
        process.setWorkingDirectory(cwd)
    process.setProcessEnvironment(environment)
    started = process.startDetached()
    return bool(started[0] if isinstance(started, tuple) else started)


def c_env(env: dict | None = None) -> dict:
    """Umgebung mit unübersetzten Programmausgaben, Dateinamen bleiben UTF-8."""
    result = host_env(env)
    result["LC_ALL"] = "C.UTF-8"
    result.pop("LANGUAGE", None)
    return result


def run(args: list[str], timeout: float | None = 30, env: dict | None = None,
        cwd: str | None = None) -> subprocess.CompletedProcess:
    if not isinstance(args, (list, tuple)):
        raise TypeError("args muss eine Liste sein")
    return subprocess.run(
        list(args), stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, env=c_env(env),
        cwd=cwd, encoding="utf-8", errors="surrogateescape", check=False)


class CancellableProcess:
    """Externer Prozess in eigener Prozessgruppe, zeilenweise gelesen und abbrechbar."""

    def __init__(self, args: list[str], cwd: str | None = None, stdin=subprocess.DEVNULL,
                 stderr=subprocess.STDOUT):
        self.args = list(args)
        self._lock = threading.Lock()
        self.cancelled = False
        self.tail: list[str] = []
        self.process = subprocess.Popen(
            self.args, cwd=cwd, stdin=stdin, stdout=subprocess.PIPE, stderr=stderr,
            start_new_session=True, env=c_env())

    def _remember(self, line: str) -> None:
        self.tail.append(line)
        if len(self.tail) > 200:
            del self.tail[:100]

    def read_all(self) -> tuple[str, str]:
        """Gesamte Ausgabe (stdout, stderr) ohne Zeilenaufteilung."""
        output, errors = self.process.communicate()
        return (output or b"").decode("utf-8", "surrogateescape"), (errors or b"").decode("utf-8", "replace")

    def read_lines(self):
        """Liefert Zeilen; trennt auch an \\r und Rückschritt (Fortschrittsanzeigen)."""
        stream = self.process.stdout
        buffer = b""
        while True:
            chunk = os.read(stream.fileno(), 65536)
            if not chunk:
                break
            buffer += chunk
            parts = _SPLIT.split(buffer)
            buffer = parts.pop()
            # Prozentangaben stehen oft ohne Zeilenende am Pufferende.
            if buffer.rstrip().endswith(b"%"):
                parts.append(buffer)
                buffer = b""
            for part in parts:
                line = part.decode("utf-8", "surrogateescape")
                if line.strip():
                    self._remember(line)
                    yield line
        if buffer.strip():
            line = buffer.decode("utf-8", "surrogateescape")
            self._remember(line)
            yield line

    def wait(self) -> int:
        code = self.process.wait()
        if self.process.stdout:
            self.process.stdout.close()
        if self.process.stderr:
            self.process.stderr.close()
        return code

    def _signal(self, number: int) -> None:
        try:
            os.killpg(self.process.pid, number)
        except (ProcessLookupError, PermissionError):
            pass

    def cancel(self) -> None:
        with self._lock:
            if self.cancelled or self.process.poll() is not None:
                self.cancelled = True
                return
            self.cancelled = True
        self._signal(signal.SIGTERM)

        def force():
            if self.process.poll() is None:
                self._signal(signal.SIGKILL)

        timer = threading.Timer(2.0, force)
        timer.daemon = True
        timer.start()

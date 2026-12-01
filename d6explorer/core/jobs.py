"""Hintergrundvorgänge mit Fortschritt, Abbruch und Rückfragen."""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Signal

from ..util.lifetime import keep_until_finished

log = logging.getLogger(__name__)


class Cancelled(Exception):
    """Der Vorgang wurde abgebrochen."""


@dataclass
class Question:
    kind: str  # conflict | error | password | confirm
    data: dict = field(default_factory=dict)


@dataclass
class JobResult:
    ok: bool
    cancelled: bool = False
    errors: list = field(default_factory=list)
    summary: str = ""
    undo: object = None
    details: str = ""


class Job(QObject):
    progress = Signal(float, str)
    question = Signal(object)
    finished = Signal(object)

    def __init__(self, title: str):
        super().__init__()
        self.title = title
        self.errors: list[str] = []
        self.summary = ""
        self.undo = None
        self.details = ""
        self.open_folder: str | None = None  # Ziel für "Ordner öffnen"
        self.results: list[str] = []  # erzeugte/verschobene Zielpfade
        self.select_results = True  # Ziele nach dem Vorgang in der Ansicht markieren
        self.on_done = None  # Rückruf im GUI-Thread: on_done(JobResult)
        self.owner = None  # Fenster, das den Vorgang gestartet hat
        self.resolver = None  # beantwortet Rückfragen direkt (Tests, Skripte)
        self.fraction = -1.0
        self.detail = ""
        self.started_at = 0.0
        self.result: JobResult | None = None
        self.interactive = False
        self._cancel = threading.Event()
        self._answered = threading.Event()
        self._reply = None
        self._last_report = 0.0

    # -- Steuerung (GUI-Thread)
    def cancel(self) -> None:
        self._cancel.set()
        self._answered.set()

    def answer(self, reply) -> None:
        self._reply = reply
        self._answered.set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    # -- Hilfen (Worker-Thread)
    def check(self) -> None:
        if self._cancel.is_set():
            raise Cancelled

    def ask(self, question: Question):
        """Blockiert den Worker bis zur Antwort; bei Abbruch None."""
        self.check()
        if self.resolver is not None:
            return self.resolver(question)
        if not self.interactive:
            return None
        self._answered.clear()
        self._reply = None
        if self._cancel.is_set():
            raise Cancelled
        self.question.emit(question)
        self._answered.wait()
        self.check()
        return self._reply

    def report(self, fraction: float, detail: str = "", force: bool = False) -> None:
        self.fraction, self.detail = fraction, detail
        now = time.monotonic()
        if force or now - self._last_report >= 0.1:
            self._last_report = now
            try:
                self.progress.emit(fraction, detail)
            except RuntimeError:
                pass

    def error(self, message: str) -> None:
        log.warning("%s: %s", self.title, message)
        self.errors.append(message)

    # -- Ablauf
    def execute(self) -> None:
        raise NotImplementedError

    def cleanup(self) -> None:
        """Wird immer ausgeführt, auch bei Abbruch und Fehlern."""

    def busy(self) -> list[str]:
        """Pfade, die der Vorgang benutzt (Sperre beim Auswerfen)."""
        return []

    def run(self) -> None:
        self.started_at = time.monotonic()
        cancelled = False
        try:
            self.check()
            self.execute()
        except Cancelled:
            cancelled = True
        except PermissionError as error:
            self.error(str(error) if "Testschutz" in str(error) else f"Zugriff verweigert: {error.filename or error}")
        except Exception as error:
            log.exception("Vorgang fehlgeschlagen: %s", self.title)
            self.error(str(error))
        finally:
            try:
                self.cleanup()
            except Exception:
                log.exception("Aufräumen fehlgeschlagen: %s", self.title)
        cancelled = cancelled or self._cancel.is_set()
        self.result = JobResult(ok=not self.errors and not cancelled, cancelled=cancelled, errors=list(self.errors),
                                summary=self.summary, undo=self.undo, details=self.details)
        try:
            self.finished.emit(self.result)
        except RuntimeError:
            pass

    def run_sync(self) -> JobResult:
        self.run()
        return self.result


class JobManager(QObject):
    """Führt höchstens drei Vorgänge gleichzeitig aus, weitere warten."""

    job_added = Signal(object)
    job_removed = Signal(object)
    job_question = Signal(object, object)
    job_finished = Signal(object, object)
    MAX_PARALLEL = 3

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.active: list[Job] = []
        self.waiting: deque[Job] = deque()
        self._threads: dict[Job, threading.Thread] = {}

    def jobs(self) -> list[Job]:
        return self.active + list(self.waiting)

    def submit(self, job: Job) -> None:
        job.interactive = True
        # Signale an gebundene Methoden: Zustellung im GUI-Thread.
        job.question.connect(self._on_question)
        job.finished.connect(self._on_finished)
        self.job_added.emit(job)
        self.waiting.append(job)
        self._start_next()

    def _start_next(self) -> None:
        while self.waiting and len(self.active) < self.MAX_PARALLEL:
            job = self.waiting.popleft()
            self.active.append(job)
            thread = threading.Thread(target=job.run, daemon=True, name="job")
            self._threads[job] = thread
            thread.start()

    def _on_question(self, question) -> None:
        job = self.sender()
        if job is not None:
            self.job_question.emit(job, question)

    def _on_finished(self, result) -> None:
        job = self.sender()
        if job is None:
            return
        if job in self.active:
            self.active.remove(job)
        thread = self._threads.pop(job, None)
        if thread is not None:
            keep_until_finished(job, [thread])
        self.job_finished.emit(job, result)
        self.job_removed.emit(job)
        self._start_next()

    def cancel(self, job: Job) -> None:
        job.cancel()
        if job in self.waiting:
            self.waiting.remove(job)
            job.result = JobResult(ok=False, cancelled=True)
            self.job_finished.emit(job, job.result)
            self.job_removed.emit(job)

    def busy_paths(self) -> set[str]:
        return {path for job in self.jobs() for path in job.busy()}

    def shutdown(self, timeout: float = 10.0) -> None:
        """Bricht alles ab und wartet, damit keine halben Dateien zurückbleiben."""
        for job in self.jobs():
            job.cancel()
        self.waiting.clear()
        deadline = time.monotonic() + timeout
        for thread in list(self._threads.values()):
            thread.join(max(0.0, deadline - time.monotonic()))

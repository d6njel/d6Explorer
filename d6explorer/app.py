"""Programmstart: Kommandozeile, Einzelinstanz, Protokoll und gemeinsame Dienste."""
from __future__ import annotations

import argparse
import gc
import logging
import os
import subprocess
import sys
import threading
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path

from PySide6.QtCore import QLibraryInfo, QObject, Qt, QTimer, QTranslator, Signal
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from . import APP_ID, APP_NAME, VERSION, paths
from .core import clipboard, dbus_service, fileops
from .core.bookmarks import Bookmarks
from .core.devices import DeviceMonitor
from .core.jobs import JobManager
from .core.location import Location, path_from_uri
from .core.search.engine import SearchEngine
from .core.search.index import SearchIndex
from .core.tags import TagStore
from .core.foldersizes import FolderSizer
from .core.thumbnails import ThumbnailLoader
from .core.undo import UndoStack
from .safety import assert_writable
from .settings import Settings
from .util import proc
from .util.lifetime import release_finished
from .ui import icons
from .core import background
from .ui.dialogs import confirm, error as error_dialog
from .ui.dialogs.conflict import ConflictDialog
from .ui.dialogs.password import PasswordDialog
from .ui.mainwindow import SAVABLE_SCHEMES, MainWindow
from .ui.pane import ThumbnailStore
from .ui.theme import ThemeManager

log = logging.getLogger(__name__)
IDLE_QUIT_MS = 5 * 60 * 1000


class AppContext(QObject):
    """Dienste, die sich alle Fenster teilen."""

    crashed = Signal(str)

    def __init__(self, app: QApplication, background_services: bool = True):
        super().__init__()
        self.app = app
        self.windows: list[MainWindow] = []
        self.cut_paths: set[str] = set()
        self.settings = Settings()
        self.theme = ThemeManager(app, self.settings, self)
        self.index = self._try("Suchindex", lambda: SearchIndex(self.settings, parent=self))
        self.tags = self._try("Tags", lambda: TagStore(settings=self.settings, index=self.index, parent=self))
        fileops.set_hooks(tags=self.tags, index=self.index)
        self.engine = SearchEngine(self.settings, self.index, self.tags, self)
        self.bookmarks = Bookmarks(parent=self)
        self.jobs = JobManager(self)
        self.jobs.job_question.connect(self._question)
        self.jobs.job_finished.connect(self._job_finished)
        self.undo = UndoStack(self)
        self.monitor = DeviceMonitor(self)
        self.folder_sizes = FolderSizer(self)
        self.thumbnail_loader = ThumbnailLoader(self.settings, self)
        self.thumbnails = ThumbnailStore(self.thumbnail_loader, self)
        self.idle_timer = QTimer(self, singleShot=True, interval=IDLE_QUIT_MS)
        self.idle_timer.timeout.connect(app.quit)
        self.service_mode = False
        self._shut_down = False
        self.theme.apply()
        self.crashed.connect(self._show_crash)
        QGuiApplication.clipboard().dataChanged.connect(self.update_cut_paths)
        self.update_cut_paths()
        self.settings.changed.connect(self._setting_changed)
        if background_services:
            self.monitor.start()
            if self.index is not None and self.index.enabled:
                self.index.start()
            if self.tags is not None:
                background.run(self.tags.repair)

    @staticmethod
    def _try(name: str, factory):
        """Ein defekter Zusatzdienst darf den Start nicht verhindern."""
        try:
            return factory()
        except Exception:
            log.exception("%s nicht verfügbar", name)
            return None

    def _setting_changed(self, key: str) -> None:
        if key == "index_enabled" and self.index is not None:
            if self.settings.get(key):
                self.index.start()
                self.index.request_update()
            else:
                self.index.stop()

    # -- Fenster
    def new_window(self, locations: list[Location] | None = None, select: list[str] | None = None) -> MainWindow:
        window = MainWindow(self, locations, select)
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.windows.append(window)
        self.idle_timer.stop()
        window.show()
        return window

    def window_closed(self, window) -> None:
        if window in self.windows:
            self.windows.remove(window)
        if not self.windows and self.service_mode:
            self.idle_timer.start()

    def active_window(self) -> MainWindow | None:
        active = QApplication.activeWindow()
        while active is not None and active not in self.windows:
            active = active.parentWidget()
        return active or (self.windows[-1] if self.windows else None)

    def may_close(self, window) -> bool:
        """Beim letzten Fenster mit laufenden Vorgängen nachfragen."""
        if len(self.windows) > 1 or not self.jobs.jobs() or self.service_mode:
            return True
        if not confirm.ask(window, "Es laufen noch Vorgänge – abbrechen und beenden?",
                           accept="Abbrechen und beenden", destructive=True):
            return False
        self.jobs.shutdown()
        return True

    def quit(self) -> None:
        for window in list(self.windows):
            if not window.close():
                return
        self.app.quit()

    def shutdown(self) -> None:
        if self._shut_down:
            return
        self._shut_down = True
        self.jobs.shutdown()
        self.theme.stop()
        self.engine.cancel_all()
        self.monitor.stop()
        self.thumbnail_loader.stop()
        self.folder_sizes.stop()
        if self.index is not None:
            self.index.stop()
            self.index.close()
        fileops.set_hooks()
        if self.tags is not None:
            self.tags.close()

    # -- Gemeinsames
    def update_cut_paths(self) -> None:
        found = clipboard.get_files()
        cut = set(found[0]) if found and found[1] else set()
        if cut != self.cut_paths:
            self.cut_paths = cut
            for window in self.windows:
                for pane in window.panes():
                    pane.view.viewport().update()

    def devices_dirty(self) -> None:
        self.monitor.refresh()

    def release_path(self, mountpoint: str) -> None:
        """Alle Ansichten von einem Laufwerk wegbewegen, bevor es ausgehängt wird."""
        self.thumbnails.clear_requests()
        self.engine.cancel_all()
        prefix = mountpoint.rstrip("/") + "/"
        for window in self.windows:
            for pane in window.panes():
                location = pane.location
                if location.scheme == "search":
                    pane.stop_search()
                    location = pane.location
                if location.is_file and (location.path == mountpoint or location.path.startswith(prefix)):
                    pane.navigate(Location.file(paths.home()))

    # -- Vorgänge
    def submit(self, job) -> None:
        self.jobs.submit(job)

    def _question(self, job, question) -> None:
        parent = job.owner
        if parent not in self.windows:
            parent = self.active_window()
        data = question.data
        reply = None
        try:
            if question.kind == "conflict":
                dialog = ConflictDialog(parent, data)
                dialog.exec()
                reply = dialog.reply()
            elif question.kind == "error":
                dialog = error_dialog.ErrorDialog(parent, data["path"], data["message"])
                dialog.exec()
                reply = dialog.choice()
            elif question.kind == "password":
                dialog = PasswordDialog(parent, data["archive"], data["wrong"])
                if dialog.exec() == QDialog.DialogCode.Accepted:
                    reply = dialog.value()
            elif question.kind == "confirm":
                reply = confirm.ask(parent, data["text"], data["detail"], data["accept"])
        finally:
            job.answer(reply)

    def _job_finished(self, job, result) -> None:
        self.undo.push(result.undo)
        window = job.owner
        if window not in self.windows:
            window = self.active_window()
        for other in self.windows:
            for pane in other.panes():
                pane.refresh_after_job()
            other.sidebar.refresh_state()
            other.statusbar.refresh_usage()
        if window is not None:
            if job.results and job.select_results:
                self._select_results(window, job.results)
            self._notify(window, job, result)
        if job.on_done is not None:
            job.on_done(result)

    @staticmethod
    def _select_results(window, results: list[str]) -> None:
        pane = window.current_pane()
        here = pane.current_directory()
        visible = [p for p in results if os.path.dirname(p) == here]
        if visible:
            pane.select_when_present(visible)

    def _notify(self, window, job, result) -> None:
        if result.errors:
            error_dialog.report(window, job.title, result.errors, result.details)
            return
        if result.cancelled:
            window.toast(f"Abgebrochen: {job.title}")
            return
        if not result.summary or result.summary.startswith("0 "):
            return
        if getattr(job, "warnings", None):
            error_dialog.report(window, result.summary, job.warnings)
        if result.undo is not None and not result.summary.startswith("Rückgängig"):
            window.toast(result.summary, "Rückgängig", window.undo)
        elif job.open_folder and type(job).__name__ in ("ExtractJob", "CompressJob"):
            folder = job.open_folder
            window.toast(result.summary, "Ordner öffnen",
                         lambda: window.current_pane().navigate(Location.file(folder)))
        else:
            window.toast(result.summary)

    # -- Aufrufe von außen (D-Bus, zweite Instanz)
    def _activate(self, window, startup_id: str = "") -> None:
        if startup_id:
            os.environ["XDG_ACTIVATION_TOKEN"] = startup_id
        if window.isMinimized():
            window.showNormal()
        window.raise_()
        window.activateWindow()

    def _window_for_request(self, location: Location) -> tuple[MainWindow, bool]:
        """(Fenster, neu angelegt)."""
        window = self.active_window()
        if window is None:
            return self.new_window([location]), True
        return window, False

    def open_uris(self, uris: list[str], new_window: bool) -> None:
        requests: list[tuple[Location, list[str] | None]] = []
        for uri in uris:
            select = uri.startswith("select:")
            location = Location.parse(uri[len("select:"):] if select else uri)
            if location.is_file and (select or os.path.isfile(location.path)):
                requests.append((Location.file(os.path.dirname(location.path)), [location.path]))
            else:
                requests.append((location, None))
        if new_window or not self.windows:
            first = requests[0] if requests else (Location.file(paths.home()), None)
            window = self.new_window([first[0]], first[1])
            requests = requests[1:]
        else:
            window = self.active_window()
        for location, selected in requests:
            if location.scheme == "network" and "://" in location.path:
                window.connect_server(location.path)
            else:
                window.open_tab(location, select=selected)
        self._activate(window)

    @staticmethod
    def _local_paths(uris: list[str]) -> list[str]:
        return [p for p in (path_from_uri(u) for u in uris) if p]

    def show_folders(self, uris: list[str], startup_id: str) -> None:
        window = None
        for path in self._local_paths(uris):
            location = Location.file(path)
            if window is None:
                window, created = self._window_for_request(location)
                if created:
                    continue
            window.open_tab(location)
        if window is not None:
            self._activate(window, startup_id)

    def show_items(self, uris: list[str], startup_id: str) -> None:
        grouped: dict[str, list[str]] = {}
        for path in self._local_paths(uris):
            grouped.setdefault(os.path.dirname(path), []).append(path)
        window = None
        for folder, items in grouped.items():
            location = Location.file(folder)
            if window is None:
                window = self.active_window()
                if window is None:
                    window = self.new_window([location], items)
                    continue
            window.open_tab(location, select=items)
        if window is not None:
            self._activate(window, startup_id)

    def show_properties(self, uris: list[str], startup_id: str) -> None:
        files = [p for p in self._local_paths(uris) if os.path.lexists(p)]
        if not files:
            return
        window, _created = self._window_for_request(Location.file(os.path.dirname(files[0])))
        self._activate(window, startup_id)
        window.show_properties(files)

    # -- Unerwartete Fehler
    def _show_crash(self, text: str) -> None:
        parent = self.active_window()
        if parent is None or getattr(self, "_crash_open", False):
            return
        self._crash_open = True
        box = QMessageBox(QMessageBox.Icon.Warning, APP_NAME,
                          "Es ist ein unerwarteter Fehler aufgetreten.", QMessageBox.StandardButton.Ok, parent)
        box.setInformativeText(f"Details stehen in:\n{paths.cache_dir() / 'd6explorer.log'}")
        box.setDetailedText(text)
        box.finished.connect(lambda _r: setattr(self, "_crash_open", False))
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.open()


def setup_logging() -> None:
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    handlers[0].setLevel(logging.WARNING)
    try:
        target = paths.cache_dir() / "d6explorer.log"
        assert_writable(target)
        handlers.append(RotatingFileHandler(target, maxBytes=1_000_000, backupCount=3, encoding="utf-8",
                                            errors="backslashreplace"))
    except OSError as problem:
        print(f"Keine Protokolldatei: {problem}", file=sys.stderr)
    for handler in handlers:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root.addHandler(handler)


def install_excepthooks(context: AppContext) -> None:
    def handle(kind, value, trace) -> None:
        if issubclass(kind, KeyboardInterrupt):
            context.app.quit()
            return
        text = "".join(traceback.format_exception(kind, value, trace))
        log.error("Unbehandelter Fehler:\n%s", text)
        try:
            context.crashed.emit(text)
        except RuntimeError:
            pass

    sys.excepthook = handle
    threading.excepthook = lambda args: handle(args.exc_type, args.exc_value, args.exc_traceback)


class GuiGarbageCollector(QObject):
    """Räumt zyklischen Speicher ausschließlich im GUI-Thread auf.

    Python würde sonst in dem Thread aufräumen, der gerade viel anlegt, und dort
    auch Qt-Objekte geschlossener Fenster zerstören. Das führt zu Abstürzen.
    """

    def __init__(self, parent: QObject):
        super().__init__(parent)
        self.thresholds = gc.get_threshold()
        gc.disable()
        self.timer = QTimer(self, interval=1000)
        self.timer.timeout.connect(self.collect)
        self.timer.start()

    def collect(self) -> None:
        counts = gc.get_count()
        if counts[0] <= self.thresholds[0]:
            return
        generation = 0
        if counts[1] > self.thresholds[1]:
            generation = 2 if counts[2] > self.thresholds[2] else 1
        gc.collect(generation)
        release_finished()


def create_application(argv: list[str]) -> QApplication:
    app = QApplication.instance() or QApplication(argv)
    if app.findChild(GuiGarbageCollector) is None:
        GuiGarbageCollector(app)
    app.setApplicationName(APP_ID)
    app.setApplicationDisplayName(APP_NAME)
    app.setApplicationVersion(VERSION)
    app.setDesktopFileName(APP_ID)
    # Kontextmenü erst beim Loslassen, damit Ziehen mit rechter Taste möglich ist.
    hints = QGuiApplication.styleHints()
    if hasattr(hints, "setContextMenuTrigger"):
        hints.setContextMenuTrigger(Qt.ContextMenuTrigger.Release)
    translator = QTranslator(app)
    if translator.load("qtbase_de", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(translator)
    icons.init_theme()
    own_icon = Path(__file__).resolve().parent / "resources" / "d6explorer.svg"
    app.setWindowIcon(QIcon.fromTheme(APP_ID, QIcon(str(own_icon))))
    return app


def parse_arguments(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog=APP_ID, description="d6Explorer – Dateimanager")
    parser.add_argument("paths", nargs="*", metavar="PFAD|URI", help="Ordner oder Dateien öffnen")
    parser.add_argument("--new-window", action="store_true", help="in neuem Fenster öffnen")
    parser.add_argument("--select", metavar="DATEI", help="Ordner der Datei öffnen und sie markieren")
    parser.add_argument("--dbus-service", action="store_true", help="ohne Fenster auf D-Bus-Aufrufe warten")
    parser.add_argument("--integrate", action="store_true", help="ins Startmenü aufnehmen und beenden")
    parser.add_argument("--remove-integration", action="store_true",
                        help="aus dem Startmenü entfernen und beenden")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {VERSION}")
    return parser.parse_args(argv)


def argument_uris(arguments: argparse.Namespace) -> list[str]:
    """Relative Pfade werden vor dem Weiterreichen absolut gemacht."""
    here = os.getcwd()
    uris = [Location.parse(p, here).to_uri() for p in arguments.paths]
    if arguments.select:
        uris.append("select:" + Location.parse(arguments.select, here).to_uri())
    return uris


def start_locations(settings: Settings) -> list[Location]:
    if settings.get("restore_tabs"):
        found = [Location.parse(uri) for uri in settings.get("last_tabs") if isinstance(uri, str)]
        usable = [location for location in found
                  if location.scheme in SAVABLE_SCHEMES and (not location.is_file or os.path.isdir(location.path))]
        if usable:
            return usable
    return [Location.file(paths.home())]


class _Handler:
    """Nimmt D-Bus-Aufrufe entgegen, sobald der Kontext bereit ist."""

    context: AppContext | None = None

    def __getattr__(self, name):
        return getattr(self.context, name)


def _run_forwarder(app: QApplication, service: dbus_service.DBusService) -> int:
    """--dbus-service bei bereits laufendem d6Explorer: Aufrufe nur weiterreichen."""
    service.export_file_manager(dbus_service.ForwardingHandler(), claim_name=True)
    app.setQuitOnLastWindowClosed(False)
    QTimer.singleShot(IDLE_QUIT_MS, app.quit)
    return app.exec()


def run_integration(remove: bool) -> int:
    """Startet install.sh bzw. uninstall.sh; Ausgabe auf der Konsole."""
    scripts = Path(__file__).resolve().parents[1] / "scripts"
    command = ["bash", str(scripts / ("uninstall.sh" if remove else "install.sh"))]
    if not remove and proc.in_appimage():
        command += ["--appimage", os.environ["APPIMAGE"]]
    return subprocess.call(command, env=proc.host_env())


def main(argv: list[str] | None = None) -> int:
    arguments = parse_arguments(sys.argv[1:] if argv is None else argv)
    if arguments.integrate or arguments.remove_integration:
        return run_integration(arguments.remove_integration)
    setup_logging()
    app = create_application([APP_ID])
    uris = argument_uris(arguments)

    handler = _Handler()
    service = None
    if dbus_service.available():
        service = dbus_service.DBusService()
        if not service.claim_instance(handler):
            if arguments.dbus_service:
                return _run_forwarder(app, service)
            if dbus_service.forward_open(uris, arguments.new_window or not uris):
                return 0
            log.warning("Laufende Instanz antwortet nicht, starte eigenes Fenster")

    context = AppContext(app)
    handler.context = context
    install_excepthooks(context)
    app.aboutToQuit.connect(context.shutdown)
    if service is not None:
        service.export_file_manager(handler, arguments.dbus_service or dbus_service.is_configured_default())

    if arguments.dbus_service:
        context.service_mode = True
        app.setQuitOnLastWindowClosed(False)
        context.idle_timer.start()
    elif uris:
        context.open_uris(uris, True)
    else:
        context.new_window(start_locations(context.settings))

    try:
        return app.exec()
    finally:
        context.shutdown()
        if service is not None:
            service.close()

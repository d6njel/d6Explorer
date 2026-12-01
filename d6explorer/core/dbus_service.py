"""org.freedesktop.FileManager1 und die Einzelinstanz org.d6.Explorer."""
from __future__ import annotations

import logging
import os

from PySide6.QtCore import ClassInfo, QObject, Slot
from PySide6.QtDBus import QDBus, QDBusConnection, QDBusMessage

from .. import paths

log = logging.getLogger(__name__)

APP_SERVICE = "org.d6.Explorer"
APP_PATH = "/org/d6/Explorer"
APP_INTERFACE = "org.d6.Explorer"
FM_SERVICE = "org.freedesktop.FileManager1"
FM_PATH = "/org/freedesktop/FileManager1"
FM_INTERFACE = "org.freedesktop.FileManager1"


@ClassInfo({"D-Bus Interface": FM_INTERFACE})
class FileManagerObject(QObject):
    """``handler`` braucht show_folders, show_items und show_properties."""

    def __init__(self, handler, parent: QObject | None = None):
        super().__init__(parent)
        self.handler = handler

    @Slot("QStringList", str)
    def ShowFolders(self, uris, startup_id):
        self.handler.show_folders(list(uris), startup_id)

    @Slot("QStringList", str)
    def ShowItems(self, uris, startup_id):
        self.handler.show_items(list(uris), startup_id)

    @Slot("QStringList", str)
    def ShowItemProperties(self, uris, startup_id):
        self.handler.show_properties(list(uris), startup_id)


@ClassInfo({"D-Bus Interface": APP_INTERFACE})
class ExplorerObject(QObject):
    """``handler`` braucht open_uris(uris, new_window)."""

    def __init__(self, handler, parent: QObject | None = None):
        super().__init__(parent)
        self.handler = handler

    @Slot("QStringList", bool)
    def Open(self, uris, new_window):
        self.handler.open_uris([u for u in uris if u], new_window)


def available() -> bool:
    return not os.environ.get("D6X_NO_DBUS") and QDBusConnection.sessionBus().isConnected()


def _call(interface: str, path: str, method: str, arguments: list) -> bool:
    message = QDBusMessage.createMethodCall(APP_SERVICE, path, interface, method)
    message.setArguments(arguments)
    reply = QDBusConnection.sessionBus().call(message, QDBus.CallMode.Block, 5000)
    if reply.type() == QDBusMessage.MessageType.ErrorMessage:
        log.warning("D-Bus-Aufruf %s fehlgeschlagen: %s", method, reply.errorMessage())
        return False
    return True


def forward_open(uris: list[str], new_window: bool) -> bool:
    """Bittet die laufende Instanz, die Orte zu öffnen."""
    # Eine leere Liste hätte den falschen D-Bus-Typ, daher mindestens ein leerer Eintrag.
    return _call(APP_INTERFACE, APP_PATH, "Open", [list(uris) or [""], bool(new_window)])


class ForwardingHandler:
    """Reicht FileManager1-Aufrufe an die bereits laufende Instanz weiter."""

    def _forward(self, method: str, uris: list[str], startup_id: str) -> None:
        _call(FM_INTERFACE, FM_PATH, method, [list(uris) or [""], startup_id])

    def show_folders(self, uris, startup_id):
        self._forward("ShowFolders", uris, startup_id)

    def show_items(self, uris, startup_id):
        self._forward("ShowItems", uris, startup_id)

    def show_properties(self, uris, startup_id):
        self._forward("ShowItemProperties", uris, startup_id)


class DBusService(QObject):
    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.bus = QDBusConnection.sessionBus()
        self._objects: list[QObject] = []
        self._services: list[str] = []

    def _register_object(self, path: str, obj: QObject) -> bool:
        self._objects.append(obj)
        return self.bus.registerObject(path, obj, QDBusConnection.RegisterOption.ExportAllSlots)

    def _register_service(self, name: str) -> bool:
        ok = self.bus.registerService(name)
        if ok:
            self._services.append(name)
        return ok

    def claim_instance(self, handler) -> bool:
        """True, wenn dies die erste Instanz ist."""
        self._register_object(APP_PATH, ExplorerObject(handler, self))
        return self._register_service(APP_SERVICE)

    def export_file_manager(self, handler, claim_name: bool) -> bool:
        self._register_object(FM_PATH, FileManagerObject(handler, self))
        if not claim_name:
            return False
        ok = self._register_service(FM_SERVICE)
        if not ok:
            log.info("%s ist bereits vergeben (läuft Dolphin als Dienst?)", FM_SERVICE)
        return ok

    def close(self) -> None:
        for name in self._services:
            self.bus.unregisterService(name)
        for path in (APP_PATH, FM_PATH):
            self.bus.unregisterObject(path)
        self._services.clear()


def default_service_file():
    return paths.xdg_data_home() / "dbus-1" / "services" / f"{FM_SERVICE}.service"


def is_configured_default() -> bool:
    """Wurde d6Explorer per set-default.sh für FileManager1 eingerichtet?"""
    try:
        return "d6explorer" in default_service_file().read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False

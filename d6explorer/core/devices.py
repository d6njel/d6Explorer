"""Laufwerke: Auflisten, Live-Erkennung, Einhängen und Auswerfen (ohne root)."""
from __future__ import annotations

import json
import logging
import os
import re
from collections import Counter
from dataclasses import dataclass, replace

from PySide6.QtCore import SLOT, QObject, QSocketNotifier, QTimer, Signal, Slot
from PySide6.QtDBus import QDBusConnection, QDBusMessage

from ..safety import test_root
from ..util import fsutil, helpers, proc
from ..util.format import format_size
from . import background

log = logging.getLogger(__name__)

LSBLK_COLUMNS = "NAME,PATH,PKNAME,TYPE,SIZE,FSTYPE,LABEL,PARTLABEL,UUID,MOUNTPOINTS,RM,HOTPLUG,TRAN,MODEL,RO,PARTTYPE"
HIDDEN_MOUNTS = {"/boot", "/boot/efi", "/efi"}
MIN_SIZE = 64 * 10**6
# Vom Partitionierprogramm vergebene Namen, die nichts über den Inhalt sagen.
GENERIC_NAMES = {"basic data partition", "microsoft basic data", "microsoft reserved partition",
                 "efi system partition", "linux filesystem", "linux", "primary", "data"}
# Dateisystem -> (ausführlich, kurz für die Seitenleiste)
FILESYSTEMS = {
    "ntfs": ("Windows/NTFS", "Windows"), "vfat": ("FAT32", "FAT32"), "exfat": ("exFAT", "exFAT"),
    "ext2": ("Linux/ext2", "Linux"), "ext3": ("Linux/ext3", "Linux"), "ext4": ("Linux/ext4", "Linux"),
    "btrfs": ("Linux/btrfs", "Linux"), "xfs": ("Linux/XFS", "Linux"), "hfsplus": ("macOS", "macOS"),
    "apfs": ("macOS", "macOS"), "iso9660": ("CD/DVD", "CD/DVD"), "udf": ("CD/DVD", "CD/DVD"),
}
# Partitionsarten (GPT-Kennung bzw. MBR-Typ), an denen man nichts ändern sollte.
EFI_TYPES = {"c12a7328-f81f-11d2-ba4b-00a0c93ec93b", "0xef"}
MS_RESERVED = "e3c9e316-0b5c-4db8-817d-f92df00215ae"
SYSTEM_TYPES = EFI_TYPES | {
    MS_RESERVED,
    "de94bba4-06d1-4d40-a16a-bfd50179d6ac", "0x27",  # Windows-Wiederherstellung
    "21686148-6449-6e6f-744e-656564454649",  # BIOS-Boot
    "bc13c2ff-59e6-4262-a352-b275fd6f7172",  # Linux /boot
}
BUSY_TEXT = "Gerät wird noch von einem Programm benutzt. Bitte Programme schließen und erneut versuchen."


class DeviceError(Exception):
    pass


@dataclass(frozen=True)
class Device:
    id: str
    dev_path: str
    label: str = ""
    partlabel: str = ""
    size: int = 0
    fstype: str = ""
    mountpoints: tuple = ()
    removable: bool = False
    hotplug: bool = False
    transport: str = ""
    drive_path: str = ""
    ro: bool = False
    kind: str = "part"
    number: int = 0  # unterscheidet sonst gleich benannte Laufwerke (0 = eindeutig)
    system_partition: bool = False  # Boot, Wiederherstellung, Windows: auf Wunsch ausblendbar

    @property
    def mountpoint(self) -> str:
        if "/" in self.mountpoints:
            return "/"
        return self.mountpoints[0] if self.mountpoints else ""

    @property
    def is_external(self) -> bool:
        return self.removable or self.hotplug or self.transport == "usb"

    @property
    def is_system(self) -> bool:
        return any(m in ("/", "/home") or m.startswith("/boot") for m in self.mountpoints)

    @property
    def given_name(self) -> str:
        """Vom Nutzer oder Hersteller vergebener, aussagekräftiger Name (sonst leer)."""
        if "/" in self.mountpoints:
            return "Interner Speicher" if "/home" in self.mountpoints else "Systemlaufwerk"
        for candidate in (self.label, self.partlabel):
            if candidate.strip() and candidate.strip().casefold() not in GENERIC_NAMES:
                return candidate.strip()
        return ""

    def _described(self, short: bool) -> str:
        text = self.given_name
        if not text:
            long_name, short_name = FILESYSTEMS.get(self.fstype, (self.fstype, self.fstype))
            size = format_size(self.size)
            text = f"{size} {short_name}" if short else f"{size} Datenträger ({long_name})"
        return f"{text} {self.number}" if self.number else text

    @property
    def name(self) -> str:
        return self._described(short=False)

    @property
    def short_name(self) -> str:
        """Passt in die schmale Seitenleiste."""
        return self._described(short=True)

    @property
    def icon(self) -> str:
        if self.kind == "rom" or self.fstype in ("iso9660", "udf"):
            return "media-optical"
        return "drive-removable-media-usb" if self.is_external else "drive-harddisk"


def _visible(device: Device) -> bool:
    if not device.fstype or device.fstype in ("swap", "crypto_LUKS", "LVM2_member", "linux_raid_member"):
        return False
    if any(m in HIDDEN_MOUNTS or m == "[SWAP]" for m in device.mountpoints):
        return False
    name = os.path.basename(device.dev_path)
    if name.startswith("zram"):
        return False
    if device.kind == "loop":
        return bool(device.mountpoints) and device.fstype in ("iso9660", "udf")
    return device.size >= MIN_SIZE


def parse_lsblk(text: str) -> list[Device]:
    result: list[Device] = []
    seen: set[str] = set()

    def walk(node: dict, parent: dict) -> None:
        # Auf einer Platte mit Windows-Installation (EFI + reservierter Bereich) gehört auch NTFS dazu.
        children = {(c.get("parttype") or "").lower() for c in node.get("children") or []}
        windows_disk = parent.get("windows", False) or (MS_RESERVED in children and bool(children & EFI_TYPES))
        inherited = {
            "tran": node.get("tran") or parent.get("tran") or "",
            "rm": bool(node.get("rm")) or parent.get("rm", False),
            "hotplug": bool(node.get("hotplug")) or parent.get("hotplug", False),
            "drive": parent.get("drive") or node.get("path", ""),
            "windows": windows_disk,
        }
        device = Device(
            id=node.get("uuid") or node.get("path", ""), dev_path=node.get("path", ""),
            label=node.get("label") or "", partlabel=node.get("partlabel") or "", size=int(node.get("size") or 0),
            fstype=node.get("fstype") or "", mountpoints=tuple(m for m in node.get("mountpoints") or [] if m),
            removable=inherited["rm"], hotplug=inherited["hotplug"], transport=inherited["tran"],
            drive_path=inherited["drive"], ro=bool(node.get("ro")), kind=node.get("type") or "")
        # Wechseldatenträger und das Laufwerk mit den eigenen Dateien bleiben immer sichtbar.
        protected = (node.get("parttype") or "").lower() in SYSTEM_TYPES \
            or (windows_disk and device.fstype == "ntfs") \
            or any(m.startswith("/boot") or m == "/efi" for m in device.mountpoints)
        if protected and not device.is_external and "/" not in device.mountpoints:
            device = replace(device, system_partition=True)
        if _visible(device) and device.dev_path not in seen:
            seen.add(device.dev_path)
            result.append(device)
        for child in node.get("children") or []:
            walk(child, inherited)

    for node in json.loads(text).get("blockdevices", []):
        walk(node, {})
    # System zuerst, dann intern, dann Wechseldatenträger.
    result.sort(key=lambda d: (not d.is_system, d.is_external, d.name.casefold(), d.dev_path))
    return _numbered(result)


def _numbered(devices: list[Device]) -> list[Device]:
    """Gibt gleich benannten Laufwerken eine laufende Nummer."""
    totals = Counter(d.short_name for d in devices)
    seen: Counter = Counter()
    result = []
    for device in devices:
        key = device.short_name
        if totals[key] > 1:
            seen[key] += 1
            device = replace(device, number=seen[key])
        result.append(device)
    return result


def list_devices() -> list[Device]:
    """Nur lesend; aus Hintergrund-Threads aufrufen."""
    tool = proc.which("lsblk")
    if not tool:
        log.warning(helpers.install_hint("lsblk"))
        return []
    try:
        output = proc.run([tool, "-J", "-b", "-o", LSBLK_COLUMNS], timeout=10).stdout
        return parse_lsblk(output)
    except (OSError, ValueError, proc.subprocess.TimeoutExpired):
        log.exception("Laufwerke konnten nicht gelesen werden")
        return []


def _default_runner(args: list[str]):
    if test_root() is not None:
        raise PermissionError("Testschutz: keine echten Geräteaktionen")
    return proc.run(args, timeout=120)


def _udisks(runner, *args: str):
    try:
        return runner([proc.which("udisksctl") or "udisksctl", *args])
    except proc.subprocess.TimeoutExpired:
        raise DeviceError("Das Gerät antwortet nicht (Zeitüberschreitung)") from None
    except FileNotFoundError:
        raise DeviceError(helpers.install_hint("udisksctl")) from None


def _reason(result) -> str:
    text = (result.stderr or result.stdout or "").strip()
    if "NotAuthorized" in text or "Not authorized" in text:
        return "Keine Berechtigung (Passwortabfrage abgebrochen?)"
    return text.splitlines()[-1] if text else f"Fehlercode {result.returncode}"


def mount(device: Device, runner=None) -> str:
    """Hängt ein und liefert den Mountpunkt."""
    runner = runner or _default_runner
    result = _udisks(runner, "mount", "-b", device.dev_path)
    if result.returncode != 0:
        raise DeviceError(f"„{device.name}“ konnte nicht eingehängt werden: {_reason(result)}")
    match = re.search(r" at (/.+?)\.?\s*$", result.stdout, re.MULTILINE)
    if match:
        return match.group(1)
    for current in list_devices():
        if current.dev_path == device.dev_path and current.mountpoint:
            return current.mountpoint
    raise DeviceError("Eingehängt, aber der Ordner wurde nicht gefunden")


def unmount(device: Device, runner=None) -> None:
    runner = runner or _default_runner
    if device.is_system:
        raise DeviceError("Systemlaufwerke können nicht ausgehängt werden")
    if not device.mountpoint:
        return
    try:
        runner([proc.which("sync") or "sync", "-f", device.mountpoint])
    except proc.subprocess.TimeoutExpired:
        raise DeviceError("Daten konnten nicht vollständig geschrieben werden (Zeitüberschreitung)") from None
    result = _udisks(runner, "unmount", "-b", device.dev_path)
    if result.returncode != 0:
        if "target is busy" in (result.stderr + result.stdout).lower():
            raise DeviceError(BUSY_TEXT)
        raise DeviceError(f"„{device.name}“ konnte nicht ausgehängt werden: {_reason(result)}")


def eject(device: Device, runner=None) -> str:
    """Aushängen und bei Wechseldatenträgern abschalten; liefert die Erfolgsmeldung."""
    runner = runner or _default_runner
    unmount(device, runner)
    if not device.is_external:
        return f"„{device.name}“ wurde ausgehängt."
    result = _udisks(runner, "power-off", "-b", device.drive_path)
    if result.returncode != 0:
        return (f"„{device.name}“ wurde ausgehängt, das Laufwerk ließ sich aber nicht abschalten: "
                f"{_reason(result)}")
    return f"„{device.name}“ kann jetzt sicher entfernt werden."


def _read_devices() -> list[Device]:
    """Läuft im Thread; frischt auch die Kennungen für Tags auf, damit die Oberfläche nie wartet."""
    fsutil.refresh_uuid_map()
    return list_devices()


class DeviceMonitor(QObject):
    """Meldet die Laufwerksliste bei jeder Änderung."""

    devices_changed = Signal(object)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.devices: list[Device] = []
        self._loading = False
        self._again = False
        self._mountinfo = None
        self._notifier = None
        self._debounce = QTimer(self, singleShot=True, interval=500)
        self._debounce.timeout.connect(self.refresh)
        self._fallback = QTimer(self, interval=3000)
        self._fallback.timeout.connect(self.refresh)

    def start(self) -> None:
        if not os.environ.get("D6X_NO_DBUS") and not self._connect_udisks():
            self._fallback.start()
        try:
            self._mountinfo = open("/proc/self/mountinfo", "rb")
            self._notifier = QSocketNotifier(self._mountinfo.fileno(), QSocketNotifier.Type.Exception, self)
            self._notifier.activated.connect(self._mounts_changed)
        except OSError:
            self._fallback.start()
        self.refresh()

    def stop(self) -> None:
        self._debounce.stop()
        self._fallback.stop()
        if self._notifier is not None:
            self._notifier.setEnabled(False)
            self._notifier = None
        if self._mountinfo is not None:
            self._mountinfo.close()
            self._mountinfo = None

    def _connect_udisks(self) -> bool:
        bus = QDBusConnection.systemBus()
        if not bus.isConnected():
            return False
        ok = True
        for name in ("InterfacesAdded", "InterfacesRemoved"):
            ok = bus.connect("org.freedesktop.UDisks2", "/org/freedesktop/UDisks2",
                             "org.freedesktop.DBus.ObjectManager", name, self,
                             SLOT("_udisks_changed(QDBusMessage)")) and ok
        return ok

    @Slot(QDBusMessage)
    def _udisks_changed(self, _message) -> None:
        self._debounce.start()

    def _mounts_changed(self, *_args) -> None:
        if self._mountinfo is not None:
            self._mountinfo.seek(0)
            self._mountinfo.read()
        fsutil.invalidate_mount_cache()
        self._debounce.start()

    def refresh(self) -> None:
        if self._loading:
            self._again = True
            return
        self._loading = True
        # Der Thread kennt den Monitor (mit Timern und Notifier) nicht.
        background.run(_read_devices, lambda devices, _error: self._apply(devices or []))

    def _apply(self, devices) -> None:
        self._loading = False
        if devices != self.devices:
            self.devices = devices
            self.devices_changed.emit(devices)
        if self._again:
            self._again = False
            self.refresh()

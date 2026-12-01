"""Netzwerkorte: Entdeckung (Avahi, smbclient), gespeicherte Server und gvfs-Mounts."""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from .. import paths
from ..safety import test_root
from ..settings import read_json, write_json_atomic
from ..util import fsutil, helpers, proc
from .location import NETWORK_SCHEMES

log = logging.getLogger(__name__)

SERVICES = {"_smb._tcp": "smb", "_sftp-ssh._tcp": "sftp"}
GVFS_SMB_HINT = ("Für Windows-/Samba-Freigaben bitte einmalig installieren:\n"
                 + helpers.install_hint("gvfs-smb"))


def _unescape_avahi(text: str) -> str:
    """avahi-browse -p kodiert Sonderzeichen dezimal als \\DDD."""
    raw = re.sub(rb"\\(\d{3})", lambda m: bytes([int(m.group(1)) % 256]), text.encode("utf-8", "surrogateescape"))
    return raw.replace(b"\\\\", b"\\").replace(b"\\.", b".").decode("utf-8", "replace")


def parse_avahi(output: str) -> list[dict]:
    found: dict[tuple, dict] = {}
    for line in output.splitlines():
        fields = line.split(";")
        if len(fields) < 9 or fields[0] != "=":
            continue
        service = SERVICES.get(fields[4])
        if not service:
            continue
        host, address = fields[6], fields[7]
        try:
            port = int(fields[8])
        except ValueError:
            continue
        key = (service, host)
        # IPv4-Eintrag bevorzugen.
        if key not in found or fields[2] == "IPv4":
            found[key] = {"service": service, "name": _unescape_avahi(fields[3]), "host": host,
                          "address": address, "port": port}
    return sorted(found.values(), key=lambda s: (s["name"].casefold(), s["service"]))


def parse_smbclient(output: str) -> list[tuple[str, str]]:
    """[(Freigabe, Kommentar)] ohne versteckte $-Freigaben."""
    result = []
    for line in output.splitlines():
        fields = line.split("|")
        if len(fields) >= 2 and fields[0] == "Disk" and not fields[1].endswith("$"):
            result.append((fields[1], fields[2] if len(fields) > 2 else ""))
    return result


def discover(timeout: float = 4.0) -> list[dict]:
    tool = proc.which("avahi-browse")
    if not tool or test_root() is not None:  # Tests kommen ohne Netzwerk aus
        return []
    servers: list[dict] = []
    for service in SERVICES:
        try:
            servers += parse_avahi(proc.run([tool, "-rpt", service], timeout=timeout).stdout)
        except (OSError, proc.subprocess.TimeoutExpired):
            log.info("Netzwerksuche nach %s ohne Ergebnis", service)
    return servers


def list_shares(host: str, timeout: float = 8.0) -> list[tuple[str, str]]:
    tool = proc.which("smbclient")
    if not tool or test_root() is not None or not re.fullmatch(r"[\w.\-:]+", host) or host.startswith("-"):
        return []
    try:
        return parse_smbclient(proc.run([tool, "-L", f"//{host}", "-N", "-g"], timeout=timeout).stdout)
    except (OSError, proc.subprocess.TimeoutExpired):
        return []


# ---------------------------------------------------------------- Gespeicherte Orte

def _places_file() -> Path:
    return paths.config_dir() / "network.json"


def load_places() -> list[dict]:
    try:
        data = read_json(_places_file())
        return [{"name": str(p["name"]), "url": str(p["url"])} for p in data if valid_url(str(p["url"]))]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, KeyError, TypeError):
        log.warning("Gespeicherte Netzwerkorte unlesbar")
        return []


def save_place(name: str, url: str) -> None:
    places = [p for p in load_places() if p["url"] != url]
    places.append({"name": name or url, "url": url})
    write_json_atomic(_places_file(), places)


def remove_place(url: str) -> None:
    write_json_atomic(_places_file(), [p for p in load_places() if p["url"] != url])


# ---------------------------------------------------------------- Verbinden

def strip_password(url: str) -> str:
    """Passwörter in Adressen werden weder gespeichert noch angezeigt."""
    parts = urlsplit(url)
    if parts.password is None:
        return url
    user, _, host = parts.netloc.rpartition("@")
    return parts._replace(netloc=f"{user.split(':', 1)[0]}@{host}").geturl()


def valid_url(url: str) -> bool:
    parts = urlsplit(url.strip())
    return parts.scheme.lower() in NETWORK_SCHEMES and bool(parts.netloc) and "\n" not in url


def needs_smb_package(url: str) -> bool:
    return urlsplit(url).scheme.lower() == "smb" and not os.path.exists("/usr/share/gvfs/mounts/smb.mount")


def detect_prompt(text: str) -> str | None:
    """Welche Eingabe erwartet "gio mount" gerade? user | domain | password | choice."""
    tail = text.rstrip(" ").splitlines()[-1] if text.strip() else ""
    for pattern, kind in ((r"^User( \[.*\])?:$", "user"), (r"^Domain( \[.*\])?:$", "domain"),
                          (r"^Password:$", "password"), (r"^Choice( \[.*\])?:$", "choice")):
        if re.match(pattern, tail):
            return kind
    return None


def parse_local_path(output: str) -> str | None:
    match = re.search(r"^\s*local path: (.+)$", output, re.MULTILINE)
    return match.group(1) if match else None


def local_path_for(url: str) -> str | None:
    gio = proc.which("gio")
    if not gio:
        return None
    try:
        return parse_local_path(proc.run([gio, "info", url], timeout=10).stdout)
    except (OSError, proc.subprocess.TimeoutExpired):
        return None


# ---------------------------------------------------------------- Eingebundene Freigaben

def gvfs_directory() -> str:
    return f"/run/user/{os.getuid()}/gvfs"


def describe_gvfs(name: str) -> str:
    """"smb-share:server=nas,share=fotos" -> "fotos auf nas"."""
    kind, _, rest = name.partition(":")
    values = dict(item.split("=", 1) for item in rest.split(",") if "=" in item)
    host = values.get("server") or values.get("host") or ""
    if values.get("share"):
        return f"{values['share']} auf {host}"
    return f"{host} ({kind})" if host else name


def mounted_shares() -> list[dict]:
    """[{name, path, gvfs}] aus mountinfo und dem gvfs-Ordner."""
    result = []
    for info in fsutil.mounts():
        if info.fstype in fsutil.NETWORK_FSTYPES and info.fstype != "fuse.gvfsd-fuse" and info.fstype != "9p":
            result.append({"name": os.path.basename(info.mountpoint) or info.source, "path": info.mountpoint,
                           "gvfs": False})
    try:
        names = os.listdir(gvfs_directory())
    except OSError:
        names = []
    result += [{"name": describe_gvfs(n), "path": os.path.join(gvfs_directory(), n), "gvfs": True} for n in names]
    return result


def disconnect(share: dict) -> str | None:
    """Trennt eine gvfs-Freigabe; liefert einen Fehlertext oder None."""
    if not share.get("gvfs"):
        return "Diese Freigabe wurde vom System eingebunden und kann hier nicht getrennt werden."
    gio = proc.which("gio")
    if not gio:
        return helpers.install_hint("gio")
    if test_root() is not None:
        raise PermissionError("Testschutz: keine Netzwerkaktionen")
    try:
        result = proc.run([gio, "mount", "-u", share["path"]], timeout=30)
    except proc.subprocess.TimeoutExpired:
        return "Zeitüberschreitung beim Trennen"
    return None if result.returncode == 0 else (result.stderr.strip() or "Trennen fehlgeschlagen")

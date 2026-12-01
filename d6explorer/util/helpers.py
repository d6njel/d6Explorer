"""Externe Hilfsprogramme: Paketnamen je Distributionsfamilie und verständliche Hinweise."""
from __future__ import annotations

OS_RELEASE = "/etc/os-release"

FAMILY_IDS = {
    "debian": "debian", "ubuntu": "debian", "linuxmint": "debian", "mint": "debian", "pop": "debian",
    "fedora": "fedora", "nobara": "fedora", "rhel": "fedora", "centos": "fedora",
    "arch": "arch", "manjaro": "arch", "endeavouros": "arch",
    "suse": "suse", "sles": "suse",
}

INSTALL = {"debian": "sudo apt install", "fedora": "sudo dnf install", "arch": "sudo pacman -S",
           "suse": "sudo zypper install"}


def _packages(debian: str, fedora: str, arch: str, suse: str) -> dict[str, str]:
    return {"debian": debian, "fedora": fedora, "arch": arch, "suse": suse}


PACKAGES = {
    "7zip": _packages("7zip", "7zip", "7zip", "7zip"),
    "unar": _packages("unar", "unar", "unarchiver", "unar"),
    "udisksctl": _packages("udisks2", "udisks2", "udisks2", "udisks2"),
    "lsblk": _packages("util-linux", "util-linux", "util-linux", "util-linux"),
    "gio": _packages("libglib2.0-bin", "glib2", "glib2", "glib2-tools"),
    "xdg-utils": _packages("xdg-utils", "xdg-utils", "xdg-utils", "xdg-utils"),
    "ffmpeg": _packages("ffmpeg", "ffmpeg-free", "ffmpeg", "ffmpeg"),
    "smbclient": _packages("smbclient", "samba-client", "smbclient", "samba-client"),
    "avahi-browse": _packages("avahi-utils", "avahi-tools", "avahi", "avahi-utils"),
    "gvfs-smb": _packages("gvfs-backends", "gvfs-smb", "gvfs-smb", "gvfs-backend-samba"),
}

ALIASES = {"7z": "7zip", "7zz": "7zip", "7za": "7zip", "lsar": "unar", "xdg-mime": "xdg-utils",
           "xdg-open": "xdg-utils"}

NAMES = {"7zip": "7-Zip", "gvfs-smb": "Die Windows-Freigaben-Unterstützung (gvfs-smb)"}


def read_os_release(path: str | None = None) -> dict[str, str]:
    values = {}
    try:
        with open(path or OS_RELEASE, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                key, separator, value = line.strip().partition("=")
                if separator:
                    values[key] = value.strip("\"'")
    except OSError:
        pass
    return values


def family(os_release: str | None = None) -> str | None:
    """debian, fedora, arch, suse oder None (unbekannt)."""
    values = read_os_release(os_release)
    for identifier in [values.get("ID", ""), *values.get("ID_LIKE", "").split()]:
        if identifier.startswith("opensuse"):
            return "suse"
        if identifier in FAMILY_IDS:
            return FAMILY_IDS[identifier]
    return None


def package_for(program: str, os_release: str | None = None) -> str:
    key = ALIASES.get(program, program)
    found = family(os_release)
    if found is None or key not in PACKAGES:
        return PACKAGES.get(key, {}).get("fedora", key)
    if key == "7zip" and found == "debian":
        values = read_os_release(os_release)
        # Ubuntu 22.04 (und darauf aufbauende Systeme) kennt nur p7zip.
        if "jammy" in (values.get("UBUNTU_CODENAME"), values.get("VERSION_CODENAME")):
            return "p7zip-full"
    return PACKAGES[key][found]


def install_command(programs: list[str], os_release: str | None = None) -> str | None:
    found = family(os_release)
    if found is None:
        return None
    packages = list(dict.fromkeys(package_for(p, os_release) for p in programs))
    return f"{INSTALL[found]} {' '.join(packages)}"


def install_hint(program: str, os_release: str | None = None) -> str:
    key = ALIASES.get(program, program)
    name = NAMES.get(key, program)
    command = install_command([program], os_release)
    if command is None:
        return (f"{name} fehlt. Bitte das Paket „{package_for(program, os_release)}“ "
                "mit der Paketverwaltung installieren.")
    return f"{name} fehlt. Installieren mit: {command}"


def missing_message(program: str, action: str, os_release: str | None = None) -> str:
    return f"{action} nicht möglich. {install_hint(program, os_release)}"

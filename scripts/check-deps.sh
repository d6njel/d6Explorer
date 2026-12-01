#!/usr/bin/env bash
# Prüft, ob alle benötigten Programme vorhanden sind. Installiert nichts.
set -euo pipefail

appimage=0
for argument in "$@"; do
    case "$argument" in
        --appimage) appimage=1 ;;
        *) echo "Unbekannte Option: $argument (möglich: --appimage)" >&2; exit 2 ;;
    esac
done

# Distributionsfamilie wie in d6explorer/util/helpers.py (nur Shell-Bordmittel).
family=""
codename=""
os_release="${D6X_OS_RELEASE:-/etc/os-release}"
if [ -r "$os_release" ]; then
    id="" like=""
    while IFS='=' read -r key value || [ -n "$key" ]; do
        value="${value//\"/}"
        value="${value//\'/}"
        case "$key" in
            ID) id="$value" ;;
            ID_LIKE) like="$value" ;;
            UBUNTU_CODENAME) codename="$value" ;;
            VERSION_CODENAME) if [ -z "$codename" ]; then codename="$value"; fi ;;
        esac
    done < "$os_release"
    for entry in $id $like; do
        case "$entry" in
            debian | ubuntu | linuxmint | mint | pop) family=debian ;;
            fedora | nobara | rhel | centos) family=fedora ;;
            arch | manjaro | endeavouros) family=arch ;;
            suse | sles | opensuse*) family=suse ;;
            *) continue ;;
        esac
        break
    done
fi

# package <debian> <fedora> <arch> <suse>
package() {
    case "$family" in
        debian) echo "$1" ;;
        arch) echo "$3" ;;
        suse) echo "$4" ;;
        *) echo "$2" ;;
    esac
}

sevenzip="$(package 7zip 7zip 7zip 7zip)"
if [ "$family" = debian ] && [ "$codename" = jammy ]; then
    sevenzip="p7zip-full"
fi
unar="$(package unar unar unarchiver unar)"
gio="$(package libglib2.0-bin glib2 glib2 glib2-tools)"
smbfs="$(package gvfs-backends gvfs-smb gvfs-smb gvfs-backend-samba)"

missing_required=()
missing_optional=()

report() { printf '  %-6s %s\n' "$1" "$2"; }

need() {
    # need <required|optional> <Beschreibung> <Paketnamen> <Programm>...
    local kind="$1" text="$2" packages="$3"
    shift 3
    local program
    for program in "$@"; do
        if command -v "$program" >/dev/null 2>&1; then
            report "ok" "$text ($program)"
            return 0
        fi
    done
    report "FEHLT" "$text"
    if [ "$kind" = required ] && [ "$appimage" -eq 0 ]; then
        missing_required+=("$packages")
    else
        missing_optional+=("$packages")
    fi
}

echo "d6Explorer – Abhängigkeiten"
echo
if [ "$appimage" -eq 0 ]; then
    echo "Notwendig:"
    need required "Python 3" "$(package python3 python3 python python3)" python3
    if command -v python3 >/dev/null 2>&1 && python3 -c 'import sys, PySide6; v = tuple(int(x) for x in PySide6.__version__.split(".")[:2]); sys.exit(0 if v >= (6, 5) else 1)' 2>/dev/null; then
        report "ok" "PySide6 (Qt für Python, mindestens 6.5)"
    else
        report "FEHLT" "PySide6 (Qt für Python, mindestens 6.5)"
        missing_required+=("$(package "python3-pyside6.qtwidgets python3-pyside6.qtdbus python3-pyside6.qtsvg python3-pyside6.qtpdf" python3-pyside6 pyside6 python3-pyside6)")
    fi
else
    echo "Hilfsprogramme (die AppImage bringt Python und Qt selbst mit):"
fi
need required "7-Zip (Archive)" "$sevenzip" 7zz 7z 7za
need required "unar (RAR entpacken)" "$unar" unar
need required "lsar (RAR anzeigen)" "$unar" lsar
need required "udisksctl (Laufwerke einhängen)" "udisks2" udisksctl
need required "lsblk (Laufwerke auflisten)" "util-linux" lsblk
need required "gio (Netzwerk, Öffnen mit)" "$gio" gio

echo
echo "Optional:"
need optional "ffmpeg (Vorschaubilder für Videos)" "$(package ffmpeg ffmpeg-free ffmpeg ffmpeg)" ffmpeg
need optional "smbclient (Windows-Freigaben auflisten)" "$(package smbclient samba-client smbclient samba-client)" smbclient
need optional "avahi-browse (Server im Netz finden)" "$(package avahi-utils avahi-tools avahi avahi-utils)" avahi-browse
if [ -e /usr/share/gvfs/mounts/smb.mount ]; then
    report "ok" "gvfs-smb (Windows-Freigaben verbinden)"
else
    report "FEHLT" "gvfs-smb (Windows-Freigaben verbinden)"
    missing_optional+=("$smbfs")
fi

packages=()
for package_name in ${missing_required[@]+"${missing_required[@]}"} ${missing_optional[@]+"${missing_optional[@]}"}; do
    case " ${packages[*]-} " in
        *" $package_name "*) ;;
        *) packages+=("$package_name") ;;
    esac
done

echo
if [ "${#packages[@]}" -eq 0 ]; then
    echo "Alles vorhanden."
else
    echo "Zum Nachinstallieren diese Zeile kopieren und in der Konsole ausführen:"
    echo
    case "$family" in
        debian)
            echo "    sudo apt install ${packages[*]}"
            ;;
        fedora)
            echo "    sudo dnf install ${packages[*]}"
            ;;
        arch)
            echo "    sudo pacman -S ${packages[*]}"
            ;;
        suse)
            echo "    sudo zypper install ${packages[*]}"
            ;;
        *) echo "    (Pakete mit der Paketverwaltung installieren: ${packages[*]})" ;;
    esac
    echo
fi

if [ "${#missing_required[@]}" -gt 0 ]; then
    echo "Es fehlen notwendige Programme."
    exit 1
fi

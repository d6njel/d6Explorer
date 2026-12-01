#!/usr/bin/env bash
# Macht d6Explorer zum Standard-Dateimanager des angemeldeten Benutzers.
set -euo pipefail

HERE="$(dirname "$(readlink -f "$0")")"
ROOT="$(dirname "$HERE")"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}"
BACKUP="$DATA/d6explorer/backup"
LAUNCHER="$HOME/.local/bin/d6explorer"
SERVICES="$DATA/dbus-1/services"
SERVICE="$SERVICES/org.freedesktop.FileManager1.service"

if [ ! -f "$DATA/applications/d6explorer.desktop" ] || [ ! -x "$LAUNCHER" ]; then
    echo "d6Explorer ist noch nicht installiert. Bitte zuerst scripts/install.sh ausführen." >&2
    exit 1
fi
if ! command -v xdg-mime >/dev/null 2>&1; then
    echo "xdg-mime fehlt (Paket xdg-utils)." >&2
    exit 1
fi

mkdir -p "$BACKUP" "$SERVICES" "$CONFIG"

if [ -f "$CONFIG/mimeapps.list" ]; then
    saved="$BACKUP/mimeapps.list.$(date +%Y%m%d-%H%M%S)"
    cp "$CONFIG/mimeapps.list" "$saved"
    echo "Sicherung angelegt: $saved"
fi
previous="$(xdg-mime query default inode/directory 2>/dev/null || true)"
if [ -n "$previous" ] && [ "$previous" != "d6explorer.desktop" ]; then
    echo "$previous" > "$BACKUP/previous-default.txt"
fi

xdg-mime default d6explorer.desktop inode/directory

# Eine fremde Aktivierungsdatei nicht verlieren.
if [ -f "$SERVICE" ] && ! grep -q d6explorer "$SERVICE"; then
    cp "$SERVICE" "$BACKUP/FileManager1.service.vorher"
fi
exec_path="$LAUNCHER"
case "$exec_path" in
    *" "*) exec_path="\"$exec_path\"" ;;
esac
template="$(cat "$ROOT/data/org.freedesktop.FileManager1.service.in")"
printf '%s\n' "${template//@LAUNCHER@/$exec_path}" > "$SERVICE"

echo
echo "d6Explorer ist jetzt der Standard-Dateimanager."
echo "Bitte einmal ab- und wieder anmelden, damit auch Programme wie Firefox"
echo "(„Im Ordner anzeigen“) d6Explorer verwenden."
echo "Läuft Dolphin gerade schon als Dienst, bleibt er bis zum Neuanmelden zuständig."
echo "Dolphin bleibt installiert und kann jederzeit zurückgeholt werden:"
echo "    bash \"$HERE/unset-default.sh\""

#!/usr/bin/env bash
# Stellt den vorherigen Standard-Dateimanager wieder her.
set -euo pipefail

DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}"
BACKUP="$DATA/d6explorer/backup"
SERVICE="$DATA/dbus-1/services/org.freedesktop.FileManager1.service"

previous="org.kde.dolphin.desktop"
if [ -s "$BACKUP/previous-default.txt" ]; then
    previous="$(head -n 1 "$BACKUP/previous-default.txt")"
fi

# Prüft, ob eine .desktop-Datei auf diesem System existiert.
desktop_exists() {
    local dir
    [ -f "${XDG_DATA_HOME:-$HOME/.local/share}/applications/$1" ] && return 0
    local IFS=:
    for dir in ${XDG_DATA_DIRS:-/usr/local/share:/usr/share}; do
        [ -f "$dir/applications/$1" ] && return 0
    done
    return 1
}

current=""
if command -v xdg-mime >/dev/null 2>&1; then
    current="$(xdg-mime query default inode/directory 2>/dev/null || true)"
fi
if [ "$current" = "d6explorer.desktop" ]; then
    if desktop_exists "$previous"; then
        if xdg-mime default "$previous" inode/directory; then
            echo "Ordner werden wieder mit $previous geöffnet."
        else
            echo "Hinweis: $previous konnte nicht als Standard gesetzt werden."
        fi
    else
        # Nur unseren Eintrag entfernen, alles andere bleibt unangetastet.
        list="$CONFIG/mimeapps.list"
        if [ -f "$list" ]; then
            mkdir -p "$BACKUP"
            cp "$list" "$BACKUP/mimeapps.list.$(date +%Y%m%d-%H%M%S)"
            sed -i -e '/^inode\/directory=/ { s/d6explorer\.desktop;\?//g; /^inode\/directory=$/d }' "$list"
        fi
        echo "Kein vorheriger Dateimanager gefunden; Zuordnung entfernt, das System wählt selbst."
    fi
else
    echo "d6Explorer war nicht der Standard für Ordner; nichts umgestellt."
fi

if [ -f "$SERVICE" ] && grep -q d6explorer "$SERVICE"; then
    rm -f "$SERVICE"
    if [ -f "$BACKUP/FileManager1.service.vorher" ]; then
        cp "$BACKUP/FileManager1.service.vorher" "$SERVICE"
    fi
    echo "„Im Ordner anzeigen“ wird nach dem nächsten Anmelden wieder wie vorher geöffnet."
fi
echo "Die Sicherungen bleiben in $BACKUP erhalten."

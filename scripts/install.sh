#!/usr/bin/env bash
# Installiert d6Explorer für den angemeldeten Benutzer (ohne Administratorrechte).
set -euo pipefail

HERE="$(dirname "$(readlink -f "$0")")"
SOURCE="$(dirname "$HERE")"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
APP="$DATA/d6explorer"
BIN="$HOME/.local/bin"
LAUNCHER="$BIN/d6explorer"
APPLICATIONS="$DATA/applications"
ICONS="$DATA/icons/hicolor/scalable/apps"
# Nur diese Einträge gehören zum Programm. Im selben Ordner liegen auch Tags und
# Sicherungen; die dürfen niemals gelöscht werden.
PROGRAM_ITEMS=(d6explorer.py d6explorer DOKUMENTATION.md scripts data)

desktop_shortcut=0
appimage=""
while [ "$#" -gt 0 ]; do
    case "$1" in
        --schreibtisch) desktop_shortcut=1 ;;
        --appimage)
            if [ "$#" -lt 2 ] || [ ! -f "$2" ] || [ ! -x "$2" ]; then
                echo "--appimage braucht den Pfad einer ausführbaren AppImage-Datei." >&2
                exit 2
            fi
            appimage="$(readlink -f "$2")"
            shift
            ;;
        *) echo "Unbekannte Option: $1 (möglich: --schreibtisch, --appimage PFAD)" >&2; exit 2 ;;
    esac
    shift
done

if [ -z "$appimage" ] && [ "$(readlink -f "$SOURCE")" = "$(readlink -f "$APP" 2>/dev/null || echo "$APP")" ]; then
    echo "Bitte install.sh aus dem Projektordner starten, nicht aus der Installation." >&2
    exit 1
fi
if [ -n "$appimage" ]; then
    # Nur Starter, Menüeintrag und Icon; die AppImage bringt alles andere selbst mit.
    bash "$HERE/check-deps.sh" --appimage
    mkdir -p "$BIN" "$APPLICATIONS" "$ICONS"
    {
        echo '#!/bin/sh'
        printf '[ -x %q ] || { echo "AppImage nicht gefunden: "%q >&2; exit 1; }\n' "$appimage" "$appimage"
        printf 'exec %q "$@"\n' "$appimage"
    } > "$LAUNCHER"
    chmod 755 "$LAUNCHER"
else
    for item in "${PROGRAM_ITEMS[@]}"; do
        if [ ! -e "$SOURCE/$item" ]; then
            echo "Im Projektordner fehlt: $item" >&2
            exit 1
        fi
    done

    if ! bash "$HERE/check-deps.sh"; then
        echo "Installation abgebrochen: bitte zuerst die fehlenden Programme installieren." >&2
        exit 1
    fi

    echo
    echo "Installiere nach $APP …"
    mkdir -p "$APP" "$BIN" "$APPLICATIONS" "$ICONS"

    # Erst vollständig neben das Ziel kopieren, dann austauschen.
    NEW="$APP/.neu"
    OLD="$APP/.alt"
    rm -rf "$NEW" "$OLD"
    mkdir -p "$NEW" "$OLD"
    for item in "${PROGRAM_ITEMS[@]}"; do
        cp -r "$SOURCE/$item" "$NEW/$item"
    done
    find "$NEW" -name '__pycache__' -type d -prune -exec rm -rf {} +
    for item in "${PROGRAM_ITEMS[@]}"; do
        if [ -e "$APP/$item" ]; then
            mv "$APP/$item" "$OLD/$item"
        fi
        mv "$NEW/$item" "$APP/$item"
    done
    rm -rf "$NEW" "$OLD"

    {
        echo '#!/bin/sh'
        printf 'exec /usr/bin/python3 %q "$@"\n' "$APP/d6explorer.py"
    } > "$LAUNCHER"
    chmod 755 "$LAUNCHER"
fi

exec_path="$LAUNCHER"
case "$exec_path" in
    *" "*) exec_path="\"$exec_path\"" ;;
esac
template="$(cat "$SOURCE/data/d6explorer.desktop.in")"
printf '%s\n' "${template//@LAUNCHER@/$exec_path}" > "$APPLICATIONS/d6explorer.desktop"
cp "$SOURCE/d6explorer/resources/d6explorer.svg" "$ICONS/d6explorer.svg"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPLICATIONS" || true
fi
if command -v kbuildsycoca6 >/dev/null 2>&1; then
    timeout 60 kbuildsycoca6 --noincremental >/dev/null 2>&1 || true
fi

if [ "$desktop_shortcut" -eq 1 ]; then
    desktop=""
    if command -v xdg-user-dir >/dev/null 2>&1; then
        desktop="$(xdg-user-dir DESKTOP)"
    fi
    if [ -z "$desktop" ] || [ "$desktop" = "$HOME" ]; then
        desktop="$HOME/Desktop"
    fi
    mkdir -p "$desktop"
    cp "$APPLICATIONS/d6explorer.desktop" "$desktop/d6explorer.desktop"
    chmod +x "$desktop/d6explorer.desktop"
    if command -v gio >/dev/null 2>&1; then
        timeout 10 gio set "$desktop/d6explorer.desktop" metadata::trusted true >/dev/null 2>&1 || true
    fi
    echo "Verknüpfung auf dem Schreibtisch angelegt: $desktop/d6explorer.desktop"
fi

echo
echo "Fertig. d6Explorer steht jetzt im Startmenü."
echo "Starten in der Konsole mit: $LAUNCHER"
if [ -n "$appimage" ]; then
    echo "Die AppImage-Datei nicht verschieben (sonst erneut mit --integrate aufnehmen)."
    echo "Der Standard-Dateimanager wurde NICHT geändert (dafür: Einstellungen → Standard-Dateimanager)."
else
    echo "Der Standard-Dateimanager wurde NICHT geändert (dafür: bash \"$APP/scripts/set-default.sh\")."
fi

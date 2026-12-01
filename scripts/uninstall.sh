#!/usr/bin/env bash
# Entfernt d6Explorer. Mit --alles auch Einstellungen, Tags und Zwischenspeicher.
set -euo pipefail

main() {
    local here data config cache app launcher everything=0 assume_yes=0 argument
    here="$(dirname "$(readlink -f "$0")")"
    data="${XDG_DATA_HOME:-$HOME/.local/share}"
    config="${XDG_CONFIG_HOME:-$HOME/.config}"
    cache="${XDG_CACHE_HOME:-$HOME/.cache}"
    app="$data/d6explorer"
    launcher="$HOME/.local/bin/d6explorer"

    for argument in "$@"; do
        case "$argument" in
            --alles) everything=1 ;;
            --ja) assume_yes=1 ;;
            *) echo "Unbekannte Option: $argument (möglich: --alles, --ja)" >&2; exit 2 ;;
        esac
    done

    if [ "$everything" -eq 1 ] && [ "$assume_yes" -eq 0 ]; then
        local answer=""
        read -r -p "Wirklich auch Einstellungen, Favoriten und Tags löschen? [j/N] " answer || true
        case "$answer" in
            j | J | ja | Ja) ;;
            *) echo "Abgebrochen. Es wurde nichts gelöscht."; exit 1 ;;
        esac
    fi

    local service="$data/dbus-1/services/org.freedesktop.FileManager1.service" current=""
    if command -v xdg-mime >/dev/null 2>&1; then
        current="$(xdg-mime query default inode/directory 2>/dev/null || true)"
    fi
    if [ "$current" = "d6explorer.desktop" ] || { [ -f "$service" ] && grep -q d6explorer "$service"; }; then
        bash "$here/unset-default.sh"
    fi

    local desktop=""
    if command -v xdg-user-dir >/dev/null 2>&1; then
        desktop="$(xdg-user-dir DESKTOP)"
    fi
    if [ -z "$desktop" ] || [ "$desktop" = "$HOME" ]; then
        desktop="$HOME/Desktop"
    fi

    rm -f "$launcher" "$data/applications/d6explorer.desktop" "$desktop/d6explorer.desktop" \
        "$data/icons/hicolor/scalable/apps/d6explorer.svg"
    # Nur Programmdateien; Tags (tags.sqlite) und Sicherungen liegen im selben Ordner.
    rm -rf "$app/d6explorer.py" "$app/d6explorer" "$app/DOKUMENTATION.md" "$app/scripts" "$app/data" \
        "$app/.neu" "$app/.alt"

    if [ "$everything" -eq 1 ]; then
        rm -rf "$app" "$config/d6explorer" "$cache/d6explorer"
        echo "Programm, Einstellungen, Tags und Zwischenspeicher wurden entfernt."
    else
        rmdir "$app" 2>/dev/null || true
        echo "Programm entfernt. Einstellungen und Tags bleiben erhalten (alles löschen: --alles)."
    fi
    if command -v update-desktop-database >/dev/null 2>&1 && [ -d "$data/applications" ]; then
        update-desktop-database "$data/applications" || true
    fi
}

# Alles in einer Funktion: Das Skript darf sich selbst gefahrlos löschen.
main "$@"
exit 0

#!/usr/bin/env bash
# Prüft vor dem Veröffentlichen alle Dateien, die committet würden. Nur lokal ausführen.
# Gibt ausschließlich Art des Treffers und Dateinamen aus, nie die gesuchten Werte.
set -euo pipefail

ROOT="$(dirname "$(dirname "$(readlink -f "$0")")")"
cd "$ROOT"
mapfile -t all < <(git ls-files -co --exclude-standard)
files=()
for file in "${all[@]}"; do
    # Dieses Skript selbst nennt die Muster.
    [ "$file" = packaging/privacy-check.sh ] || files+=("$file")
done
status=0

# check <Bezeichnung> <grep-Optionen> <Muster>
check() {
    local hits
    hits="$(grep -I -l "$2" -e "$3" -- "${files[@]}" 2>/dev/null || true)"
    if [ -n "$hits" ]; then
        echo "TREFFER [$1]:"
        sed 's/^/    /' <<<"$hits"
        status=1
    fi
}

check "Heimverzeichnis" -F "$HOME"
check "Benutzername" -iF "$(id -un)"
email="$(git config --global user.email || true)"
if [ -n "$email" ]; then
    check "private E-Mail" -iF "$email"
    local_part="${email%%@*}"
    [ "${#local_part}" -lt 3 ] || check "Anfang der E-Mail" -iF "$local_part"
fi
host="$(hostname)"
case "$host" in
    "" | localhost*) ;;
    *) check "Rechnername" -iwF "$host" ;;
esac
while read -r label; do
    case "${label,,}" in
        root | boot | efi | zram* | home | data | swap | fedora | nobara | linux | system) continue ;;
    esac
    [ "${#label}" -lt 3 ] || check "Laufwerksname" -iwF "$label"
done < <(lsblk -no LABEL 2>/dev/null | sed '/^$/d' | sort -u)
# tests/test_network.py enthält erfundene Beispiel-IPs (192.168.1.5-7).
files_ip=(); for f in "${files[@]}"; do [ "$f" = tests/test_network.py ] || files_ip+=("$f"); done
hits="$(grep -I -l -E '192\.168\.[0-9]+\.[0-9]+' -- "${files_ip[@]}" 2>/dev/null || true)"
[ -z "$hits" ] || { echo "TREFFER [lokale IP-Adresse]:"; sed 's/^/    /' <<<"$hits"; status=1; }
check "Zugangstoken" -E '(ghp_|github_pat_)[A-Za-z0-9_]{10,}'

for file in "${all[@]}"; do
    case "$file" in
        PLAN*.md | */PLAN*.md | WEITER.md | tests/_artifacts/* | build/* | dist/* | *.AppImage | *__pycache__*)
            echo "TREFFER [Datei darf nicht ins Repo]: $file"
            status=1
            ;;
    esac
done
[ "$status" -ne 0 ] || echo "Datenschutzprüfung bestanden (${#all[@]} Dateien)."
exit "$status"

#!/usr/bin/env bash
# Führt alle Tests in einem Wegwerf-HOME mit privatem Session-Bus aus.
set -euo pipefail
HERE="$(dirname "$(readlink -f "$0")")"
ROOT="$(dirname "$HERE")"
T="$(mktemp -d -t d6x-test-XXXXXX)"
trap 'chmod -R u+rwx "$T" 2>/dev/null || true; rm -rf "$T"' EXIT

export HOME="$T/home"
export XDG_CONFIG_HOME="$HOME/.config"
export XDG_DATA_HOME="$HOME/.local/share"
export XDG_CACHE_HOME="$HOME/.cache"
export XDG_RUNTIME_DIR="$T/runtime"
export XDG_CONFIG_DIRS="/etc/xdg"
export XDG_DATA_DIRS="/usr/local/share:/usr/share"
export TMPDIR="$T/tmp"
export D6X_TEST_ROOT="$T"
export D6X_NO_DBUS=1
# Keine gvfs-Dienste oder FUSE-Einhängungen durch die Tests.
export GIO_USE_VFS=local
export GVFS_DISABLE_FUSE=1
export QT_QPA_PLATFORM=offscreen
if locale -a 2>/dev/null | grep -qiE '^de_DE\.utf-?8$'; then
    export LC_ALL=de_DE.UTF-8
else
    export LC_ALL=C.UTF-8
fi
export PYTHONDONTWRITEBYTECODE=1
# Abstürze zeigen den Python-Stapel, lösen aber keine Absturzmeldungen auf dem Desktop aus
# (siehe tests/support/sitecustomize.py). Der Lauf schlägt trotzdem fehl.
export PYTHONFAULTHANDLER=1
# Qt-Warnungen auf die Konsole statt ins Journal, damit sie geprüft werden können.
export QT_FORCE_STDERR_LOGGING=1
export PYTHONPATH="$HERE/support"
ulimit -c 0
unset WAYLAND_DISPLAY DISPLAY || true

mkdir -p "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_CACHE_HOME" "$XDG_RUNTIME_DIR" "$TMPDIR" "$HERE/_artifacts"
chmod 700 "$XDG_RUNTIME_DIR"
for name in Arbeitsfläche Dokumente Downloads Bilder Videos Musik Vorlagen Öffentlich; do
    mkdir -p "$HOME/$name"
done
cat > "$XDG_CONFIG_HOME/user-dirs.dirs" <<'DIRS'
XDG_DESKTOP_DIR="$HOME/Arbeitsfläche"
XDG_DOCUMENTS_DIR="$HOME/Dokumente"
XDG_DOWNLOAD_DIR="$HOME/Downloads"
XDG_PICTURES_DIR="$HOME/Bilder"
XDG_VIDEOS_DIR="$HOME/Videos"
XDG_MUSIC_DIR="$HOME/Musik"
XDG_TEMPLATES_DIR="$HOME/Vorlagen"
XDG_PUBLICSHARE_DIR="$HOME/Öffentlich"
DIRS

if ! command -v dbus-run-session >/dev/null 2>&1; then
    echo "dbus-run-session fehlt (Paket dbus bzw. dbus-daemon). Die Tests brauchen einen privaten Session-Bus." >&2
    exit 1
fi
PYTHON="${D6X_PYTHON:-python3}"

cd "$ROOT"
set +e
if [ "$#" -gt 0 ]; then
    dbus-run-session -- env D6X_PRIVATE_BUS=1 "$PYTHON" -m unittest -v "$@" 2>&1 | tee "$T/run.log"
else
    dbus-run-session -- env D6X_PRIVATE_BUS=1 "$PYTHON" -m unittest discover -s tests -t . -v 2>&1 | tee "$T/run.log"
fi
STATUS=${PIPESTATUS[0]}
set -e
# Solche Warnungen kündigen Abstürze an (Qt-Objekt im falschen Thread benutzt oder zerstört).
PATTERN='another thread|different thread|QSocketNotifier: Invalid socket'
if grep -qE "$PATTERN" "$T/run.log"; then
    echo "FEHLER: Qt meldet Zugriffe aus falschen Threads:"
    grep -E "$PATTERN" "$T/run.log" | sort | uniq -c | head -10
    STATUS=1
fi
if [ "$STATUS" -ne 0 ]; then
    echo "Testlauf fehlgeschlagen (Code $STATUS)."
fi
exit "$STATUS"

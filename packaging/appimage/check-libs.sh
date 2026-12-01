#!/usr/bin/env bash
# Listet fehlende Bibliotheken einer entpackten AppImage (Aufruf: check-libs.sh squashfs-root).
set -euo pipefail

root="$(readlink -f "${1:?Pfad zu squashfs-root fehlt}")"
pyside="$(echo "$root"/usr/python/lib/python3*/site-packages/PySide6)"
status=0
for file in "$pyside"/Qt/lib/*.so* "$pyside"/QtPdf*.so "$pyside"/Qt{Core,Gui,Widgets,DBus,Svg}.abi3.so \
        "$pyside"/Qt/plugins/platforms/libq{xcb,wayland*,offscreen}.so; do
    [ -e "$file" ] || continue
    missing="$(ldd "$file" | awk '/not found/ {print $1}' | sort -u | tr '\n' ' ')"
    if [ -n "$missing" ]; then
        echo "${file#"$pyside"/}: not found: $missing"
        status=1
    fi
done
[ "$status" -ne 0 ] || echo "Alle Bibliotheken gefunden."
exit "$status"

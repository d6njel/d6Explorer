#!/usr/bin/env bash
# Baut die AppImage in einem Container (braucht nur podman). Ergebnis: dist/
set -euo pipefail

HERE="$(dirname "$(readlink -f "$0")")"
ROOT="$(dirname "$HERE")"
. "$ROOT/packaging/appimage/versions.env"

rm -rf "${ROOT:?}/build/src" "${ROOT:?}/build/out"
mkdir -p "$ROOT/build/src/packaging" "$ROOT/build/out" "$ROOT/dist"
# Ausdrückliche Liste: nichts anderes gelangt in die AppImage.
for item in d6explorer.py d6explorer scripts data DOKUMENTATION.md LICENSE THIRD-PARTY-NOTICES.md README.md; do
    cp -r "$ROOT/$item" "$ROOT/build/src/$item"
done
cp -r "$ROOT/packaging/appimage" "$ROOT/build/src/packaging/appimage"
find "${ROOT:?}/build/src" -name '__pycache__' -type d -prune -exec rm -rf {} +

podman run --rm --security-opt label=disable -v "$ROOT/build/src:/src:ro" -v "$ROOT/build/out:/out" \
    "$BASE_IMAGE" bash /src/packaging/appimage/build-in-container.sh
cp "$ROOT"/build/out/*.AppImage "$ROOT/build/out/SHA256SUMS" "$ROOT/dist/"
ls -l "$ROOT/dist"

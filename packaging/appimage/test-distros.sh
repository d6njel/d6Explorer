#!/usr/bin/env bash
# Prüft die AppImage aus dist/ auf verschiedenen Distributionen (podman, offscreen, ohne FUSE).
# Aufruf: test-distros.sh [name ...]   Ergebnis: build/test-report.txt, Protokolle build/log-<name>.txt
set -euo pipefail

HERE="$(dirname "$(readlink -f "$0")")"
ROOT="$(dirname "$(dirname "$HERE")")"

declare -A IMAGES=(
    [ubuntu2204]=docker.io/library/ubuntu:22.04
    [ubuntu2404]=docker.io/library/ubuntu:24.04
    [debian12]=docker.io/library/debian:12
    [debian13]=docker.io/library/debian:13
    [fedora]=docker.io/library/fedora:latest
    [arch]=docker.io/library/archlinux:latest
    [tumbleweed]=docker.io/opensuse/tumbleweed
    [leap156]=registry.opensuse.org/opensuse/leap:15.6
)
names=("$@")
[ "${#names[@]}" -gt 0 ] || names=(ubuntu2204 ubuntu2404 debian12 debian13 fedora arch tumbleweed leap156)

rm -rf "${ROOT:?}/build/testsrc"
mkdir -p "$ROOT/build/testsrc" "$ROOT/build/results"
for item in d6explorer.py d6explorer scripts data tests packaging DOKUMENTATION.md; do
    cp -r "$ROOT/$item" "$ROOT/build/testsrc/$item"
done
rm -rf "${ROOT:?}/build/testsrc/tests/_artifacts"
find "${ROOT:?}/build/testsrc" -name '__pycache__' -type d -prune -exec rm -rf {} +

status=0
for name in "${names[@]}"; do
    log="$ROOT/build/log-$name.txt"
    if ! timeout 1500 podman run --rm --security-opt label=disable \
            -v "$ROOT/build/testsrc:/src:ro" -v "$ROOT/dist:/dist:ro" \
            "${IMAGES[$name]}" bash /src/packaging/appimage/test-in-container.sh >"$log" 2>&1; then
        status=1
    fi
    { printf '%-11s ' "$name"; grep '^RESULT ' "$log" | sed 's/^RESULT //' | tr '\n' ' ' || true; echo; } \
        | tee "$ROOT/build/results/$name"
done
{ echo "Distro      Ergebnis"; cat "$ROOT"/build/results/*; } > "$ROOT/build/test-report.txt"
exit "$status"

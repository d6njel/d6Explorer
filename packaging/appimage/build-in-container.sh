#!/usr/bin/env bash
# Läuft im Basis-Container: liest /src (nur lesend), schreibt nach /out.
set -euo pipefail

SRC=/src
OUT=/out
PACK="$SRC/packaging/appimage"
. "$PACK/versions.env"
export LC_ALL=C.UTF-8
VERSION="$(sed -n 's/^VERSION = "\(.*\)"/\1/p' "$SRC/d6explorer/__init__.py")"

dnf -y -q install epel-release
dnf -y -q install squashfs-tools file findutils binutils zstd xcb-util-cursor xcb-util-image xcb-util-keysyms \
    xcb-util-renderutil xcb-util-wm xcb-util libxkbcommon-x11 breeze-icon-theme patchelf libatomic \
    mesa-libEGL mesa-libGL libdrm libX11 libX11-xcb fontconfig freetype libwayland-client libwayland-cursor libwayland-egl

DL="$(mktemp -d)"
cd "$DL"
fetch() {
    local attempt
    for attempt in 1 2 3 4 5 6; do
        if curl -fsSL --connect-timeout 30 -o "$1" "$2"; then break; fi
        echo "Download fehlgeschlagen (Versuch $attempt): $1" >&2
        sleep 15
    done
    echo "$3  $1" | sha256sum -c -
}
PBS="https://github.com/astral-sh/python-build-standalone/releases/download/$PBS_RELEASE"
PY_NAME="cpython-$PYTHON_VERSION+$PBS_RELEASE-x86_64-unknown-linux-gnu"
fetch python.tar.gz "$PBS/$PY_NAME-install_only_stripped.tar.gz" "$PYTHON_SHA256"
fetch python-full.tar.zst "$PBS/$PY_NAME-pgo%2Blto-full.tar.zst" "$PYTHON_FULL_SHA256"
fetch appimagetool "https://github.com/AppImage/appimagetool/releases/download/$APPIMAGETOOL_VERSION/appimagetool-x86_64.AppImage" "$APPIMAGETOOL_SHA256"
fetch runtime "https://github.com/AppImage/type2-runtime/releases/download/$RUNTIME_VERSION/runtime-x86_64" "$RUNTIME_SHA256"
# Lizenztexte liegen im Quellbaum (www.gnu.org ist nicht immer erreichbar).
cp "$SRC/LICENSE" GPL-3.0.txt
cp "$PACK/LGPL-3.0.txt" LGPL-3.0.txt
echo "$GPL3_SHA256  GPL-3.0.txt" | sha256sum -c -
echo "$LGPL3_SHA256  LGPL-3.0.txt" | sha256sum -c -

APPDIR=/tmp/AppDir
mkdir -p "$APPDIR/usr/app" "$APPDIR/usr/share/icons" "$APPDIR/usr/share/licenses/python"
tar -xzf python.tar.gz -C "$APPDIR/usr"
tar -I zstd -xf python-full.tar.zst -C "$APPDIR/usr/share/licenses/python" --strip-components=2 python/licenses
PY="$APPDIR/usr/python/bin/python3"
PYLIB="$APPDIR/usr/python/lib/python3.13"
SITE="$PYLIB/site-packages"
pip_install() { "$PY" -m pip install -q --require-hashes --only-binary=:all: --no-deps --no-compile -r "$1"; }

# Erst Essentials und shiboken, dann Addons: So ist bekannt, welche Dateien aus Addons stammen.
grep -v '^PySide6-Addons' "$PACK/requirements.txt" > base.txt
grep '^PySide6-Addons' "$PACK/requirements.txt" > addons.txt
pip_install base.txt
(cd "$SITE" && find PySide6 ! -type d | sort) > before.txt
pip_install addons.txt
(cd "$SITE" && find PySide6 ! -type d | sort) > after.txt
comm -13 before.txt after.txt | grep -vE '^PySide6/(QtPdf\.|Qt/lib/libQt6Pdf\.so)' | (cd "${SITE:?}" && xargs -r -d '\n' rm -f --)

P="$SITE/PySide6"
rm -rf "${P:?}"/{designer,assistant,linguist,lupdate,lrelease,qmllint,qmlformat,qmlls,qmlcachegen,qmlimportscanner,qmltyperegistrar,balsam,balsamui,svgtoqml,rcc,uic}
rm -rf "${P:?}"/qml* "${P:?}"/{include,typesystems,glue,scripts} "${P:?}/Qt/libexec" "${P:?}"/QtDesigner* \
    "${P:?}"/QtUiTools* "${P:?}"/Qt/lib/libQt6Designer* "${P:?}"/Qt/plugins/{designer,qmltooling,qmllint}
# Wayland-Compositor-Teile werden nicht gebraucht (d6Explorer ist kein Compositor).
rm -rf "${P:?}"/Qt/lib/libQt6WaylandCompositor* "${P:?}"/Qt/lib/libQt6WaylandEglCompositorHwIntegration* \
    "${P:?}"/Qt/plugins/wayland-graphics-integration-server "${P:?}"/Qt/qml/QtWayland/Compositor
find "${P:?}/Qt/translations" -type f ! -name 'qtbase_de.qm' ! -name 'qtbase_en.qm' -delete
rm -rf "${SITE:?}"/pip "${SITE:?}"/pip-* "${PYLIB:?}"/{ensurepip,idlelib,tkinter,test,turtledemo} \
    "${PYLIB:?}"/lib-dynload/_tkinter* "${APPDIR:?}"/usr/python/lib/{libtcl*,libtk*,tcl*,tk*,itcl*,thread*} \
    "${APPDIR:?}"/usr/python/bin/{pip*,idle*}
find "${APPDIR:?}/usr/python" -xtype l -delete
find "${P:?}" -type d -empty -delete

# Nur diese Systembibliotheken werden mitgeliefert (Qt findet sie über $ORIGIN).
for name in libxcb-cursor.so.0 libxcb-image.so.0 libxcb-keysyms.so.1 libxcb-render-util.so.0 libxcb-icccm.so.4 \
        libxcb-util.so.1 libatomic.so.1; do
    cp -L "/usr/lib64/$name" "$P/Qt/lib/$name"
    # Ohne RUNPATH finden sich die Nachbarbibliotheken im selben Ordner nicht (ldd-Fehlalarm).
    patchelf --set-rpath '$ORIGIN' "$P/Qt/lib/$name"
done
readelf -d "$P/Qt/lib/libxcb-cursor.so.0" | grep RUNPATH
# libxkbcommon-x11 wird bewusst NICHT mitgeliefert: Es muss exakt zur System-libxkbcommon passen.
rpm -q libatomic
rpm -q --qf '%{SOURCERPM}\n' libatomic
for package in xcb-util-cursor xcb-util-image xcb-util-keysyms xcb-util-renderutil xcb-util-wm xcb-util \
        libatomic breeze-icon-theme; do
    mkdir -p "$APPDIR/usr/share/licenses/$package"
    rpm -qL "$package" | while read -r file; do cp -L "$file" "$APPDIR/usr/share/licenses/$package/"; done
done
cp GPL-3.0.txt LGPL-3.0.txt "$APPDIR/usr/share/licenses/"
cp -a /usr/share/icons/breeze /usr/share/icons/breeze-dark "$APPDIR/usr/share/icons/"

for item in d6explorer.py d6explorer scripts data DOKUMENTATION.md LICENSE THIRD-PARTY-NOTICES.md README.md; do
    cp -r "$SRC/$item" "$APPDIR/usr/app/$item"
done
find "${APPDIR:?}/usr/app" -name '__pycache__' -type d -prune -exec rm -rf {} +
"$PY" -m compileall -q "$APPDIR/usr/app" >/dev/null

install -m 755 "$PACK/AppRun" "$APPDIR/AppRun"
cp "$PACK/d6explorer.desktop" "$APPDIR/d6explorer.desktop"
cp "$SRC/d6explorer/resources/d6explorer.svg" "$APPDIR/d6explorer.svg"
ln -s d6explorer.svg "$APPDIR/.DirIcon"

# Selbstprüfung: fehlende Bibliotheken brechen den Bau ab.
bash "$PACK/check-libs.sh" "$APPDIR"

chmod +x appimagetool runtime
NAME="d6Explorer-$VERSION-x86_64.AppImage"
ARCH=x86_64 ./appimagetool --appimage-extract-and-run --no-appstream --runtime-file "$DL/runtime" "$APPDIR" "$OUT/$NAME"
(cd "$OUT" && sha256sum "$NAME" > SHA256SUMS)
du -sh "$APPDIR"
du -h --max-depth=1 "$P/Qt" "$APPDIR/usr/share/icons"
ls -l "$OUT"

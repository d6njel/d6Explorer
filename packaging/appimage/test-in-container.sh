#!/usr/bin/env bash
# Läuft als root im Distributions-Container; /src und /dist sind nur lesend eingehängt.
set -uo pipefail

. /etc/os-release
# Übliche Desktop-Bibliotheken, Hilfsprogramme und Xvfb. Fehlende Namen werden einzeln gemeldet.
case " $ID ${ID_LIKE:-} " in
    *debian*)
        export DEBIAN_FRONTEND=noninteractive
        apt-get update -qq
        glib=libglib2.0-0
        apt-cache show libglib2.0-0t64 >/dev/null 2>&1 && glib=libglib2.0-0t64
        sevenzip=7zip
        [ "${VERSION_CODENAME:-}" = jammy ] && sevenzip=p7zip-full
        install() { apt-get install -y -qq --no-install-recommends "$@" >/dev/null; }
        packages="libfontconfig1 libegl1 libgl1 libxkbcommon0 libdbus-1-3 $glib libglib2.0-bin dbus dbus-user-session
            xdg-utils util-linux libxkbcommon-x11-0 xz-utils fonts-dejavu-core libx11-6 libx11-xcb1 libxcb1 libxcb-shape0 libxcb-xkb1
            libxcb-randr0 libxcb-render0 libxcb-shm0 libxcb-sync1 libxcb-xfixes0 libxcb-glx0 libxcb-xinerama0
            libsm6 libice6 libwayland-client0 libwayland-cursor0 libwayland-egl1 $sevenzip unar udisks2 ffmpeg
            xvfb xauth" ;;
    *fedora*)
        install() { dnf install -y -q "$@" >/dev/null; }
        packages="fontconfig libglvnd-egl libglvnd-glx mesa-libEGL libxkbcommon dbus-libs dbus-daemon glib2 xdg-utils
            util-linux findutils tar gzip dejavu-sans-fonts libX11-xcb libxcb libSM libICE libwayland-client
            libwayland-cursor libwayland-egl 7zip unar udisks2 libxkbcommon-x11 xz ffmpeg-free xorg-x11-server-Xvfb xauth which" ;;
    *arch*)
        pacman -Syu --noconfirm >/dev/null
        install() { pacman -S --noconfirm --needed "$@" >/dev/null; }
        packages="fontconfig libglvnd libxkbcommon dbus glib2 xdg-utils util-linux ttf-dejavu libx11 libxcb libsm
            libice wayland 7zip unarchiver udisks2 libxkbcommon-x11 xz ffmpeg xorg-server-xvfb xorg-xauth which" ;;
    *suse*)
        zypper -n -q refresh >/dev/null
        install() { zypper -n -q install --no-recommends "$@" >/dev/null; }
        packages="fontconfig Mesa-libEGL1 Mesa-libGL1 libxkbcommon0 libxkbcommon-x11-0 xz libdbus-1-3 dbus-1 dbus-1-daemon libglib-2_0-0
            libgthread-2_0-0 glib2-tools xdg-utils util-linux findutils tar gzip which shadow dejavu-fonts
            libX11-xcb1 libxcb1 libxcb-shape0 libxcb-xkb1 libxcb-randr0 libxcb-render0 libxcb-shm0 libxcb-sync1
            libxcb-xfixes0 libxcb-glx0 libSM6 libICE6 libwayland-client0 libwayland-cursor0 libwayland-egl1
            7zip unar udisks2 ffmpeg xvfb-run xorg-x11-server-Xvfb xauth" ;;
esac
if ! install $packages; then
    for package in $packages; do
        install "$package" >/dev/null 2>&1 || echo "HINWEIS nicht installierbar: $package"
    done
fi

useradd -m tester
mkdir -p /tmp/work/home
cp /dist/d6Explorer-*.AppImage /tmp/work/app.AppImage
cp -r /src /tmp/work/src
chown -R tester /tmp/work
as_tester() { setpriv --reuid="$(id -u tester)" --regid="$(id -g tester)" --clear-groups env HOME=/tmp/work/home "$@"; }
cd /tmp/work || exit 1
as_tester ./app.AppImage --appimage-extract >/dev/null || { echo "RESULT entpacken=FEHLER"; exit 1; }
run="/tmp/work/squashfs-root/AppRun"
failed=0

if bash /tmp/work/src/packaging/appimage/check-libs.sh squashfs-root; then
    echo "RESULT libs=ok"
else
    echo "RESULT libs=FEHLER"; failed=1
fi

smoke() { as_tester env D6X_NO_DBUS=1 "$@"; }
version="$(smoke QT_QPA_PLATFORM=offscreen "$run" --version 2>&1)"
echo "$version"
smoke QT_QPA_PLATFORM=offscreen timeout 10 "$run" >start.log 2>&1
code=$?
if [ "$code" -eq 124 ] && [[ "$version" == "d6Explorer "* ]] \
        && ! grep -qE 'Traceback|Could not load the Qt platform plugin' start.log; then
    echo "RESULT start=ok"
else
    echo "RESULT start=FEHLER($code)"; failed=1
    tail -20 start.log
fi

if command -v xvfb-run >/dev/null 2>&1; then
    smoke QT_QPA_PLATFORM=xcb xvfb-run -a timeout 10 "$run" >xcb.log 2>&1
    code=$?
    if [ "$code" -eq 124 ] && ! grep -qE 'Traceback|Could not load the Qt platform plugin' xcb.log; then
        echo "RESULT xcb=ok"
    else
        echo "RESULT xcb=FEHLER($code)"; failed=1
        tail -20 xcb.log
        smoke QT_QPA_PLATFORM=xcb xvfb-run -a timeout 10 /tmp/work/squashfs-root/usr/python/bin/python3 -X faulthandler -E -s /tmp/work/squashfs-root/usr/app/d6explorer.py 2>&1 | tail -30
    fi
else
    echo "RESULT xcb=nicht-geprüft"
fi

cd src || exit 1
if as_tester env D6X_PYTHON=/tmp/work/squashfs-root/usr/python/bin/python3 APPDIR=/tmp/work/squashfs-root bash tests/run_tests.sh >../tests.log 2>&1; then
    result=ok
else
    result=FEHLER; failed=1
fi
cat ../tests.log
echo "RESULT tests=$result($(grep -E '^Ran ' ../tests.log | awk '{print $2}') $(grep -E '^(OK|FAILED)' ../tests.log | tr -d ' '))"
exit "$failed"

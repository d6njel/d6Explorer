# Fremdsoftware in der AppImage

d6Explorer selbst steht unter der GPL-3.0 (siehe `LICENSE`). Die AppImage enthält zusätzlich die folgenden
Bestandteile unter ihren eigenen Lizenzen. Die Lizenztexte liegen in der AppImage unter `usr/share/licenses/`.

| Bestandteil | Lizenz | Quelle |
|---|---|---|
| CPython 3.13 | PSF-2.0 | https://www.python.org |
| Von python-build-standalone mitgelieferte Bibliotheken (u. a. OpenSSL, SQLite, zlib, bzip2, xz, zstd, libffi, ncurses, libedit, expat, mpdecimal) | jeweils eigene Lizenz, Texte in `usr/share/licenses/python/` | https://github.com/astral-sh/python-build-standalone |
| PySide6, Shiboken6 und Qt 6.9.3 | LGPL-3.0 | https://download.qt.io/official_releases/QtForPython/ , https://code.qt.io |
| xcb-util (cursor, image, keysyms, renderutil, wm) | MIT/X11 | https://xcb.freedesktop.org (Pakete aus AlmaLinux 8 / EPEL) |
| libatomic (GCC-Laufzeit) | GPL-3.0 mit GCC Runtime Library Exception 3.1 | Paket aus AlmaLinux 8; Quellcode: gcc-SRPM der gleichen Version unter https://vault.almalinux.org/ (genaue Version: libatomic-8.5.0-31.el8_10.alma.1) |
| Breeze-Icons | LGPL-3.0 | https://invent.kde.org/frameworks/breeze-icons (Paket aus AlmaLinux 8 / EPEL) |

Die genauen Versionen und Prüfsummen stehen in `packaging/appimage/versions.env` und
`packaging/appimage/requirements.txt` im Quellcode.

## Hinweis zur LGPL

Qt, PySide6 und die Icons werden unverändert als getrennte Dateien mitgeliefert (nur nicht benötigte Teile
wurden weggelassen) und lassen sich austauschen: Mit `./d6Explorer-…AppImage --appimage-extract` entpacken,
die Bibliotheken unter `squashfs-root/usr/python/lib/python3.13/site-packages/PySide6/` ersetzen und
`squashfs-root/AppRun` starten. Die Texte der LGPL-3.0 und der GPL-3.0 liegen in `usr/share/licenses/`.

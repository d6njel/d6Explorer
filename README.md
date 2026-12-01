# d6Explorer

d6Explorer ist ein Dateimanager für Linux mit deutscher Oberfläche: Dateien und Ordner ansehen, suchen,
kopieren, verschieben, farbig markieren (Tags) und Archive packen oder entpacken. Dazu kommen Tabs,
geteilte Ansicht, Vorschaubilder (auch für Videos), Ordnergrößen, eine frei sortierbare Seitenleiste
und auf Wunsch ausgeblendete Systempartitionen. Er ist mit Python und Qt (PySide6) geschrieben.
Die ausführliche Anleitung steht in [DOKUMENTATION.md](DOKUMENTATION.md).

## Screenshots

![Symbolansicht (hell)](docs/screenshots/symbolansicht-hell.png)

![Detailansicht (dunkel)](docs/screenshots/details-dunkel.png)

![Suche mit Filtern](docs/screenshots/suche.png)

![Kontextmenü](docs/screenshots/kontextmenue.png)

## Herunterladen und starten

1. Auf der [Releases-Seite](https://github.com/d6njel/d6Explorer/releases/latest) die Datei
   `d6Explorer-…-x86_64.AppImage` laden. Bauen oder installieren muss man nichts; Python und Qt sind enthalten.
2. Ausführbar machen und starten (oder im Dateimanager unter „Eigenschaften“ als ausführbar markieren und
   doppelklicken):

   ```bash
   chmod +x d6Explorer-*-x86_64.AppImage
   ./d6Explorer-*-x86_64.AppImage
   ```

Meldet das System, dass FUSE fehlt:

```bash
./d6Explorer-*-x86_64.AppImage --appimage-extract-and-run
```

**Prüfsumme** (optional): `SHA256SUMS` mit herunterladen und im selben Ordner `sha256sum -c SHA256SUMS` ausführen.

## Ins Startmenü aufnehmen

Die AppImage zuerst an ihren endgültigen Platz legen (z. B. `~/Applications`), dann:

```bash
./d6Explorer-1.0.0-x86_64.AppImage --integrate            # aufnehmen
./d6Explorer-1.0.0-x86_64.AppImage --remove-integration   # wieder entfernen
```

Beides geht auch in der App: Menü → Einstellungen → Standard-Dateimanager. Dort lässt sich d6Explorer nach
dem Aufnehmen auch als **Standard-Dateimanager** festlegen und wieder zurücksetzen. Wird die Datei
verschoben oder ersetzt, einfach erneut aufnehmen.

## Voraussetzungen

- 64-Bit-PC (x86_64) und glibc 2.28 oder neuer
- die üblichen Desktop-Bibliotheken (OpenGL/EGL, fontconfig, X11 bzw. Wayland, D-Bus), auf normalen
  Desktop-Installationen vorhanden
- für X11/XWayland zusätzlich `libxkbcommon-x11` vom System (Debian/Ubuntu `libxkbcommon-x11-0`, Fedora
  `libxkbcommon-x11`, Arch `libxkbcommon-x11`, openSUSE `libxkbcommon-x11-0`); auf normalen Desktops schon vorhanden

### Hilfsprogramme

Ohne sie startet d6Explorer trotzdem; die jeweilige Funktion meldet dann, was fehlt. Gebraucht werden
7-Zip und unar (Archive), udisks (Laufwerke einhängen), gio (Netzwerk, „Öffnen mit“) sowie optional
ffmpeg (Vorschaubilder für Videos), smbclient, Avahi und gvfs-smb (Netzwerk).

| System | Befehl |
|---|---|
| Debian, Ubuntu, Mint, Pop!_OS | `sudo apt install 7zip unar udisks2 libglib2.0-bin xdg-utils ffmpeg smbclient avahi-utils gvfs-backends` |
| Fedora, Nobara | `sudo dnf install 7zip unar udisks2 glib2 xdg-utils ffmpeg-free samba-client avahi-tools gvfs-smb` |
| Arch, Manjaro, EndeavourOS | `sudo pacman -S 7zip unarchiver udisks2 glib2 xdg-utils ffmpeg smbclient avahi gvfs-smb` |
| openSUSE | `sudo zypper install 7zip unar udisks2 glib2-tools xdg-utils ffmpeg samba-client avahi-utils gvfs-backend-samba` |

Ubuntu 22.04: `p7zip-full` statt `7zip`. Dessen Version 16.02 kommt mit tar-Archiven
nicht richtig zurecht; d6Explorer entpackt tar-Archive dort deshalb automatisch mit dem System-`tar`.

## Grenzen

- Nur x86_64, keine Version für ARM (aarch64).
- Die AppImage wurde in Containern ohne echten Bildschirm geprüft, **nicht** in echten GNOME-, XFCE-,
  Cinnamon- oder Wayland-Sitzungen. Ebenfalls dort ungeprüft: Ziehen zwischen Programmen, Einhängen von
  Laufwerken, SMB-Freigaben, die Einrichtung als Standard-Dateimanager, der Start über FUSE und HiDPI.
- Die Oberfläche ist nur auf Deutsch.
- Rückmeldungen zu Problemen bitte als „Issue“ auf GitHub.

## Aus dem Quellcode

```bash
bash scripts/check-deps.sh     # prüft Python, PySide6 (ab 6.5) und Hilfsprogramme
bash scripts/install.sh        # installiert für den angemeldeten Benutzer
bash scripts/build-appimage.sh # baut die AppImage selbst (braucht podman), Ergebnis in dist/
bash tests/run_tests.sh        # automatische Tests
```

## Lizenz

GNU General Public License Version 3, siehe [LICENSE](LICENSE). Ohne jede Gewährleistung. Enthaltene
Fremdsoftware: [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

## English

d6Explorer is a file manager for Linux (Python, Qt/PySide6) with a German user interface. Download the
AppImage from the [releases page](https://github.com/d6njel/d6Explorer/releases/latest), `chmod +x` it and run
it (x86_64, glibc 2.28+). Without FUSE use `--appimage-extract-and-run`. `--integrate` adds a menu entry.
Only tested headless in containers, not in real desktop sessions. License: GPL-3.0.

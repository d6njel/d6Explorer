# d6Explorer – Anleitung

## 1. Was ist d6Explorer?

d6Explorer ist ein Dateimanager für Linux: ein Fenster, in dem du Dateien und Ordner
ansiehst, suchst, kopierst, verschiebst, markierst und entpackst. Das Aussehen ist an den ruhigen
Dateimanager aus dem Omarchy-Setup (GNOME „Dateien“) angelehnt. Dass Omarchy diesen Dateimanager
verwendet, ist eine Annahme; sie betrifft nur die Optik. Farben, Akzentfarbe und Symbole kommen vom
System (unter KDE aus den KDE-Einstellungen; fehlen passende Symbole, wird Breeze verwendet), die
normale Titelleiste bleibt.

## 2. Installation Schritt für Schritt

### Mit der AppImage (empfohlen)

Die fertige Datei `d6Explorer-…-x86_64.AppImage` von
<https://github.com/d6njel/d6Explorer/releases/latest> bringt Python und Qt mit.

```bash
chmod +x d6Explorer-*-x86_64.AppImage
./d6Explorer-*-x86_64.AppImage                  # starten
./d6Explorer-1.0.0-x86_64.AppImage --integrate  # ins Startmenü aufnehmen
```

Entfernen aus dem Startmenü: `--remove-integration` oder Einstellungen → Standard-Dateimanager. Die
AppImage-Datei selbst wird dabei nie gelöscht. Nach dem Aufnehmen nicht verschieben (sonst erneut aufnehmen).
Ohne FUSE: `--appimage-extract-and-run` anhängen. Hilfsprogramme prüft
`bash scripts/check-deps.sh --appimage` aus dem Quellcode; die Befehle stehen auch in der README.

### Aus dem Quellcode

Du brauchst keine Administratorrechte, außer ein Programm fehlt.

1. Konsole öffnen: Startmenü → „Konsole“ eintippen → Eingabetaste.
2. Prüfen, ob alles da ist (diese Zeile kopieren, in der Konsole mit Strg+Umschalt+V einfügen,
   Eingabetaste):

   ```bash
   bash ~/d6Explorer/scripts/check-deps.sh
   ```

3. Zeigt die Prüfung unten eine Zeile, die mit `sudo` beginnt, kopiere genau diese Zeile,
   füge sie ein und drücke die Eingabetaste. Dann fragt die Konsole nach deinem Passwort. Beim Tippen
   erscheint nichts auf dem Bildschirm, das ist normal. Fehlt nur Optionales (z. B. `gvfs-smb`),
   kannst du auch ohne weitermachen.
4. Installieren (mit Symbol auf dem Schreibtisch):

   ```bash
   bash ~/d6Explorer/scripts/install.sh --schreibtisch
   ```

   Ohne Schreibtisch-Symbol lässt du `--schreibtisch` weg.

Die Installation ändert **nicht**, welcher Dateimanager Standard ist.

Nach Änderungen am Projektordner einfach `install.sh` erneut ausführen. Tags und Einstellungen bleiben
dabei erhalten.

## 3. Starten

- Startmenü → „d6Explorer“
- das Symbol auf dem Schreibtisch
- oder in der Konsole:

  ```bash
  d6explorer
  d6explorer ~/Downloads
  d6explorer --new-window ~/Bilder
  d6explorer --select ~/Downloads/datei.pdf
  ```

Ein zweiter Start öffnet keine zweite Programmkopie, sondern meldet sich beim laufenden d6Explorer.

Ohne Installation lässt sich das Programm direkt aus dem Projektordner starten:
`python3 ~/d6Explorer/d6explorer.py`

## 4. Als Standard-Dateimanager einrichten

**Variante A (Konsole, empfohlen)** – nach der Installation:

```bash
bash ~/.local/share/d6explorer/scripts/set-default.sh
```

Danach einmal **ab- und wieder anmelden**.

**Variante B (in der App):** Menü (≡) → Einstellungen → „Standard-Dateimanager“ →
„Als Standard festlegen …“. Danach ab- und wieder anmelden.

**Variante C (KDE):** Systemeinstellungen → nach „Standard“ suchen → Standardanwendungen →
Dateiverwaltung → d6Explorer. Das betrifft nur das Öffnen von Ordnern, **nicht** „Im Ordner anzeigen“
aus Firefox und anderen Programmen. Dafür braucht es Variante A oder B.

Prüfen: `xdg-open ~/Downloads` sollte d6Explorer öffnen.

Was dabei passiert: Die bisherige Zuordnung wird nach `~/.local/share/d6explorer/backup/` gesichert,
Ordner werden d6Explorer zugeordnet, und eine kleine Datei in `~/.local/share/dbus-1/services/` sorgt
dafür, dass „Im Ordner anzeigen“ bei d6Explorer landet. Läuft Dolphin gerade schon im Hintergrund,
bleibt er bis zum Neuanmelden zuständig. Dolphin bleibt installiert.

## 5. Rückgängig machen und Deinstallieren

Wieder den vorherigen Dateimanager verwenden (danach neu anmelden):

```bash
bash ~/.local/share/d6explorer/scripts/unset-default.sh
```

Programm entfernen (Einstellungen und Tags bleiben):

```bash
bash ~/.local/share/d6explorer/scripts/uninstall.sh
```

Alles entfernen, auch Einstellungen, Favoriten und Tags (fragt vorher nach):

```bash
bash ~/.local/share/d6explorer/scripts/uninstall.sh --alles
```

## 6. Bedienung

### Fenster

- **Kopfleiste:** Zurück, Vorwärts, Pfad, Suche, Ansicht, laufende Vorgänge (nur wenn es welche gibt),
  Menü (≡). Langes Drücken oder Rechtsklick auf „Zurück“ zeigt den Verlauf.
- **Pfadleiste:** Klick auf einen Teil springt dorthin. Klick in den freien Bereich (oder Strg+L)
  erlaubt Tippen, mit Vorschlägen. Der Pfeil ▾ zeigt die Unterordner.
- **Statuszeile:** links Anzahl und Auswahl, rechts die Belegung des Laufwerks, zum Beispiel
  „214,5 GB von 512,0 GB belegt (41,9 %)“. Ab 85 % wird der Balken orange, ab 95 % rot.

### Seitenleiste

- **Orte:** Persönlicher Ordner, Arbeitsfläche, Dokumente, Downloads, Bilder, Videos, Musik, Zuletzt
  verwendet, Papierkorb.
- **Favoriten:** Ordner mit Strg+D, über das Kontextmenü oder durch Ziehen auf „Favoriten“ anheften.
  Rechtsklick: Umbenennen oder Entfernen. Reihenfolge durch Ziehen ändern. Fehlende Ordner sind blass.
- **Geräte:** USB-Sticks, Festplatten, Partitionen. Neue Geräte erscheinen von selbst. Hat ein
  Laufwerk keinen eigenen Namen, steht dort Größe und Art, z. B. „999,1 GB Windows“. Gleich
  benannte werden nummeriert. Zeigst du mit der Maus darauf, erscheint der Gerätepfad.
- **Netzwerk:** siehe unten.
- **Tags:** die sieben Farbkreise stehen fest am unteren Rand der Seitenleiste.

Klick auf eine Überschrift klappt den Abschnitt ein. Die Breite lässt sich ziehen. Abschnitte und
Einträge lassen sich mit der Maus in eine andere Reihenfolge ziehen. Rechtsklick auf die Seitenleiste:
„Systempartitionen ausblenden“ (Boot, Wiederherstellung, Windows) und „Reihenfolge zurücksetzen“.

### Tabs und geteilte Ansicht

Strg+T öffnet einen Tab, Strg+W schließt ihn. Mittelklick auf einen Ordner öffnet ihn in einem neuen
Tab. F3 teilt das Fenster in zwei Hälften; der farbige Strich oben zeigt, welche Hälfte aktiv ist.

### Ansichten, Sortieren, Filtern

- Strg+1 Symbole, Strg+2 Liste, Strg+3 Details. In „Details“: Klick auf eine Spalte sortiert,
  Rechtsklick auf die Kopfzeile blendet Spalten ein (auch Erstellt, Rechte, Besitzer).
- Suchergebnisse, Tag-Ansichten, „Zuletzt verwendet“ und der Papierkorb öffnen als „Details“, damit
  Ort bzw. Löschdatum sichtbar sind. Strg+1/2/3 schaltet dort trotzdem um.
- Größe der Symbole: Strg + Mausrad oder Strg++ / Strg+- / Strg+0.
- In „Details“ werden auch Ordnergrößen angezeigt (im Hintergrund berechnet). Einstellungen → Allgemein:
  „Größe auch in Symbol- und Listenansicht anzeigen“.
- Vorschaubilder gibt es für Bilder und, wenn `ffmpeg` installiert ist, auch für Videos.
- Strg+H zeigt versteckte Dateien. Strg+I öffnet den Schnellfilter für den aktuellen Ordner
  (Name und Typ).

### Kopieren, Verschieben, Löschen

- Strg+C, Strg+X, Strg+V wie gewohnt. Die Zwischenablage nutzt dieselben Formate wie Dolphin und
  GNOME.
- **Ziehen mit der Maus:** auf demselben Laufwerk wird verschoben, auf ein anderes kopiert.
  Umschalt = verschieben, Strg = kopieren, Strg+Umschalt = verknüpfen. Ziehen mit der **rechten**
  Maustaste fragt nach. Ziele sind Ordner, leere Fläche, Tabs, Pfadleiste und Seitenleiste.
- **Gleicher Name am Ziel:** Es wird immer gefragt (Ersetzen, Zusammenführen, Überspringen,
  Beide behalten, Abbrechen). Nichts wird stillschweigend überschrieben.
- **Entf** legt in den Papierkorb, **Umschalt+Entf** löscht endgültig (mit Nachfrage).
- **Strg+Z** macht Umbenennen, Verschieben, Papierkorb, Neuanlegen, Kopieren und Tags rückgängig.
- Persönlicher Ordner, Standardordner (Dokumente usw.) und eingehängte Laufwerke werden nie gelöscht.

### Neu anlegen, Umbenennen, Eigenschaften

- Strg+Umschalt+N: neuer Ordner. Rechtsklick → „Neue Datei“ (auch Vorlagen aus deinem
  Vorlagen-Ordner).
- F2 benennt um. Sind mehrere Dateien markiert, öffnet sich das Fenster **Mehrere umbenennen**:
  Suchen und Ersetzen, Muster, Nummerierung, Groß/Klein, Präfix/Suffix, mit Vorschau.
  Platzhalter: `{name}` (ohne Endung), `{ext}`, `{n}` oder `{n:03}` (Nummer, dreistellig),
  `{datum}` oder `{datum:%d.%m.%Y}` (Änderungsdatum), `{ordner}`.
- Alt+Eingabe zeigt Eigenschaften (Größe, Daten, Rechte, Tags, Standardprogramm).

### Schnellansicht

Leertaste zeigt Bilder, Texte und Programmcode, die erste Seite von PDFs, sonst die wichtigsten
Angaben. Pfeiltasten blättern, Leertaste oder Esc schließt.

### Suche

Strg+F oder einfach in der Dateiansicht lostippen. Bereich wählen (aktueller Ordner mit
Unterordnern, persönlicher Ordner, alle indexierten Orte). Die Knöpfe „Typ“, „Datum“, „Größe“, „Tag“
filtern ohne Tippen. Esc beendet die Suche.

Groß/Klein und Akzente sind egal. Mehrere Wörter müssen alle vorkommen.

| Eingabe | Bedeutung |
|---|---|
| `foto` | Name enthält „foto“ |
| `urlaub 2026` | beide Wörter kommen vor |
| `"mein foto"` | genau diese Wortfolge |
| `foto -alt` | enthält „foto“, aber nicht „alt“ |
| `bild?.*` | `*` = beliebig viel, `?` = ein Zeichen |
| `*.pdf` oder `ext:pdf,docx` (auch `endung:`) | Dateiendung |
| `typ:bild` (auch `type:`) | bild, video, audio, musik, dokument, archiv, code, text, ordner, datei |
| `tag:rot` | markiert mit diesem Tag (auch eigener Tag-Name oder `red`) |
| `größe:>10MB` (auch `groesse:`, `size:`) | `>`, `<`, `>=`, `<=`, Bereich `10MB..1GB`; B, KB, MB, GB, TB |
| `datum:heute` (auch `date:`, `geändert:`) | heute, gestern, woche, monat, jahr |
| `datum:2024`, `datum:2024-03`, `datum:30.11.2026` | Jahr, Monat, Tag |
| `datum:>2024-01-01`, `datum:2024-01..2024-06` | danach, davor (`<`), Zeitraum |
| `in:~/Dokumente` | nur dort suchen |
| `pfad:urlaub` | „urlaub“ kommt irgendwo im Pfad vor |

Versteckte Dateien erscheinen nur, wenn sie eingeblendet sind oder dein Suchwort mit `.` beginnt.
Höchstens 10.000 Treffer werden angezeigt.

### Tags (Farbmarkierungen)

Sieben Farben: Rot, Orange, Gelb, Grün, Blau, Lila, Grau.

- Rechtsklick auf Dateien → auf einen Farbkreis klicken (Haken = gesetzt).
- Tastatur: Strg+Alt+1 (Rot) bis Strg+Alt+7 (Grau), Strg+Alt+0 entfernt alle.
- Dateien auf einen Farbkreis ziehen setzt den Tag.
- Klick auf einen Farbkreis unten in der Seitenleiste zeigt alle so markierten Dateien; zeigst du
  mit der Maus darauf, erscheint sein Name.
- Hat ein Eintrag mehr als drei Tags, stehen drei Punkte und „+1“, „+2“ … da.
- Rechtsklick auf einen Tag: umbenennen, ausblenden, von allen Elementen entfernen. Ausgeblendete
  Tags holst du über Rechtsklick auf die Überschrift „Tags“ zurück.

### Archive

- Rechtsklick auf ein Archiv: **Hier entpacken**, **In eigenen Ordner entpacken**, **Entpacken nach …**
- **Komprimieren …** erstellt `.zip`, `.7z`, `.tar.gz` oder `.tar.xz` (Passwort bei zip und 7z).
- RAR wird mit `unar` entpackt, alles andere mit 7-Zip.
- Bei Passwort-Archiven wird gefragt (drei Versuche).
- Archive mit gefährlichen Pfaden werden abgelehnt; gefährliche Verknüpfungen darin werden entfernt
  und gemeldet.

### Geräte auswerfen

Auf das Auswurf-Symbol neben dem Gerät klicken und auf die Meldung „… kann jetzt sicher entfernt
werden“ warten. Meldet d6Explorer, dass das Gerät noch benutzt wird, schließe die Programme, die
darauf zugreifen. Ein nicht eingehängtes Laufwerk wird per Klick eingehängt.

### Netzwerk

- „Netzwerk durchsuchen“ zeigt gefundene Server und gespeicherte Orte.
- „Mit Server verbinden …“: Adressen wie `smb://server/freigabe`, `sftp://nutzer@server`, `ftp://…`,
  `dav://…`. Passwörter werden nicht gespeichert.
- Für Windows-/Samba-Freigaben einmalig die gvfs-SMB-Unterstützung installieren:

  ```bash
  sudo apt install gvfs-backends         # Debian, Ubuntu
  sudo dnf install gvfs-smb              # Fedora, Nobara
  sudo pacman -S gvfs-smb                # Arch
  sudo zypper install gvfs-backend-samba # openSUSE
  ```

### Papierkorb

Zeigt ursprünglichen Ort und Löschzeitpunkt. „Wiederherstellen“ oder „Papierkorb leeren“ oben.

### Aussehen

Menü (≡) → Theme: System (folgt KDE, auch beim Umschalten), Hell, Dunkel. Eigene Akzentfarbe unter
Einstellungen → Darstellung.

### Tastenkürzel

Dieselbe Liste erscheint in der App mit Strg+F1.

| Taste | Aktion |
|---|---|
| Strg+C / Strg+X / Strg+V | Kopieren / Ausschneiden / Einfügen |
| Strg+Umschalt+V | Als Verknüpfung einfügen |
| Strg+Z | Rückgängig |
| F2 | Umbenennen |
| Entf | In den Papierkorb |
| Umschalt+Entf | Endgültig löschen |
| Strg+Umschalt+N | Neuer Ordner |
| Strg+A | Alles auswählen |
| Strg+F | Suchen |
| Strg+I | Schnellfilter |
| Strg+L | Pfad eingeben |
| F5 | Neu laden |
| Strg+H | Versteckte Dateien |
| Strg+1 / 2 / 3 | Symbole / Liste / Details |
| Strg++ / Strg+- / Strg+0 | Vergrößern / Verkleinern / Normalgröße |
| Leertaste | Schnellansicht |
| Alt+Eingabe | Eigenschaften |
| Strg+D | Zu Favoriten |
| Eingabe | Öffnen |
| Strg+Eingabe | In neuem Tab öffnen |
| Alt+Links / Alt+Rechts / Alt+Hoch | Zurück / Vor / Übergeordneter Ordner |
| Rückschritt | Zurück |
| Strg+T / Strg+W | Neuer Tab / Tab schließen |
| Strg+Tab / Strg+Umschalt+Tab | Tab wechseln |
| Strg+N | Neues Fenster |
| F4 | Terminal hier öffnen |
| F3 | Geteilte Ansicht |
| Strg+Alt+1 bis 7 | Tag Rot, Orange, Gelb, Grün, Blau, Lila, Grau setzen oder entfernen |
| Strg+Alt+0 | Alle Tags entfernen |
| Strg+, | Einstellungen |
| Strg+F1 | Diese Übersicht |
| Strg+Q | Beenden |
| Esc | Suche, Filter oder Auswahl beenden |

Die Maustasten „Zurück“ und „Vor“ funktionieren ebenfalls.

## 7. Wo liegen meine Einstellungen und Tags?

| Was | Datei |
|---|---|
| Einstellungen | `~/.config/d6explorer/settings.json` |
| Favoriten | `~/.config/d6explorer/bookmarks.json` |
| Gespeicherte Server | `~/.config/d6explorer/network.json` |
| Tags | `~/.local/share/d6explorer/tags.sqlite` |
| Sicherungen (Standard-Dateimanager) | `~/.local/share/d6explorer/backup/` |
| Suchindex, Vorschaubilder, Protokoll | `~/.cache/d6explorer/` |

**Tags sichern:** d6Explorer beenden und `tags.sqlite` kopieren (liegt daneben eine Datei
`tags.sqlite-wal`, diese mitkopieren).

## 8. Grenzen

- Tags sieht nur d6Explorer. Die Dateien werden nicht verändert. Optional (Einstellungen → Tags) werden
  sie zusätzlich in der Datei vermerkt, damit Dolphin sie zeigen kann; nicht jedes Laufwerk kann das.
- Benennt ein **anderes** Programm eine markierte Datei um, findet d6Explorer sie nur wieder, wenn sie
  auf demselben Laufwerk bleibt und im Suchindex liegt. Sonst wird der Tag ausgeblendet und nach
  30 Tagen entfernt.
- Der Suchindex wird alle 30 Minuten aktualisiert. Der aktuelle Ordner wird bei der Suche immer frisch
  durchsucht.
- Die Suche überschreitet keine Laufwerks- oder Btrfs-Teilvolume-Grenzen. USB-Sticks und andere
  Laufwerke werden nicht indexiert; dort „Aktueller Ordner“ verwenden.
- Die Speicherbelegung bei Btrfs ist eine Näherung.
- Das Archiv-Passwort wird als Programmargument an 7-Zip bzw. unar übergeben. Andere Programme auf
  demselben Rechner könnten es während des Entpackens sehen; auf einem Einzelplatz-PC unkritisch.
- RAR-Entpacken wurde nicht mit einer echten RAR-Datei getestet.
- SMB braucht `gvfs-smb`. Das Verbinden mit Passwort ist „so gut wie möglich“ und wurde nicht gegen
  einen echten Server getestet.
- Ein hängendes Netzlaufwerk kann die Oberfläche kurz blockieren.
- Beim Verschieben auf ein anderes Laufwerk gehen Besitzer-Angaben nicht mit; feste Verknüpfungen
  (Hardlinks) werden zu getrennten Dateien.
- Nicht rückgängig zu machen: endgültiges Löschen, Ersetzen, Entpacken, Komprimieren und abgebrochene,
  nur teilweise ausgeführte Vorgänge. Hat sich eine Datei inzwischen geändert, verweigert Strg+Z.
- Dateinamen mit kaputten Umlauten werden mit „�“ angezeigt; Vorschau und „Öffnen mit“ können bei
  ihnen versagen.
- Keine Arbeit als Administrator (kein Root-Modus). Systemdateien lassen sich nicht ändern.
- Noch nicht in echter Umgebung ausprobiert (nur nachgestellt oder ohne Bildschirm getestet): das
  Aussehen mit KDE-Breeze und der Farbwechsel im laufenden Betrieb, Ziehen und Zwischenablage mit
  Dolphin und Browsern, Einhängen und Auswerfen echter Geräte, Ein- und Ausstecken von USB-Sticks,
  echte Netzwerkfreigaben und „Im Ordner anzeigen“ aus Firefox.

## 9. Fehlerbehebung

- **Protokoll ansehen:** `~/.cache/d6explorer/d6explorer.log`
- **Fenster startet nicht:** Konsole öffnen, `d6explorer` eingeben und die Ausgabe ansehen.
- **Suche findet Neues nicht:** Einstellungen → Suche → „Index neu aufbauen“.
- **Einstellungen kaputt:** d6Explorer ersetzt sie durch Standardwerte und behält die alte Datei als
  `settings.json.bad`.
- **Dolphin zurückholen:**

  ```bash
  bash ~/.local/share/d6explorer/scripts/unset-default.sh
  ```

  Falls d6Explorer schon gelöscht wurde:

  ```bash
  xdg-mime default org.kde.dolphin.desktop inode/directory
  rm ~/.local/share/dbus-1/services/org.freedesktop.FileManager1.service
  ```

  Danach neu anmelden.

## 10. Technik

Python 3 mit PySide6 (ab 6.5), ohne zusätzliche Bibliotheken, ohne Übersetzungsschritt. Die AppImage baut
`scripts/build-appimage.sh` (podman); sie enthält eigenes Python und PySide6.

| Ordner | Inhalt |
|---|---|
| `d6explorer/core/` | Logik ohne Fenster: Dateioperationen, Papierkorb, Tags, Suche, Archive, Geräte, Netzwerk, D-Bus |
| `d6explorer/ui/` | Fenster, Ansichten, Seitenleiste, Dialoge, Farbschema |
| `d6explorer/util/` | Kleine Helfer: Formatierung, Dateisystem, externe Programme |
| `scripts/` | Installieren, Entfernen, Standard setzen, Abhängigkeiten prüfen |
| `packaging/` | AppImage-Bau, Distributionstests, Datenschutzprüfung |
| `tests/` | Automatische Tests |

Wichtig für Änderungen: Die Speicherbereinigung von Python läuft absichtlich nur im Oberflächen-Thread
(`GuiGarbageCollector` in `app.py`), und Arbeits-Threads dürfen keine Fenster-Objekte festhalten
(Rückmeldungen über `core/background.py`). Sonst stürzt das Programm ab.

**Tests ausführen** (arbeiten ausschließlich in einem Wegwerf-Ordner, auf eigenem D-Bus, ohne
Geräteaktionen und ohne Netzwerk):

```bash
bash ~/d6Explorer/tests/run_tests.sh
```

Die dabei erzeugten Bildschirmfotos liegen in `~/d6Explorer/tests/_artifacts/`. Stürzt ein Test ab,
erscheint keine KDE-Absturzmeldung; der Lauf schlägt fehl und zeigt den Python-Stapel. Wer für die
Fehlersuche einen Core-Dump braucht, setzt `D6X_KEEP_COREDUMPS=1` und entfernt `ulimit -c 0` aus
`run_tests.sh`.

import os
import tempfile
import unittest

from d6explorer.core import mime


class LauncherIconTest(unittest.TestCase):
    def _write(self, folder, name, text):
        path = os.path.join(folder, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def test_icon_from_desktop_file(self):
        with tempfile.TemporaryDirectory() as folder:
            image = self._write(folder, "bild.svg", "<svg/>")
            cases = {
                "theme.desktop": ("Icon=firefox", "firefox"),
                "endung.desktop": ("Icon=programm.png", "programm"),
                "reverse.desktop": ("Icon=org.kde.dolphin", "org.kde.dolphin"),
                "pfad.desktop": (f"Icon={image}", image),
                "fehlt.desktop": ("Icon=/gibt/es/nicht.png", ""),
                "ohne.desktop": ("Name=x", ""),
            }
            for name, (line, expected) in cases.items():
                path = self._write(folder, name, f"[Desktop Entry]\nType=Application\n{line}\n")
                self.assertEqual(mime.launcher_icon(path), expected, name)
            broken = self._write(folder, "kaputt.desktop", "kein Abschnitt")
            self.assertEqual(mime.launcher_icon(broken), "")
            self.assertEqual(mime.launcher_icon(os.path.join(folder, "weg.desktop")), "")

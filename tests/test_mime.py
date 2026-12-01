import os
import unittest

from tests.base import SafeTestCase

from d6explorer import paths
from d6explorer.core import mime
from d6explorer.core.fileentry import FileEntry


def desktop(name, extra=""):
    return (f"[Desktop Entry]\nType=Application\nName={name}\nName[de]={name} DE\nExec={name.lower()} --x %F\n"
            f"Icon=i\n{extra}")


class MimeTest(SafeTestCase):
    def setUp(self):
        super().setUp()
        self.apps = paths.xdg_data_home() / "applications"
        self.apps.mkdir(parents=True, exist_ok=True)
        self.config = paths.xdg_config_home() / "mimeapps.list"
        for name, text in (("d6x-eins.desktop", desktop("Eins")), ("d6x-zwei.desktop", desktop("Zwei")),
                           ("d6x-weg.desktop", desktop("Weg", "Hidden=true\n"))):
            (self.apps / name).write_text(text)
        (self.apps / "mimeinfo.cache").write_text(
            "[MIME Cache]\napplication/x-d6xtest=d6x-eins.desktop;d6x-weg.desktop;d6x-zwei.desktop;\n")
        self.config.write_text("[Default Applications]\napplication/x-d6xtest=d6x-zwei.desktop\n")
        self.addCleanup(self.config.unlink)
        self.addCleanup(lambda: [p.unlink() for p in self.apps.glob("*")])

    def test_defaults_and_list(self):
        found = mime.apps_for("application/x-d6xtest")
        self.assertEqual([a.id for a in found], ["d6x-zwei.desktop", "d6x-eins.desktop"])
        self.assertEqual(found[0].name, "Zwei DE")
        self.assertEqual(mime.default_app("application/x-d6xtest").id, "d6x-zwei.desktop")
        self.config.write_text("[Removed Associations]\napplication/x-d6xtest=d6x-eins.desktop;\n")
        self.assertEqual(mime.default_app("application/x-d6xtest").id, "d6x-zwei.desktop")
        self.assertIn("d6x-eins.desktop", [a.id for a in mime.all_apps()])

    def test_command(self):
        app = mime.load_app("d6x-eins.desktop")
        self.assertEqual(mime.command_for(app, ["/a b", "/c"]), ["eins", "--x", "/a b", "/c"])
        single = mime.DesktopApp("x", "x", "", "", "prog %i %c --url=%% %u")
        self.assertEqual(mime.command_for(single, ["/ä"]), ["prog", "--url=%", "file:///%C3%A4"])

    def test_types_and_icons(self):
        self.assertEqual(mime.mime_for("/x/a.PNG", False), "image/png")
        self.assertEqual(mime.mime_for(str(self.tmp)), "inode/directory")
        for name, category in (("a.png", "image"), ("a.mp4", "video"), ("a.flac", "audio"), ("a.zip", "archive"),
                               ("a.py", "code"), ("a.odt", "document"), ("a.txt", "text"), ("a.qqq", "other")):
            self.assertEqual(mime.category(mime.mime_for(name, False)), category, name)
        downloads = FileEntry.from_path(os.path.join(os.environ["HOME"], "Downloads"))
        self.assertEqual(mime.icon_name(downloads), "folder-download")
        self.assertEqual(mime.icon_name(FileEntry.from_path(self.tmp)), "folder")

    def test_user_dirs(self):
        dirs = paths.user_dirs()
        self.assertEqual(dirs["desktop"].name, "Arbeitsfläche")
        self.assertEqual(dirs["pictures"].name, "Bilder")


if __name__ == "__main__":
    unittest.main()

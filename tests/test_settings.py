import unittest

from tests.base import SafeTestCase

from d6explorer.settings import DEFAULTS, Settings


class SettingsTest(SafeTestCase):
    def test_roundtrip_and_signal(self):
        settings = Settings(self.tmp / "settings.json")
        seen = []
        settings.changed.connect(seen.append)
        self.assertEqual(settings.get("view_mode"), "icons")
        settings.set("view_mode", "list")
        settings.set("view_mode", "list")
        self.assertEqual(seen, ["view_mode"])
        self.assertEqual(Settings(self.tmp / "settings.json").get("view_mode"), "list")
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["settings.json"])

    def test_defaults_are_copies(self):
        settings = Settings(self.tmp / "settings.json")
        settings.get("ignore_patterns").append("kaputt")
        self.assertNotIn("kaputt", DEFAULTS["ignore_patterns"])
        self.assertEqual(settings.get("tag_labels")["red"], "Rot")
        with self.assertRaises(KeyError):
            settings.set("gibtsnicht", 1)

    def test_broken_file(self):
        (self.tmp / "settings.json").write_text("{kaputt")
        settings = Settings(self.tmp / "settings.json")
        self.assertEqual(settings.get("icon_size"), 64)
        self.assertTrue((self.tmp / "settings.json.bad").exists())

    def test_wrong_types_ignored(self):
        (self.tmp / "settings.json").write_text('{"icon_size": "riesig", "show_hidden": true}')
        settings = Settings(self.tmp / "settings.json")
        self.assertEqual(settings.get("icon_size"), 64)
        self.assertTrue(settings.get("show_hidden"))


if __name__ == "__main__":
    unittest.main()

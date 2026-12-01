import os
import unittest

from tests.base import SafeTestCase

from d6explorer.safety import assert_writable


class SafetyTest(SafeTestCase):
    def test_outside_refused(self):
        # Nur die Prüfung selbst wird aufgerufen, es wird nichts geschrieben.
        for path in ("/tmp/außerhalb", "/home/nutzer/datei", "/etc/passwd", str(self.tmp) + "/../../x"):
            with self.assertRaises(PermissionError, msg=path):
                assert_writable(path)

    def test_inside_allowed(self):
        assert_writable(self.tmp / "neu")
        assert_writable(self.tmp / "a" / "b" / "c")

    def test_symlink_escape(self):
        os.symlink("/etc", self.tmp / "raus")
        with self.assertRaises(PermissionError):
            assert_writable(self.tmp / "raus" / "datei")
        with self.assertRaises(PermissionError):
            assert_writable(self.tmp / "raus")
        # Die Verknüpfung selbst liegt im Testordner und darf entfernt werden.
        assert_writable(self.tmp / "raus", follow=False)

    def test_writing_modules_are_guarded(self):
        from d6explorer.settings import Settings, write_json_atomic

        with self.assertRaises(PermissionError):
            write_json_atomic(__import__("pathlib").Path("/tmp/d6x-verboten.json"), {})
        settings = Settings(__import__("pathlib").Path("/tmp/d6x-verboten-settings.json"))
        with self.assertRaises(PermissionError):
            settings.set("view_mode", "list")
        self.assertFalse(os.path.exists("/tmp/d6x-verboten-settings.json"))


if __name__ == "__main__":
    unittest.main()

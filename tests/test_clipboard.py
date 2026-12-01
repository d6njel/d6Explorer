import os
import unittest

from PySide6.QtCore import QByteArray, QMimeData

from tests.base import SafeTestCase

from d6explorer.core import clipboard


class ClipboardTest(SafeTestCase):
    def test_roundtrip_with_cut_flag(self):
        files = [str(self.tmp / "mit Leer.txt"), str(self.tmp / "ümlaut #1?"), str(self.tmp / "100%"),
                 str(self.tmp / os.fsdecode(b"x\xff"))]
        clipboard.set_files(files, True)
        self.assertEqual(clipboard.get_files(), (files, True))
        clipboard.set_files(files[:1], False)
        self.assertEqual(clipboard.get_files(), (files[:1], False))
        clipboard.clear()
        self.assertIsNone(clipboard.get_files())

    def test_formats(self):
        data = clipboard.build_mime([str(self.tmp / "a b")], True)
        self.assertIn(b"%20", bytes(data.data("text/uri-list")))
        self.assertTrue(bytes(data.data(clipboard.GNOME)).startswith(b"cut\nfile://"))
        self.assertEqual(bytes(data.data(clipboard.KDE_CUT)), b"1")

    def test_foreign_data(self):
        data = QMimeData()
        data.setData("text/uri-list", QByteArray(b"# Kommentar\r\nhttps://example.org/x\r\nfile:///etc/hosts\r\n"))
        self.assertEqual(clipboard.paths_from_mime(data), ["/etc/hosts"])
        self.assertFalse(clipboard.is_cut(data))
        text = QMimeData()
        text.setText("nur Text")
        self.assertEqual(clipboard.paths_from_mime(text), [])


if __name__ == "__main__":
    unittest.main()

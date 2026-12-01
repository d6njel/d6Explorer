import time
import unittest

from tests.base import ROOT, SafeTestCase

from d6explorer.util.format import (display_name, format_count, format_datetime, format_percent, format_size,
                                    format_usage)
from d6explorer.util.natsort import nat_key, normalize


class FormatTest(SafeTestCase):
    def test_usage_exact(self):
        self.assertEqual(format_usage(214_500_000_000, 512_000_000_000), "214,5 GB von 512,0 GB belegt (41,9 %)")

    def test_size_limits(self):
        self.assertEqual(format_size(0), "0 B")
        self.assertEqual(format_size(512), "512 B")
        self.assertEqual(format_size(999), "999 B")
        self.assertEqual(format_size(1000), "1,0 KB")
        self.assertEqual(format_size(1500), "1,5 KB")
        self.assertEqual(format_size(999_999), "1,0 MB")
        self.assertEqual(format_size(1_200_000_000_000), "1,2 TB")

    def test_percent_count(self):
        self.assertEqual(format_percent(41.89), "41,9 %")
        self.assertEqual(format_usage(0, 0), "0 B von 0 B belegt (0,0 %)")
        self.assertEqual(format_count(1), "1 Element")
        self.assertEqual(format_count(12), "12 Elemente")
        self.assertEqual(format_count(12345), "12.345 Elemente")

    def test_datetime(self):
        now = time.mktime((2026, 11, 30, 18, 0, 0, 0, 0, -1))
        today = time.mktime((2026, 11, 30, 14, 3, 0, 0, 0, -1))
        self.assertEqual(format_datetime(today, now), "Heute, 14:03")
        self.assertEqual(format_datetime(today - 86400, now), "Gestern, 14:03")
        self.assertEqual(format_datetime(today - 5 * 86400, now), "25.11.2026, 14:03")

    def test_natsort_and_surrogates(self):
        names = ["Bild 10", "bild 9", "Äpfel", "Zebra"]
        self.assertEqual(sorted(names, key=nat_key), ["Äpfel", "bild 9", "Bild 10", "Zebra"])
        self.assertEqual(normalize("Café"), "cafe")
        self.assertEqual(display_name(b"a\xffb".decode("utf-8", "surrogateescape")), "a�b")


class DocumentationTest(SafeTestCase):
    def test_shortcuts_and_search_syntax_documented(self):
        from d6explorer.ui.dialogs.settings import SHORTCUTS

        text = (ROOT / "DOKUMENTATION.md").read_text(encoding="utf-8")
        for key, action in SHORTCUTS:
            self.assertIn(f"| {key} | {action} |", text)
        from d6explorer.core.search.query import KEYS, KINDS

        english = {"image", "music", "document", "archive", "folder", "file"}
        spelling_variants = {"grösse", "geaendert", "path"}
        for word in (set(KEYS) - spelling_variants) | (set(KINDS) - english):
            self.assertIn(word, text, word)


if __name__ == "__main__":
    unittest.main()

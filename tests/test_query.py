import datetime as dt
import os
import unittest

from tests.base import SafeTestCase

from d6explorer.core.search import query as q
from d6explorer.core.search.ignore import IgnoreRules
from d6explorer.settings import DEFAULT_IGNORE, DEFAULTS

TODAY = dt.date(2026, 11, 30)


def stamp(year, month, day, hour=0):
    return dt.datetime(year, month, day, hour).timestamp()


class QueryTest(SafeTestCase):
    def parse(self, text):
        return q.parse(text, DEFAULTS["tag_labels"], TODAY)

    def match(self, text, name, is_dir=False, size=0, mtime=0.0, path=None):
        return self.parse(text).matches(name, is_dir, size, mtime, path or "/h/" + name)

    def test_words_accents_phrases_excludes(self):
        self.assertTrue(self.match("foto", "Urlaubsfoto.JPG"))
        self.assertTrue(self.match("cafe", "Café.txt"))
        self.assertTrue(self.match("CAFÉ", "cafe.txt"))
        self.assertTrue(self.match("urlaub foto", "foto-urlaub"))
        self.assertFalse(self.match("urlaub foto", "foto"))
        self.assertTrue(self.match('"mein foto"', "Mein Foto.png"))
        self.assertFalse(self.match('"mein foto"', "foto mein.png"))
        self.assertFalse(self.match("foto -urlaub", "urlaubsfoto"))
        self.assertTrue(self.match('foto -"alt neu"', "foto"))

    def test_globs_and_extensions(self):
        self.assertEqual(self.parse("*.pdf").exts, {"pdf"})
        self.assertTrue(self.match("*.PDF", "a.pdf"))
        self.assertTrue(self.match("ext:pdf,docx", "a.docx"))
        self.assertTrue(self.match("endung:.tar.gz", "a.tar.gz"))
        self.assertFalse(self.match("ext:pdf", "ordner.pdf", is_dir=True))
        self.assertTrue(self.match("bild?.*", "bild1.png"))
        self.assertFalse(self.match("bild?.*", "bild12.png"))

    def test_kinds(self):
        self.assertTrue(self.match("typ:bild", "a.png"))
        self.assertFalse(self.match("type:bild", "a.mp3"))
        self.assertTrue(self.match("typ:musik", "a.mp3"))
        self.assertTrue(self.match("typ:video", "a.mp4"))
        self.assertTrue(self.match("typ:dokument", "a.pdf"))
        self.assertTrue(self.match("typ:archiv", "a.zip"))
        self.assertTrue(self.match("typ:code", "a.py"))
        self.assertTrue(self.match("typ:text", "a.txt"))
        self.assertTrue(self.match("typ:ordner", "x", is_dir=True))
        self.assertFalse(self.match("typ:datei", "x", is_dir=True))

    def test_tags(self):
        for text in ("tag:rot", "tag:red", "TAG:Rot"):
            self.assertEqual(self.parse(text).tags, {"red"}, text)
        labels = dict(DEFAULTS["tag_labels"], blue="Arbeit")
        self.assertEqual(q.parse("tag:arbeit", labels).tags, {"blue"})
        self.assertTrue(self.parse("tag:pink").errors)

    def test_sizes(self):
        self.assertEqual(self.parse("größe:>10MB").size_min, 10_000_001)
        self.assertEqual(self.parse("groesse:<1,5GB").size_max, 1_499_999_999)
        self.assertEqual(self.parse("size:>=2KB").size_min, 2000)
        self.assertEqual(self.parse("size:<=7B").size_max, 7)
        ranged = self.parse("size:10MB..1GB")
        self.assertEqual((ranged.size_min, ranged.size_max), (10**7, 10**9))
        self.assertFalse(self.match("size:>1KB", "d", is_dir=True, size=4096))

    def test_dates(self):
        spans = {
            "datum:heute": (stamp(2026, 11, 30), stamp(2026, 12, 1)),
            "datum:gestern": (stamp(2026, 11, 29), stamp(2026, 11, 30)),
            "date:woche": (stamp(2026, 11, 24), stamp(2026, 12, 1)),
            "geändert:monat": (stamp(2026, 11, 1), stamp(2026, 12, 1)),
            "datum:jahr": (stamp(2025, 12, 1), stamp(2026, 12, 1)),
            "datum:>2024-01-01": (stamp(2024, 1, 2), None),
            "datum:<2024-06-30": (None, stamp(2024, 6, 30)),
            "datum:2024": (stamp(2024, 1, 1), stamp(2025, 1, 1)),
            "datum:2024-03": (stamp(2024, 3, 1), stamp(2024, 4, 1)),
            "datum:2024-01..2024-06": (stamp(2024, 1, 1), stamp(2024, 7, 1)),
            "datum:30.11.2026": (stamp(2026, 11, 30), stamp(2026, 12, 1)),
        }
        for text, expected in spans.items():
            parsed = self.parse(text)
            self.assertEqual((parsed.date_from, parsed.date_to), expected, text)

    def test_paths_unknown_prefix_and_errors(self):
        home = os.environ["HOME"]
        self.assertEqual(self.parse("in:~/Dokumente").in_paths, [home + "/Dokumente"])
        self.assertEqual(self.parse('in:"~/Meine Sachen"').in_paths, [home + "/Meine Sachen"])
        self.assertTrue(self.match("pfad:urlaub", "a", path="/h/Urlaub 2024/a"))
        self.assertEqual(self.parse("xyz:abc").terms, ["xyz:abc"])
        broken = self.parse("foto größe:riesig datum:2024-13")
        self.assertEqual(broken.terms, ["foto"])
        self.assertEqual(len(broken.errors), 2)
        self.assertTrue(self.parse("ext:").is_empty)
        self.assertTrue(self.parse("  ").is_empty)
        self.assertTrue(self.parse(".bashrc").wants_hidden)

    def test_ignore_rules(self):
        rules = IgnoreRules(DEFAULT_IGNORE, "/h")
        for path in ("/h/p/node_modules", "/h/.cache", "/h/.local/share/Trash", "/h/.var/app/x/cache",
                     "/h/.config/app/Cache", "/h/.d6x-ab12", "/proc"):
            self.assertTrue(rules.ignored_dir(path, os.path.basename(path)), path)
        for path in ("/h/Dokumente", "/h/.config/app", "/h/projekt/share/Trash", "/tmp/x/y"):
            self.assertFalse(rules.ignored_dir(path, os.path.basename(path)), path)
        self.assertTrue(rules.ignored_file(".d6part-1-a"))
        self.assertTrue(rules.excludes_path("/h", "/h/a/.git/objects"))


if __name__ == "__main__":
    unittest.main()

import os
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path

from PySide6.QtCore import QObject

from tests.base import TEST_ROOT, SafeTestCase, app, wait_until

from d6explorer.core import fileops
from d6explorer.core.search import crawler, engine as engine_module
from d6explorer.core.search.engine import SearchEngine, rank
from d6explorer.core.search.ignore import IgnoreRules
from d6explorer.core.search.index import SearchIndex
from d6explorer.core.tags import TagStore
from d6explorer.settings import Settings

FOLDERS, PER_FOLDER = 200, 100


class Collector(QObject):
    def __init__(self, engine):
        super().__init__()
        self.found, self.finished, self.texts = {}, set(), {}
        engine.results.connect(self.add)
        engine.done.connect(self.end)
        engine.status.connect(self.say)

    def add(self, generation, entries):
        self.found.setdefault(generation, []).extend(entries)

    def end(self, generation):
        self.finished.add(generation)

    def say(self, generation, text):
        self.texts[generation] = text


class SearchTest(unittest.TestCase):
    """Ein gemeinsamer Baum mit 20.000 Dateien."""

    @classmethod
    def setUpClass(cls):
        app()
        cls.base = Path(tempfile.mkdtemp(prefix="suche-", dir=TEST_ROOT))
        cls.root = cls.base / "baum"
        for folder in range(FOLDERS):
            directory = cls.root / f"gruppe{folder % 10}" / f"ordner{folder:03}"
            directory.mkdir(parents=True)
            for number in range(PER_FOLDER):
                open(directory / f"datei_{folder:03}_{number:03}.txt", "w").close()
        (cls.root / "Urlaubsfoto.JPG").write_bytes(b"x" * 20_000)
        (cls.root / "bericht.pdf").write_text("p")
        os.utime(cls.root / "bericht.pdf", (1_700_000_000, 1_700_000_000))
        for hidden in ("node_modules", ".cache"):
            (cls.root / hidden).mkdir()
            (cls.root / hidden / "ignoriert_foto.txt").write_text("x")
        (cls.root / ".versteckt_foto").write_text("x")
        os.symlink(cls.root, cls.root / "gruppe0" / "schleife")

        cls.settings = Settings(cls.base / "settings.json")
        cls.settings.set("index_roots", [str(cls.root)])
        cls.tags = TagStore(cls.base / "tags.sqlite", cls.settings)
        cls.index = SearchIndex(cls.settings, cls.base / "index.sqlite")
        started = time.monotonic()
        cls.index.build_full(threading.Event())
        cls.build_seconds = time.monotonic() - started
        cls.engine = SearchEngine(cls.settings, cls.index, cls.tags)
        cls.collector = Collector(cls.engine)

    @classmethod
    def tearDownClass(cls):
        cls.index.close()
        cls.tags.close()
        shutil.rmtree(cls.base, ignore_errors=True)

    def search(self, text, scope="home", root=None):
        generation = self.engine.next_generation()
        self.engine.search(text, (scope, str(root or self.root)), generation)
        self.assertTrue(wait_until(lambda: generation in self.collector.finished, 30))
        return self.collector.found.get(generation, [])

    def names(self, text, **kwargs):
        # Bereich über in: auf den Testbaum einschränken.
        if kwargs.get("scope", "home") == "home":
            text += f' in:"{self.root}"'
        return sorted(e.name for e in self.search(text, **kwargs))

    def test_build_time_and_count(self):
        self.assertLess(self.build_seconds, 10)
        self.assertGreaterEqual(self.index.count(), FOLDERS * PER_FOLDER)
        self.assertTrue(self.index.covers(str(self.root)))
        self.assertFalse(self.index.covers(str(self.root / "node_modules")))
        self.assertFalse(self.index.covers(str(self.base)))

    def test_index_query_fast(self):
        from d6explorer.core.search import query

        started = time.perf_counter()
        rows = list(self.index.candidates(query.parse("datei_123_04"), str(self.root), threading.Event()))
        self.assertLess(time.perf_counter() - started, 0.15)
        self.assertEqual(len(rows), 10)
        started = time.perf_counter()
        self.assertEqual(self.names("urlaubsfoto"), ["Urlaubsfoto.JPG"])
        self.assertLess(time.perf_counter() - started, 0.5)

    def test_ignored_and_hidden_and_loop(self):
        self.assertEqual(self.names("foto"), ["Urlaubsfoto.JPG"])
        self.assertEqual(self.names("foto", scope="folder"), ["Urlaubsfoto.JPG"])
        self.assertEqual(self.names(".versteckt"), [".versteckt_foto"])
        self.assertEqual(self.names("schleife", scope="folder"), ["schleife"])

    def test_filters(self):
        self.assertEqual(self.names("ext:pdf"), ["bericht.pdf"])
        self.assertEqual(self.names("typ:bild"), ["Urlaubsfoto.JPG"])
        self.assertEqual(self.names("größe:>10KB"), ["Urlaubsfoto.JPG"])
        self.assertEqual(self.names("datum:2023"), ["bericht.pdf"])
        self.assertEqual(self.names("ur"), ["Urlaubsfoto.JPG"], "kurze Begriffe laufen ohne Trigramm")
        self.assertEqual(self.names("ordner007 typ:ordner"), ["ordner007"])
        self.assertEqual(self.names("foto -urlaub"), [])
        self.tags.set_tag([str(self.root / "bericht.pdf")], "red", True)
        found = self.search("tag:rot", scope="folder")
        self.assertEqual([(e.name, e.tags) for e in found], [("bericht.pdf", ("red",))])
        self.assertEqual(self.search("tag:blau", scope="folder"), [])

    def test_live_scan_finds_fresh_file_and_drops_stale(self):
        fresh = self.root / "gruppe1" / "ganz_frisch.txt"
        fresh.write_text("x")
        try:
            self.assertEqual(self.names("ganz_frisch", scope="folder"), ["ganz_frisch.txt"])
        finally:
            fresh.unlink()
        victim = self.root / "gruppe0" / "ordner000" / "datei_000_000.txt"
        victim.unlink()
        try:
            self.assertEqual(self.names("datei_000_000"), [], "Indextreffer ohne Datei entfallen")
        finally:
            victim.touch()

    def test_incremental_and_notify(self):
        folder = self.root / "gruppe2" / "neu"
        folder.mkdir()
        (folder / "zuwachs.txt").write_text("x")
        self.assertEqual(self.names("zuwachs"), [])
        self.index.update_incremental(threading.Event())
        self.assertEqual(self.names("zuwachs"), ["zuwachs.txt"])
        os.rename(folder, folder.with_name("umbenannt"))
        self.index.notify_moved(str(folder), str(folder.with_name("umbenannt")))
        found = self.search(f'zuwachs in:"{self.root}"')
        self.assertEqual([e.extra["location"] for e in found], [str(folder.with_name("umbenannt"))])
        (folder.with_name("umbenannt") / "zuwachs.txt").unlink()
        folder.with_name("umbenannt").rmdir()
        self.index.update_incremental(threading.Event())
        rows = self.index._connection().execute("SELECT COUNT(*) FROM files WHERE norm LIKE '%zuwachs%'")
        self.assertEqual(rows.fetchone()[0], 0)

    def test_inode_lookup(self):
        path = self.root / "bericht.pdf"
        self.assertIn(str(path), self.index.paths_for_inode(os.lstat(path).st_ino))

    def test_hooks_survive_wildcard_names(self):
        odd = self.root / "100%_ordner"
        odd.mkdir()
        (odd / "inhalt_xyz").write_text("")
        sibling = self.root / "100AB_ordner"
        sibling.mkdir()
        (sibling / "inhalt_abc").write_text("")
        fileops.set_hooks(index=self.index)
        try:
            fileops.hooks.created(str(odd))
            fileops.hooks.created(str(sibling))
            self.assertEqual(self.names("inhalt"), ["inhalt_abc", "inhalt_xyz"])
            shutil.rmtree(odd)
            fileops.hooks.deleted(str(odd))
            self.assertEqual(self.names("inhalt"), ["inhalt_abc"])
            shutil.rmtree(sibling)
            fileops.hooks.deleted(str(sibling))
        finally:
            fileops.set_hooks()

    def test_cancel_is_quick(self):
        generation = self.engine.next_generation()
        self.engine.search("datei", ("folder", str(self.root)), generation)
        time.sleep(0.03)
        started = time.monotonic()
        self.engine.cancel(generation)
        self.assertTrue(wait_until(lambda: generation in self.collector.finished, 5))
        self.assertLess(time.monotonic() - started, 0.2)

    def test_limit(self):
        found = self.names("datei", scope="folder")
        self.assertEqual(len(found), engine_module.LIMIT)
        self.assertIn("Mehr als 10.000 Treffer", self.collector.texts[max(self.collector.texts)])

    def test_rank(self):
        order = [rank(n, n.lower(), ["foto"]) for n in ("foto", "foto1", "mein_foto", "meinFoto", "urlaubsfoto")]
        self.assertEqual(order, [0, 1, 2, 2, 3])

    def test_crawler_batches_and_bad_root(self):
        sizes = []
        crawler.crawl([str(self.root)], IgnoreRules([]), threading.Event(),
                      lambda batch: sizes.append(sum(len(x.items) for x in batch)))
        self.assertLessEqual(max(sizes), crawler.BATCH)
        crawler.crawl([str(self.base / "gibtsnicht")], IgnoreRules([]), threading.Event(), self.fail)


class BackgroundIndexTest(SafeTestCase):
    def test_thread_builds_and_stops(self):
        self.make_tree({"w": {"abc.txt": "x"}})
        settings = Settings(self.tmp / "settings.json")
        settings.set("index_roots", [str(self.tmp / "w")])
        index = SearchIndex(settings, self.tmp / "index.sqlite")
        index.start()
        index.request_rebuild()
        try:
            self.assertTrue(wait_until(index.complete, 10))
        finally:
            index.stop()
            index.close()

    def test_corrupt_database_is_recreated(self):
        (self.tmp / "index.sqlite").write_bytes(b"kein sqlite" * 100)
        index = SearchIndex(Settings(self.tmp / "settings.json"), self.tmp / "index.sqlite")
        self.assertEqual(index.count(), 0)
        index.close()


if __name__ == "__main__":
    unittest.main()

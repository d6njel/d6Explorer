"""Regression: Qt-Objekte dürfen nie in einem Arbeits-Thread zerstört werden."""
import gc
import shutil
import threading
import unittest

from PySide6.QtCore import QCoreApplication, QEvent, qInstallMessageHandler
from PySide6.QtGui import QPalette
from PySide6.QtTest import QTest

from tests.base import app, wait_until

from d6explorer import paths
from d6explorer.app import AppContext, GuiGarbageCollector, create_application
from d6explorer.core.location import Location


class LifetimeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app()
        cls.app = create_application(["d6explorer-test"])
        cls.root = paths.home() / "lebensdauer"
        for number in range(8):
            (cls.root / f"ordner{number}").mkdir(parents=True, exist_ok=True)
        cls.ctx = AppContext(cls.app, background_services=False)

    @classmethod
    def tearDownClass(cls):
        cls.ctx.shutdown()
        cls.app.setStyleSheet("")
        cls.app.setPalette(QPalette())
        shutil.rmtree(cls.root, ignore_errors=True)

    def record_collections(self):
        threads = []

        def note(phase, _info):
            if phase == "start":
                threads.append(threading.current_thread().name)

        gc.callbacks.append(note)
        self.addCleanup(gc.callbacks.remove, note)
        return threads

    def test_collection_only_in_gui_thread(self):
        self.assertIsNotNone(self.app.findChild(GuiGarbageCollector))
        self.assertFalse(gc.isenabled(), "automatisches Aufräumen muss abgeschaltet sein")
        threads = self.record_collections()

        def allocate():
            keep = [[number] for number in range(200_000)]
            del keep

        worker = threading.Thread(target=allocate, name="arbeiter")
        worker.start()
        worker.join()
        self.assertEqual(threads, [])
        garbage = [[number] for number in range(20_000)]
        self.assertTrue(wait_until(lambda: threads, 5), "der Zeitgeber räumt auf")
        self.assertEqual(set(threads), {"MainThread"})
        del garbage

    def test_closing_tabs_and_windows_while_threads_work(self):
        messages = []
        previous = qInstallMessageHandler(lambda _kind, _context, text: messages.append(text))
        self.addCleanup(qInstallMessageHandler, previous)
        for round_number in range(6):
            window = self.ctx.new_window([Location.file(self.root)])
            for number in range(8):
                window.open_tab(Location.file(self.root / f"ordner{number}"))
            window.toggle_split()
            QTest.qWait(40)
            while window.tabs.count() > 1:
                window.close_tab(1)
            window.current_pane().navigate(Location.file(self.root / "ordner0"))
            window.close()  # Abgleiche und Anbieter laufen noch
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            worker = threading.Thread(target=lambda: [[n] for n in range(50_000)])
            worker.start()
            gc.collect()
            for number in range(8):
                (self.root / f"ordner{number}" / f"neu{round_number}").write_text("x")
            QTest.qWait(60)
            worker.join()
        QTest.qWait(500)
        bad = [m for m in messages if "thread" in m.lower() or "QSocketNotifier" in m]
        self.assertEqual(bad, [])
        self.assertEqual(self.ctx.windows, [])


if __name__ == "__main__":
    unittest.main()

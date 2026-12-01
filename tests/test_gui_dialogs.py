"""Dialogabläufe mit echten Klicks: Konflikt, Fehler, Passwort, Beenden, Geräte, Server."""
import os
import shutil
import subprocess
import threading
import time
import unittest
from unittest import mock

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tests.base import app, wait_until

from d6explorer import paths
from d6explorer.app import AppContext, create_application
from d6explorer.core import archives, clipboard, devices, network
from d6explorer.core.jobs import Job
from d6explorer.core.location import Location
from d6explorer.util import helpers
from d6explorer.ui.dialogs import connect as connect_module
from d6explorer.ui.dialogs.conflict import ConflictDialog
from d6explorer.ui.dialogs.error import ErrorDialog
from d6explorer.ui.dialogs.password import PasswordDialog

FAKE_GIO = """#!/bin/sh
# Verhält sich wie "gio mount": fragt Benutzer und Passwort ab.
printf 'Authentication Required\\nUser [ich]: '
read user
printf 'Password: '
read password
if [ "$password" = "richtig" ]; then exit 0; fi
printf 'Password: '
read password
if [ "$password" = "richtig" ]; then exit 0; fi
echo 'gio: Anmeldung abgelehnt'
exit 2
"""


class DialogFlowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app()
        cls.app = create_application(["d6explorer-test"])
        cls.root = paths.home() / "dialoge"
        cls.ctx = AppContext(cls.app, background_services=False)
        cls.ctx.settings.set("theme_mode", "light")

    @classmethod
    def tearDownClass(cls):
        cls.ctx.shutdown()
        cls.app.setStyleSheet("")
        cls.app.setPalette(QPalette())
        shutil.rmtree(cls.root, ignore_errors=True)

    def setUp(self):
        shutil.rmtree(self.root, ignore_errors=True)
        (self.root / "quelle").mkdir(parents=True)
        (self.root / "ziel").mkdir()
        (self.root / "quelle" / "a.txt").write_text("neu")
        (self.root / "ziel" / "a.txt").write_text("alt")
        self.window = self.ctx.new_window([Location.file(self.root / "ziel")])
        self.addCleanup(self.close_window)
        self.seen = []

    def close_window(self):
        self.ctx.jobs.shutdown(5)
        QTest.qWait(50)
        for widget in self.app.topLevelWidgets():
            if widget.isVisible() and widget not in self.ctx.windows:
                widget.close()
        if self.window in self.ctx.windows:  # sonst bereits geschlossen und gelöscht
            self.window.close()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def idle(self):
        self.assertTrue(wait_until(lambda: not self.ctx.jobs.jobs(), 30))
        QTest.qWait(100)

    def answer_next(self, kind, action):
        """Wartet auf den nächsten sichtbaren Dialog dieser Art und bedient ihn."""
        timer = QTimer()

        def poll():
            dialog = QApplication.activeModalWidget()
            if isinstance(dialog, kind) and dialog.isVisible():
                timer.stop()
                self.seen.append(kind.__name__)
                action(dialog)

        timer.timeout.connect(poll)
        timer.start(20)
        self.addCleanup(timer.stop)
        return timer

    def paste_conflict(self):
        self.window.drop_files([str(self.root / "quelle" / "a.txt")], str(self.root / "ziel"),
                               Qt.KeyboardModifier.ControlModifier, False, QPoint())

    def test_conflict_dialog_keep_both_and_cancel(self):
        self.answer_next(ConflictDialog, lambda d: d.buttons["keep_both"].click())
        self.paste_conflict()
        self.idle()
        self.assertEqual((self.root / "ziel" / "a.txt").read_text(), "alt")
        self.assertEqual((self.root / "ziel" / "a (2).txt").read_text(), "neu")
        self.answer_next(ConflictDialog, lambda d: d.reject())
        self.paste_conflict()
        self.idle()
        self.assertEqual((self.root / "ziel" / "a.txt").read_text(), "alt")
        self.assertEqual(self.seen, ["ConflictDialog"] * 2)

    def test_window_cannot_close_while_question_is_open(self):
        results = []

        def try_close(dialog):
            results.append((self.window.close(), self.window.isVisible(), dialog.isVisible()))
            dialog.buttons["keep_both"].click()

        self.answer_next(ConflictDialog, try_close)
        with mock.patch.object(self.ctx, "_show_crash") as crash:
            self.paste_conflict()
            self.idle()
        crash.assert_not_called()
        self.assertEqual(results, [(False, True, True)])
        self.assertTrue((self.root / "ziel" / "a (2).txt").exists())
        self.assertTrue(self.window.close())

    def test_error_dialog_skip(self):
        os.chmod(self.root / "ziel", 0o500)
        self.addCleanup(os.chmod, self.root / "ziel", 0o700)

        def skip(dialog):
            next(b for b in dialog.buttons() if b.text().replace("&", "") == "Überspringen").click()

        self.answer_next(ErrorDialog, skip)
        (self.root / "quelle" / "b.txt").write_text("b")
        with mock.patch("d6explorer.app.error_dialog.report") as report:
            self.window.drop_files([str(self.root / "quelle" / "b.txt")], str(self.root / "ziel"),
                                   Qt.KeyboardModifier.ShiftModifier, False,
                                   QPoint())
            self.idle()
        self.assertEqual(self.seen, ["ErrorDialog"])
        self.assertIn("Zugriff verweigert", report.call_args[0][2][0])
        self.assertTrue((self.root / "quelle" / "b.txt").exists())

    def test_password_dialog(self):
        archive = self.root / "ziel" / "geheim.7z"
        subprocess.run([archives.seven_tool(), "a", "-pstreng", "-mhe=on", str(archive), "a.txt"], cwd=self.root / "quelle",
                       check=True, capture_output=True)

        def enter(dialog):
            dialog.edit.setText("streng")
            dialog.accept()

        self.answer_next(PasswordDialog, enter)
        self.window.extract([str(archive)], "subfolder")
        self.idle()
        self.assertEqual(self.seen, ["PasswordDialog"])
        self.assertEqual((self.root / "ziel" / "geheim" / "a.txt").read_text(), "neu")
        log = paths.cache_dir() / "d6explorer.log"
        if log.exists():
            self.assertNotIn("streng", log.read_text())

    def test_close_with_running_job(self):
        release = threading.Event()

        class Slow(Job):
            def execute(job):
                while not release.is_set() and not job.cancelled:
                    time.sleep(0.01)

        job = Slow("Langer Vorgang")
        self.window.run_job(job)
        self.addCleanup(release.set)
        with mock.patch("d6explorer.ui.dialogs.confirm.ask", return_value=False):
            self.assertFalse(self.window.close())
        self.assertTrue(self.window.isVisible())
        with mock.patch("d6explorer.ui.dialogs.confirm.ask", return_value=True):
            self.assertTrue(self.window.close())
        self.assertTrue(wait_until(lambda: job.result is not None, 5))
        self.assertTrue(job.result.cancelled)

    def test_mount_error_and_success(self):
        device = devices.Device("x", "/dev/fake", label="USB", size=10**9, fstype="vfat", removable=True)
        with mock.patch.object(devices, "mount", side_effect=devices.DeviceError("kaputt")), \
                mock.patch.object(self.window, "_warn") as warn:
            self.window.mount_device(device)
            self.assertTrue(wait_until(lambda: warn.called))
        self.assertEqual(warn.call_args[0], ("Einhängen", "kaputt"))
        with mock.patch.object(devices, "mount", return_value=str(self.root / "quelle")):
            self.window.mount_device(device)
            self.assertTrue(wait_until(
                lambda: self.window.current_pane().location.path == str(self.root / "quelle")))

    def _connect(self, passwords):
        tool = self.root / "gio"
        tool.write_text(FAKE_GIO)
        tool.chmod(0o755)
        real_which = shutil.which
        answers = list(passwords)

        def fake_answer(dialog, kind, text):
            self.seen.append(kind)
            return "ich" if kind == "user" else (answers.pop(0) if answers else None)

        patches = [
            mock.patch.object(connect_module.shutil, "which",
                              lambda name: str(tool) if name == "gio" else real_which(name)),
            mock.patch.object(connect_module, "test_root", lambda: None),
            mock.patch.object(connect_module.ConnectDialog, "_answer", fake_answer),
            mock.patch.object(network, "local_path_for", lambda _url: str(self.root / "quelle")),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        dialog = connect_module.ConnectDialog(self.window, "sftp://ich:mitpasswort@server/pfad")
        self.addCleanup(dialog.reject)
        dialog.remember.setChecked(True)
        self.addCleanup(network.remove_place, "sftp://ich@server/pfad")
        results = []
        dialog.connected.connect(results.append)
        dialog.start()
        return dialog, results

    def test_connect_prompts_and_success(self):
        _dialog, results = self._connect(["falsch", "richtig"])
        self.assertTrue(wait_until(lambda: results), self.seen)
        self.assertEqual(results, [str(self.root / "quelle")])
        self.assertEqual(self.seen, ["user", "password", "password"])
        self.assertEqual(network.load_places()[0]["url"], "sftp://ich@server/pfad", "Passwort nie speichern")

    def test_connect_failure(self):
        dialog, results = self._connect(["falsch", "falsch"])
        self.assertTrue(wait_until(lambda: "fehlgeschlagen" in dialog.status.text()), dialog.status.text())
        self.assertIn("Anmeldung abgelehnt", dialog.status.text())
        self.assertEqual(results, [])

    def test_connect_invalid_and_smb_hint(self):
        dialog = connect_module.ConnectDialog(self.window, "http://x")
        self.addCleanup(dialog.reject)
        dialog.start()
        self.assertIn("Bitte eine Adresse", dialog.status.text())
        with mock.patch.object(network, "needs_smb_package", return_value=True):
            dialog.address.setText("smb://nas/x")
            dialog.start()
        self.assertIn(helpers.install_hint("gvfs-smb"), dialog.status.text())

    def test_pin_by_dropping_on_favorites_header(self):
        section = self.window.sidebar.sections["favorites"]
        data = clipboard.build_mime([str(self.root / "quelle")], False)
        left, none = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
        QApplication.sendEvent(section, QDragEnterEvent(QPoint(5, 5), Qt.DropAction.CopyAction, data, left, none))
        QApplication.sendEvent(section, QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, data, left, none))
        self.assertTrue(self.ctx.bookmarks.contains(str(self.root / "quelle")))
        self.ctx.bookmarks.remove(str(self.root / "quelle"))


if __name__ == "__main__":
    unittest.main()

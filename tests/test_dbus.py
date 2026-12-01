"""D-Bus-Dienste. Läuft ausschließlich auf dem privaten Bus von dbus-run-session."""
import os
import subprocess
import sys
import time
import unittest

from tests.base import ROOT, SafeTestCase, app, wait_until

from d6explorer.core import dbus_service


class Recorder:
    def __init__(self):
        self.calls = []

    def show_folders(self, uris, startup_id):
        self.calls.append(("folders", uris, startup_id))

    def show_items(self, uris, startup_id):
        self.calls.append(("items", uris, startup_id))

    def show_properties(self, uris, startup_id):
        self.calls.append(("properties", uris, startup_id))

    def open_uris(self, uris, new_window):
        self.calls.append(("open", uris, new_window))


@unittest.skipUnless(os.environ.get("D6X_PRIVATE_BUS") == "1", "nur auf einem privaten Session-Bus")
class DBusTest(SafeTestCase):
    def setUp(self):
        super().setUp()
        self.env = dict(os.environ)
        self.env.pop("D6X_NO_DBUS", None)

    def gdbus(self, destination, path, method, *args):
        process = subprocess.Popen(
            ["gdbus", "call", "--session", "--timeout", "20", "--dest", destination, "--object-path", path,
             "--method", method, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.assertTrue(wait_until(lambda: process.poll() is not None, 25), method)
        _out, errors = process.communicate()
        self.assertEqual(process.returncode, 0, errors)

    def owner_exists(self, name):
        from PySide6.QtDBus import QDBusConnection

        return QDBusConnection.sessionBus().interface().isServiceRegistered(name).value()

    def service(self):
        handler = Recorder()
        service = dbus_service.DBusService()
        self.addCleanup(service.close)
        self.assertTrue(service.claim_instance(handler))
        self.assertTrue(service.export_file_manager(handler, True))
        return handler, service

    def test_file_manager_interface(self):
        handler, _service = self.service()
        uri = "file:///tmp/Mein%20Ordner/%C3%A4.txt"
        for method in ("ShowItems", "ShowFolders", "ShowItemProperties"):
            self.gdbus("org.freedesktop.FileManager1", "/org/freedesktop/FileManager1",
                       f"org.freedesktop.FileManager1.{method}", f"['{uri}']", "token")
        self.assertEqual([c[0] for c in handler.calls], ["items", "folders", "properties"])
        self.assertEqual(handler.calls[0][1:], ([uri], "token"))
        from d6explorer.core.location import path_from_uri

        self.assertEqual(path_from_uri(handler.calls[0][1][0]), "/tmp/Mein Ordner/ä.txt")

    def test_second_start_forwards_and_exits(self):
        handler, _service = self.service()
        (self.tmp / "ordner").mkdir()
        for args, expected_new in ((["ordner"], False), (["--new-window", "ordner"], True), ([], True)):
            handler.calls.clear()
            process = subprocess.Popen([sys.executable, str(ROOT / "d6explorer.py"), *args], cwd=self.tmp,
                                       env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.addCleanup(process.kill)
            self.assertTrue(wait_until(lambda: process.poll() is not None, 25), args)
            _out, errors = process.communicate()
            self.assertEqual(process.returncode, 0, errors)
            uris = [f"file://{self.tmp}/ordner"] if args else []
            self.assertEqual(handler.calls, [("open", uris, expected_new)], errors)

    def spawn(self, *args):
        process = subprocess.Popen([sys.executable, str(ROOT / "d6explorer.py"), *args], env=self.env,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)

        def stop():
            process.terminate()
            try:
                _out, errors = process.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                _out, errors = process.communicate()
            self.assertNotIn("Traceback", errors)

        self.addCleanup(stop)
        return process

    def test_service_mode_without_window(self):
        process = self.spawn("--dbus-service")
        self.assertTrue(wait_until(lambda: self.owner_exists("org.freedesktop.FileManager1"), 25))
        self.assertTrue(self.owner_exists("org.d6.Explorer"))
        self.gdbus("org.freedesktop.FileManager1", "/org/freedesktop/FileManager1",
                   "org.freedesktop.FileManager1.ShowFolders", f"['file://{self.tmp}']", "")
        time.sleep(0.5)
        self.assertIsNone(process.poll())

    def test_service_mode_forwards_to_running_instance(self):
        handler = Recorder()
        service = dbus_service.DBusService()
        self.addCleanup(service.close)
        self.assertTrue(service.claim_instance(handler))
        service.export_file_manager(handler, False)
        self.assertFalse(self.owner_exists("org.freedesktop.FileManager1"))
        self.spawn("--dbus-service")
        self.assertTrue(wait_until(lambda: self.owner_exists("org.freedesktop.FileManager1"), 25))
        self.gdbus("org.freedesktop.FileManager1", "/org/freedesktop/FileManager1",
                   "org.freedesktop.FileManager1.ShowItems", f"['file://{self.tmp}/x']", "")
        self.assertTrue(wait_until(lambda: handler.calls, 10))
        self.assertEqual(handler.calls, [("items", [f"file://{self.tmp}/x"], "")])

    def test_name_already_taken_and_default_detection(self):
        from PySide6.QtDBus import QDBusConnection

        other = QDBusConnection.connectToBus(QDBusConnection.BusType.SessionBus, "fremd")
        self.addCleanup(QDBusConnection.disconnectFromBus, "fremd")
        self.assertTrue(other.registerService("org.freedesktop.FileManager1"))
        self.addCleanup(other.unregisterService, "org.freedesktop.FileManager1")
        service = dbus_service.DBusService()
        self.addCleanup(service.close)
        self.assertFalse(service.export_file_manager(Recorder(), True))
        self.assertFalse(dbus_service.is_configured_default())
        target = dbus_service.default_service_file()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("Exec=/x/bin/d6explorer --dbus-service\n")
        self.addCleanup(target.unlink)
        self.assertTrue(dbus_service.is_configured_default())
        app()


if __name__ == "__main__":
    unittest.main()

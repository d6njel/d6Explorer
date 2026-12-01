"""Installations- und Standard-Skripte, ausschließlich in einem eigenen Wegwerf-HOME."""
import os
import re
import shutil
import subprocess
import unittest

from tests.base import ROOT, SafeTestCase

SCRIPTS = ROOT / "scripts"
# install.sh ohne AppImage braucht PySide6 im System-Python.
SYSTEM_PYSIDE = subprocess.run(["/usr/bin/python3", "-c", "import PySide6.QtWidgets, PySide6.QtPdf"],
                               capture_output=True).returncode == 0 if os.path.exists("/usr/bin/python3") else False
needs_source_install = unittest.skipUnless(SYSTEM_PYSIDE, "kein PySide6 im System-Python")
needs_xdg_mime = unittest.skipUnless(shutil.which("xdg-mime"), "xdg-mime fehlt")


class ScriptsTest(SafeTestCase):
    def setUp(self):
        super().setUp()
        self.home = self.tmp / "heim"
        self.config = self.home / ".config"
        self.data = self.home / ".local" / "share"
        self.cache = self.home / ".cache"
        for folder in (self.config, self.data, self.cache, self.home / "Arbeitsfläche"):
            folder.mkdir(parents=True)
        (self.config / "user-dirs.dirs").write_text('XDG_DESKTOP_DIR="$HOME/Arbeitsfläche"\n')
        self.env = dict(os.environ, HOME=str(self.home), XDG_CONFIG_HOME=str(self.config),
                        XDG_DATA_HOME=str(self.data), XDG_CACHE_HOME=str(self.cache))
        self.assertTrue(str(self.home).startswith(os.environ["D6X_TEST_ROOT"]))
        self.app = self.data / "d6explorer"
        self.launcher = self.home / ".local" / "bin" / "d6explorer"
        self.desktop = self.data / "applications" / "d6explorer.desktop"
        self.service = self.data / "dbus-1" / "services" / "org.freedesktop.FileManager1.service"
        self.mimeapps = self.config / "mimeapps.list"

    def run_script(self, script, *args, check=True, stdin=""):
        result = subprocess.run(["bash", str(script), *args], env=self.env, capture_output=True, text=True,
                                input=stdin, timeout=120)
        if check:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def query_default(self):
        return subprocess.run(["xdg-mime", "query", "default", "inode/directory"], env=self.env,
                              capture_output=True, text=True, timeout=60).stdout.strip()

    @needs_source_install
    def test_install_files_and_desktop_entry(self):
        output = self.run_script(SCRIPTS / "install.sh", "--schreibtisch").stdout
        self.assertIn("NICHT geändert", output)
        for path in (self.app / "d6explorer.py", self.app / "d6explorer" / "app.py",
                     self.app / "DOKUMENTATION.md", self.app / "scripts" / "set-default.sh", self.launcher,
                     self.desktop, self.data / "icons/hicolor/scalable/apps/d6explorer.svg",
                     self.home / "Arbeitsfläche" / "d6explorer.desktop"):
            self.assertTrue(path.is_file(), path)
        self.assertTrue(os.access(self.launcher, os.X_OK))
        self.assertEqual(list(self.app.rglob("__pycache__")), [])
        text = self.desktop.read_text()
        self.assertIn(f"Exec={self.launcher} %U", text)
        self.assertIn("MimeType=inode/directory;", text)
        self.assertNotIn("@LAUNCHER@", text)
        if shutil.which("desktop-file-validate"):
            check = subprocess.run(["desktop-file-validate", str(self.desktop)], capture_output=True, text=True)
            self.assertEqual((check.returncode, check.stdout), (0, ""), check.stdout + check.stderr)
        self.assertFalse(self.mimeapps.exists() and "d6explorer" in self.mimeapps.read_text())
        self.assertFalse(self.service.exists())
        version = subprocess.run([str(self.launcher), "--version"], env=self.env, capture_output=True, text=True)
        self.assertEqual(version.stdout.strip(), "d6Explorer 1.0.0", version.stderr)

    @needs_source_install
    def test_installed_program_starts(self):
        self.run_script(SCRIPTS / "install.sh")
        env = dict(self.env, D6X_TEST_ROOT=str(self.tmp), D6X_NO_DBUS="1", QT_QPA_PLATFORM="offscreen")
        result = subprocess.run(["timeout", "4", str(self.launcher)], env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 124, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        log = (self.cache / "d6explorer" / "d6explorer.log").read_text()
        self.assertNotIn("Traceback", log)

    @needs_source_install
    def test_reinstall_and_uninstall_keep_tags(self):
        self.run_script(SCRIPTS / "install.sh")
        (self.app / "tags.sqlite").write_text("meine Tags")
        self.run_script(SCRIPTS / "install.sh")
        self.assertEqual((self.app / "tags.sqlite").read_text(), "meine Tags")
        self.assertFalse((self.app / ".alt").exists())
        refused = self.run_script(self.app / "scripts" / "install.sh", check=False)
        self.assertNotEqual(refused.returncode, 0)
        self.run_script(self.app / "scripts" / "uninstall.sh")
        self.assertEqual(os.listdir(self.app), ["tags.sqlite"])
        self.assertFalse(self.launcher.exists() or self.desktop.exists())

    @needs_source_install
    @needs_xdg_mime
    def test_set_and_unset_default(self):
        self.assertNotEqual(self.run_script(SCRIPTS / "set-default.sh", check=False).returncode, 0)
        self.run_script(SCRIPTS / "install.sh")
        self.mimeapps.write_text("[Default Applications]\ninode/directory=org.kde.dolphin.desktop\n"
                                 "text/plain=mein.desktop\n")
        output = self.run_script(self.app / "scripts" / "set-default.sh").stdout
        self.assertIn("ab- und wieder anmelden", output)
        self.assertIn("inode/directory=d6explorer.desktop", self.mimeapps.read_text())
        self.assertIn("text/plain=mein.desktop", self.mimeapps.read_text())
        self.assertEqual(self.query_default(), "d6explorer.desktop")
        self.assertIn(f"Exec={self.launcher} --dbus-service", self.service.read_text())
        backups = list((self.app / "backup").glob("mimeapps.list.*"))
        self.assertEqual(len(backups), 1)
        self.assertIn("dolphin", backups[0].read_text())
        self.run_script(self.app / "scripts" / "set-default.sh")  # wiederholbar
        previous = (self.app / "backup" / "previous-default.txt").read_text().strip()
        self.assertEqual(previous, "org.kde.dolphin.desktop")
        self.run_script(self.app / "scripts" / "unset-default.sh")
        self.assertEqual(self.query_default(), "org.kde.dolphin.desktop")
        self.assertNotIn("d6explorer", self.mimeapps.read_text())
        self.assertFalse(self.service.exists())
        self.run_script(self.app / "scripts" / "unset-default.sh")

    @needs_source_install
    @needs_xdg_mime
    def test_unset_default_without_previous_manager(self):
        self.run_script(SCRIPTS / "install.sh")
        self.mimeapps.write_text("[Default Applications]\ninode/directory=gibt-es-nicht.desktop\n"
                                 "text/plain=mein.desktop\n")
        self.run_script(SCRIPTS / "set-default.sh")
        (self.app / "backup" / "previous-default.txt").write_text("gibt-es-nicht.desktop\n")
        result = self.run_script(self.app / "scripts" / "unset-default.sh")
        self.assertEqual(result.returncode, 0)
        self.assertNotIn("d6explorer", self.query_default())
        self.assertNotIn("d6explorer", self.mimeapps.read_text())
        self.assertIn("text/plain=mein.desktop", self.mimeapps.read_text())

    @needs_source_install
    @needs_xdg_mime
    def test_foreign_service_file_restored(self):
        self.run_script(SCRIPTS / "install.sh")
        self.service.parent.mkdir(parents=True)
        self.service.write_text("[D-BUS Service]\nName=org.freedesktop.FileManager1\nExec=/anderes\n")
        self.run_script(SCRIPTS / "set-default.sh")
        self.assertIn("d6explorer", self.service.read_text())
        self.run_script(SCRIPTS / "unset-default.sh")
        self.assertIn("Exec=/anderes", self.service.read_text())

    @needs_source_install
    @needs_xdg_mime
    def test_uninstall_everything(self):
        self.run_script(SCRIPTS / "install.sh", "--schreibtisch")
        self.run_script(SCRIPTS / "set-default.sh")
        for folder in (self.config / "d6explorer", self.cache / "d6explorer"):
            folder.mkdir(exist_ok=True)
            (folder / "x").write_text("x")
        aborted = self.run_script(SCRIPTS / "uninstall.sh", "--alles", check=False, stdin="n\n")
        self.assertNotEqual(aborted.returncode, 0)
        self.assertTrue(self.launcher.exists())
        self.run_script(self.app / "scripts" / "uninstall.sh", "--alles", "--ja")
        for path in (self.app, self.config / "d6explorer", self.cache / "d6explorer", self.launcher,
                     self.desktop, self.service, self.home / "Arbeitsfläche" / "d6explorer.desktop"):
            self.assertFalse(path.exists(), path)
        self.assertNotIn("d6explorer", self.query_default())

    def test_appimage_integration(self):
        appimage = self.tmp / "Mein Ordner" / "d6Explorer-test.AppImage"
        appimage.parent.mkdir()
        appimage.write_text('#!/bin/sh\necho "gestartet $*"\n')
        appimage.chmod(0o755)
        self.app.mkdir()
        (self.app / "tags.sqlite").write_text("meine Tags")
        self.run_script(SCRIPTS / "install.sh", "--appimage", str(appimage))
        self.assertEqual(os.listdir(self.app), ["tags.sqlite"])
        self.assertIn(f"Exec={self.launcher} %U", self.desktop.read_text())
        self.assertTrue((self.data / "icons/hicolor/scalable/apps/d6explorer.svg").is_file())
        started = subprocess.run([str(self.launcher), "a b"], env=self.env, capture_output=True, text=True)
        self.assertEqual(started.stdout, "gestartet a b\n", started.stderr)
        self.run_script(SCRIPTS / "uninstall.sh")
        self.assertFalse(self.launcher.exists() or self.desktop.exists())
        self.assertTrue(appimage.is_file())
        self.assertEqual((self.app / "tags.sqlite").read_text(), "meine Tags")
        self.run_script(SCRIPTS / "install.sh", "--appimage", str(appimage))
        appimage.rename(appimage.with_name("verschoben"))
        missing = subprocess.run([str(self.launcher)], env=self.env, capture_output=True, text=True)
        self.assertEqual(missing.returncode, 1)
        self.assertIn("AppImage nicht gefunden", missing.stderr)
        refused = self.run_script(SCRIPTS / "install.sh", "--appimage", str(appimage), check=False)
        self.assertEqual(refused.returncode, 2)

    def test_check_deps(self):
        result = self.run_script(SCRIPTS / "check-deps.sh", check=False)
        self.assertIn("PySide6", result.stdout)
        if SYSTEM_PYSIDE and all(shutil.which(p) for p in ("unar", "lsar", "udisksctl", "lsblk", "gio")):
            self.assertEqual(result.returncode, 0, result.stdout)
        # Fehlende Programme: nur eine Hinweiszeile, nichts wird ausgeführt.
        empty = self.tmp / "leer"
        empty.mkdir()
        release = self.tmp / "os-release"
        release.write_text("ID=fedora\n")
        env = dict(self.env, PATH=str(empty), D6X_OS_RELEASE=str(release))
        result = subprocess.run(["/usr/bin/bash", str(SCRIPTS / "check-deps.sh")], env=env, capture_output=True,
                                text=True)
        self.assertEqual(result.returncode, 1)
        lines = [line for line in result.stdout.splitlines() if "sudo dnf install" in line]
        self.assertEqual(len(lines), 1)
        for package in ("7zip", "unar", "udisks2"):
            self.assertIn(package, lines[0])
        self.assertEqual(lines[0].count("unar"), 1)

    def test_sudo_only_in_messages(self):
        for script in SCRIPTS.glob("*.sh"):
            text = script.read_text()
            self.assertIn("set -euo pipefail", text, script.name)
            for line in text.splitlines():
                if re.search(r"\b(sudo|pkexec)\b", line):
                    self.assertRegex(line.strip(), r'^(echo|printf) ', f"{script.name}: {line}")
            self.assertIsNone(re.search(r"git push|pip install", text), script.name)
        self.assertIsNotNone(shutil.which("bash"))


if __name__ == "__main__":
    unittest.main()

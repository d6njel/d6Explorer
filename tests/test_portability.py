"""Läuft auf verschiedenen Distributionen und aus der AppImage: Umgebung, Hinweise, Terminal, Icons."""
import os
import unittest
from unittest import mock

from tests.base import SafeTestCase

from d6explorer.core import mime
from d6explorer.ui import icons
from d6explorer.util import helpers, proc


class HostEnvTest(SafeTestCase):
    def test_unchanged_without_appimage(self):
        env = {"PATH": "/usr/bin", "PYTHONPATH": "/x", "APPDIR": "/fremd"}
        self.assertEqual(proc.host_env(env), env)

    def test_restores_and_removes(self):
        env = {"PATH": "/usr/bin", "D6X_APPIMAGE": "1", "APPDIR": "/tmp/m", "APPIMAGE": "/a.AppImage",
               "ARGV0": "a", "OWD": "/", "D6X_HOST_SAVED": " LD_LIBRARY_PATH QT_PLUGIN_PATH PYTHONHOME",
               "D6X_HOST_LD_LIBRARY_PATH": "/opt/lib", "D6X_HOST_QT_PLUGIN_PATH": "",
               "PYTHONHOME": "/tmp/m/usr/python"}
        self.assertEqual(proc.host_env(env), {"PATH": "/usr/bin", "LD_LIBRARY_PATH": "/opt/lib",
                                              "QT_PLUGIN_PATH": ""})
        self.assertEqual(proc.c_env(env)["LC_ALL"], "C.UTF-8")
        self.assertNotIn("APPDIR", proc.c_env(env))

    def test_spawned_program_gets_host_environment(self):
        from tests.base import wait_until

        out = self.tmp / "umgebung"
        with mock.patch.dict(os.environ, {"D6X_APPIMAGE": "1", "APPDIR": "/tmp/m"}):
            self.assertTrue(proc.spawn_detached("/bin/sh", ["-c", 'echo "x${APPDIR}x$PWD" > umgebung'],
                                                str(self.tmp)))
        self.assertTrue(wait_until(lambda: out.exists() and out.read_text().endswith("\n")))
        self.assertEqual(out.read_text(), f"xx{self.tmp}\n")


class HelpersTest(SafeTestCase):
    def release(self, text):
        path = self.tmp / "os-release"
        path.write_text(text)
        return str(path)

    def test_hint_per_family(self):
        for text, expected in (
                ('ID=debian\n', "sudo apt install 7zip"),
                ('ID=linuxmint\nID_LIKE="ubuntu debian"\nUBUNTU_CODENAME=jammy\n', "sudo apt install p7zip-full"),
                ('ID=nobara\nID_LIKE="fedora"\n', "sudo dnf install 7zip"),
                ('ID=endeavouros\nID_LIKE=arch\n', "sudo pacman -S 7zip"),
                ('ID="opensuse-tumbleweed"\nID_LIKE="opensuse suse"\n', "sudo zypper install 7zip")):
            self.assertEqual(helpers.install_hint("7z", self.release(text)),
                             f"7-Zip fehlt. Installieren mit: {expected}", text)
        arch = self.release("ID=arch\n")
        self.assertIn("pacman -S unarchiver", helpers.install_hint("lsar", arch))
        self.assertIn("Verbinden nicht möglich", helpers.missing_message("gio", "Verbinden", arch))

    def test_unknown_distribution(self):
        hint = helpers.install_hint("unar", self.release("ID=etwas\n"))
        self.assertIn("„unar“", hint)
        self.assertNotIn("sudo", hint)

    def test_check_deps_names_match(self):
        import subprocess

        from tests.base import ROOT

        empty = self.tmp / "leer"
        empty.mkdir()
        for identifier in ("debian", "fedora", "arch", "opensuse-leap"):
            release = self.release(f"ID={identifier}\n")
            result = subprocess.run(["/usr/bin/bash", str(ROOT / "scripts" / "check-deps.sh"), "--appimage"],
                                    env={"PATH": str(empty), "D6X_OS_RELEASE": release},
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            line = next(l.strip() for l in result.stdout.splitlines() if l.strip().startswith("sudo "))
            for program in ("7z", "unar", "gio", "ffmpeg", "smbclient", "avahi-browse"):
                self.assertIn(helpers.package_for(program, release), line.split(), identifier)


class TerminalTest(SafeTestCase):
    def commands(self, installed, desktop):
        with mock.patch.object(mime.proc, "which", lambda name: name if name in installed else None):
            return mime.terminal_commands("/o r", desktop)

    def test_order_follows_desktop(self):
        installed = {"konsole", "gnome-terminal", "xterm"}
        self.assertEqual(self.commands(installed, "KDE")[0], ["konsole", "--workdir", "/o r"])
        self.assertEqual(self.commands(installed, "ubuntu:GNOME")[0],
                         ["gnome-terminal", "--working-directory=/o r"])
        self.assertEqual(self.commands({"xterm", "foot"}, "")[0], ["foot", "-D", "/o r"])
        self.assertEqual(self.commands(set(), "KDE"), [])

    def test_nothing_found(self):
        with mock.patch.object(mime.proc, "which", return_value=None):
            self.assertFalse(mime.open_terminal(str(self.tmp)))


class IconThemeTest(SafeTestCase):
    def setUp(self):
        super().setUp()
        from PySide6.QtGui import QIcon

        self.qicon = QIcon
        paths, name = QIcon.themeSearchPaths(), QIcon.themeName()
        self.addCleanup(lambda: (QIcon.setThemeSearchPaths(paths), QIcon.setThemeName(name)))
        self.addCleanup(setattr, icons, "_fallback_set", icons._fallback_set)
        icons._fallback_set = ""
        self.share = self.tmp / "share"
        self.theme("leer")
        QIcon.setThemeSearchPaths([str(self.share / "icons")])
        for patch in (mock.patch.dict(os.environ, {"XDG_DATA_DIRS": str(self.share), "APPDIR": str(self.tmp)}),
                      mock.patch.object(icons, "_system_theme_candidates", lambda: iter(["leer"]))):
            patch.start()
            self.addCleanup(patch.stop)

    def theme(self, name, base=None):
        folder = (base or self.share) / "icons" / name
        folder.mkdir(parents=True)
        (folder / "index.theme").write_text(f"[Icon Theme]\nName={name}\nDirectories=\n")

    def test_without_breeze(self):
        self.assertEqual(icons.init_theme(), "")
        self.assertEqual(self.qicon.themeName(), "hicolor")
        icons.set_theme("breeze-dark", "")
        self.assertEqual(self.qicon.themeName(), "hicolor")

    def test_bundled_breeze_comes_last(self):
        self.theme("breeze", self.tmp / "usr" / "share")
        self.assertEqual(icons.init_theme(), "")
        self.assertEqual(self.qicon.themeName(), "breeze")
        self.assertEqual(self.qicon.themeSearchPaths()[-1], str(self.tmp / "usr" / "share" / "icons"))
        self.assertEqual(icons.init_theme(), "")  # zweiter Aufruf beim Start


if __name__ == "__main__":
    unittest.main()

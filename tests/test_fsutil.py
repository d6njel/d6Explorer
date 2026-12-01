import os
import time
import unittest

from tests.base import SafeTestCase

from d6explorer.util import fsutil


class FsUtilTest(SafeTestCase):
    def test_is_subpath(self):
        self.make_tree({"a": {"b": {}, "bc": {}}, "aussen": {}})
        a = self.tmp / "a"
        self.assertTrue(fsutil.is_subpath(a / "b", a))
        self.assertTrue(fsutil.is_subpath(a, a))
        self.assertFalse(fsutil.is_subpath(a / "bc", a / "b"))
        os.symlink(self.tmp / "aussen", a / "raus")
        self.assertFalse(fsutil.is_subpath(a / "raus", a))
        os.symlink(a, self.tmp / "aussen" / "rein")
        self.assertTrue(fsutil.is_subpath(self.tmp / "aussen" / "rein" / "b", a))

    def test_unique_name(self):
        self.make_tree({"Bericht.pdf": "", "x.tar.gz": "", "Ordner": {}})
        self.assertEqual(fsutil.unique_name(self.tmp, "Bericht.pdf"), "Bericht (Kopie).pdf")
        (self.tmp / "Bericht (Kopie).pdf").touch()
        self.assertEqual(fsutil.unique_name(self.tmp, "Bericht.pdf"), "Bericht (Kopie 2).pdf")
        self.assertEqual(fsutil.unique_name(self.tmp, "Bericht (Kopie).pdf"), "Bericht (Kopie 2).pdf")
        self.assertEqual(fsutil.unique_name(self.tmp, "x.tar.gz"), "x (Kopie).tar.gz")
        self.assertEqual(fsutil.unique_name(self.tmp, "Ordner", "number"), "Ordner (2)")
        self.assertEqual(fsutil.unique_name(self.tmp, "neu", "number"), "neu")
        long_name = "ü" * 127 + ".txt"
        (self.tmp / "kurz").touch()
        self.assertLessEqual(len(fsutil.unique_name(self.tmp, long_name).encode()), 255)

    def test_rename_noreplace(self):
        self.make_tree({"quelle": "neu", "ziel": "alt"})
        with self.assertRaises(FileExistsError):
            fsutil.rename_noreplace(self.tmp / "quelle", self.tmp / "ziel")
        self.assertEqual(self.read(self.tmp / "ziel"), "alt")
        self.assertEqual(self.read(self.tmp / "quelle"), "neu")
        fsutil.rename_noreplace(self.tmp / "quelle", self.tmp / "frei")
        self.assertEqual(self.read(self.tmp / "frei"), "neu")

    def test_valid_filename(self):
        for bad in ("", ".", "..", "a/b", "a\0b", "x" * 256):
            self.assertIsNotNone(fsutil.valid_filename(bad, "btrfs"), bad)
        self.assertIsNone(fsutil.valid_filename("a:b?", "btrfs"))
        for bad in ("a:b", "was?", "punkt.", "leer "):
            self.assertIsNotNone(fsutil.valid_filename(bad, "vfat"), bad)

    def test_birth_time(self):
        (self.tmp / "neu").write_text("x")
        os.utime(self.tmp / "neu", (1000, 1000))
        born = fsutil.birth_time(self.tmp / "neu")
        if born:  # tmpfs und btrfs liefern eine Erstellzeit, manche Dateisysteme nicht
            self.assertLess(abs(born - time.time()), 60)
        self.assertEqual(fsutil.birth_time(self.tmp / "fehlt"), 0.0)

    def test_mounts(self):
        text = ("36 35 98:0 / /mnt/mit\\040leer rw,noatime shared:1 - ext4 /dev/sda1 rw\n"
                "37 35 0:30 /@home /home rw - btrfs /dev/nvme0n1p3 rw,subvol=/@home\n")
        parsed = fsutil.parse_mountinfo(text)
        self.assertEqual(parsed[0].mountpoint, "/mnt/mit leer")
        self.assertEqual(parsed[1].root, "/@home")
        self.assertEqual(parsed[1].fstype, "btrfs")
        vol, rel = fsutil.volume_key(self.tmp / "datei")
        self.assertTrue(vol)
        self.assertTrue(rel.endswith("datei"))
        self.assertFalse(fsutil.is_network_fs(self.tmp))
        self.assertTrue(fsutil.is_network_fs(f"/run/user/{os.getuid()}/gvfs/smb-share"))


if __name__ == "__main__":
    unittest.main()

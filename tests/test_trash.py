import os
import unittest
from pathlib import Path
from unittest import mock

from tests.base import SafeTestCase
from tests.test_fileops import run

from d6explorer import paths
from d6explorer.core import trash
from d6explorer.core.fileops import DeleteJob, EmptyTrashJob, RestoreJob, TrashJob
from d6explorer.util import fsutil


class TrashTest(SafeTestCase):
    def setUp(self):
        super().setUp()
        trash.empty_all()
        self.addCleanup(trash.empty_all)

    def test_trashinfo_format(self):
        path = self.tmp / "Über 100% leer.txt"
        path.write_text("x")
        item = trash.trash(path)
        self.assertFalse(path.exists())
        lines = Path(item.info_path).read_text(encoding="ascii").splitlines()
        self.assertEqual(lines[0], "[Trash Info]")
        self.assertIn("%C3%9Cber%20100%25%20leer.txt", lines[1])
        self.assertTrue(lines[1].startswith("Path=/"))
        self.assertRegex(lines[2], r"^DeletionDate=\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$")
        self.assertEqual(trash.list_items()[0].orig_path, str(path))

    def test_name_collision_and_restore(self):
        path = self.tmp / "a"
        path.write_text("eins")
        first = trash.trash(path)
        path.write_text("zwei")
        second = trash.trash(path)
        self.assertEqual((first.name, second.name), ("a", "a.2"))
        self.assertEqual(trash.restore(first), str(path))
        self.assertEqual(self.read(path), "eins")
        self.assertFalse(os.path.exists(first.info_path))
        # Konflikt: ohne Resolver bleibt alles, wie es ist.
        self.assertIsNone(trash.restore(second))
        self.assertEqual(self.read(path), "eins")
        target = trash.restore(second, lambda _item, _target: "keep_both")
        self.assertEqual(os.path.basename(target), "a (2)")
        self.assertEqual(self.read(target), "zwei")

    def test_restore_recreates_parent_and_replace(self):
        self.make_tree({"o": {"f": "alt"}})
        item = trash.trash(self.tmp / "o" / "f")
        os.rmdir(self.tmp / "o")
        self.assertTrue(run(RestoreJob([item])).ok)
        self.assertEqual(self.read(self.tmp / "o" / "f"), "alt")
        item = trash.trash(self.tmp / "o" / "f")
        (self.tmp / "o" / "f").write_text("neu")
        run(RestoreJob([item]), conflict="replace")
        self.assertEqual(self.read(self.tmp / "o" / "f"), "alt")

    def test_delete_forever_and_empty(self):
        self.make_tree({"d": {"x": "1"}, "e": "2", "ziel": {"bleibt": "b"}})
        os.symlink(self.tmp / "ziel", self.tmp / "d" / "link")
        folder = trash.trash(self.tmp / "d")
        trash.trash(self.tmp / "e")
        self.assertFalse(trash.is_empty())
        trash.delete_forever(folder)
        self.assertEqual(len(trash.list_items()), 1)
        self.assertEqual(self.read(self.tmp / "ziel" / "bleibt"), "b")
        self.assertTrue(run(EmptyTrashJob()).ok)
        self.assertTrue(trash.is_empty())

    def test_broken_info_tolerated(self):
        (self.tmp / "k").write_text("x")
        item = trash.trash(self.tmp / "k")
        with open(item.info_path, "w") as handle:
            handle.write("Unsinn")
        listed = trash.list_items()[0]
        self.assertEqual(listed.orig_path, "")
        with self.assertRaises(OSError):
            trash.restore(listed)

    def test_delete_job_removes_info(self):
        (self.tmp / "z").write_text("x")
        item = trash.trash(self.tmp / "z")
        self.assertTrue(run(DeleteJob([item.file_path])).ok)
        self.assertFalse(os.path.exists(item.info_path))

    def _second_mount(self):
        """Simuliert ein zweites Laufwerk unter <tmp>/stick."""
        stick = str(self.tmp / "stick")
        real = fsutil.mount_of

        def fake(path):
            if os.fspath(path).startswith(stick):
                return fsutil.MountInfo(stick, "ext4", "/dev/fake1", "8:1")
            return real(path)

        return stick, mock.patch.object(fsutil, "mount_of", fake)

    def test_device_trash(self):
        self.make_tree({"stick": {"Fotos": {"bild.jpg": "j"}}})
        stick, patch = self._second_mount()
        with patch:
            item = trash.trash(os.path.join(stick, "Fotos", "bild.jpg"))
            self.assertEqual(item.trash_root, os.path.join(stick, f".Trash-{os.getuid()}"))
            self.assertIn("Path=Fotos/bild.jpg", self.read(item.info_path))
            listed = trash.list_items([item.trash_root])[0]
            self.assertEqual(listed.orig_path, os.path.join(stick, "Fotos", "bild.jpg"))
            self.assertEqual(os.stat(item.trash_root).st_mode & 0o777, 0o700)

    def test_shared_trash_needs_sticky_bit(self):
        self.make_tree({"stick": {".Trash": {}, "f": "x", "g": "y"}})
        stick, patch = self._second_mount()
        with patch:
            first = trash.trash(os.path.join(stick, "f"))
            self.assertTrue(first.trash_root.endswith(f".Trash-{os.getuid()}"))
            os.chmod(os.path.join(stick, ".Trash"), 0o1777)
            second = trash.trash(os.path.join(stick, "g"))
            self.assertEqual(second.trash_root, os.path.join(stick, ".Trash", str(os.getuid())))

    def test_network_has_no_trash_and_job_asks(self):
        (self.tmp / "n").write_text("x")
        with mock.patch.object(fsutil, "is_network_fs", return_value=True):
            with self.assertRaises(trash.TrashUnavailable):
                trash.trash(self.tmp / "n")
            run(TrashJob([str(self.tmp / "n")]), confirm=False)
            self.assertTrue((self.tmp / "n").exists())
            job = TrashJob([str(self.tmp / "n")])
            run(job, confirm=True)
        self.assertFalse((self.tmp / "n").exists())
        self.assertIn("Kein Papierkorb", job.resolver.questions[0].data["text"])

    def test_trash_folder_itself_refused(self):
        (self.tmp / "x").write_text("x")
        item = trash.trash(self.tmp / "x")
        with self.assertRaises(trash.TrashUnavailable):
            trash.trash(item.file_path)
        with self.assertRaises(trash.TrashUnavailable):
            trash.trash(paths.xdg_data_home())

    def test_real_system_trash_is_never_listed(self):
        for root in trash.trash_roots():
            self.assertTrue(root.startswith(os.path.realpath(os.environ["D6X_TEST_ROOT"])) or
                            root.startswith(os.environ["D6X_TEST_ROOT"]), root)


if __name__ == "__main__":
    unittest.main()

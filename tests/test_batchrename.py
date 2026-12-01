import errno
import os
import unittest
from unittest import mock

from tests.base import SafeTestCase
from tests.test_fileops import run

from d6explorer.core.batchrename import BatchRenameJob, Rules, plan, rename_two_phase
from d6explorer.core.fileops import UndoJob
from d6explorer.util import fsutil


class BatchRenameTest(SafeTestCase):
    def setUp(self):
        super().setUp()
        self.make_tree({"urlaub": {"IMG_1.JPG": "1", "IMG_2.JPG": "2", "notiz.tar.gz": "3"}})
        self.dir = self.tmp / "urlaub"
        self.files = [str(self.dir / n) for n in ("IMG_1.JPG", "IMG_2.JPG")]

    def names(self, rules, files=None):
        return [name for _p, name, _e in plan(files or self.files, rules)]

    def test_pattern_and_numbering(self):
        self.assertEqual(self.names(Rules(pattern="{ordner}_{n:03}", start=5, step=5)),
                         ["urlaub_005.JPG", "urlaub_010.JPG"])
        os.utime(self.files[0], (86400 * 400, 86400 * 400))
        self.assertEqual(self.names(Rules(pattern="{datum:%Y}-{name}"), self.files[:1]), ["1971-IMG_1.JPG"])
        self.assertEqual(self.names(Rules(pattern="x{n}", keep_extension=False), self.files[:1]), ["x1"])
        self.assertEqual(self.names(Rules(pattern="x.{ext}", keep_extension=False), self.files[:1]), ["x.JPG"])

    def test_replace_regex_case_affixes(self):
        self.assertEqual(self.names(Rules(search="img", replace="Bild")), ["Bild_1.JPG", "Bild_2.JPG"])
        self.assertEqual(self.names(Rules(search="img", replace="x", case_sensitive=True)),
                         ["IMG_1.JPG", "IMG_2.JPG"])
        self.assertEqual(self.names(Rules(search=r"IMG_(\d)", replace=r"\1-foto", regex=True)),
                         ["1-foto.JPG", "2-foto.JPG"])
        self.assertEqual(self.names(Rules(case="lower", prefix="a_", suffix="_z"), self.files[:1]),
                         ["a_img_1_z.JPG"])
        self.assertEqual(self.names(Rules(prefix="alt-"), [str(self.dir / "notiz.tar.gz")]), ["alt-notiz.tar.gz"])

    def test_errors(self):
        errors = [e for _p, _n, e in plan(self.files, Rules(pattern="gleich"))]
        self.assertEqual(errors, ["Name wird mehrfach vergeben"] * 2)
        self.assertEqual(plan(self.files[:1], Rules(pattern="IMG_2"))[0][2], "Existiert bereits")
        self.assertIn("Regel ungültig", plan(self.files[:1], Rules(search="(", regex=True))[0][2])
        self.assertIn("leer", plan(self.files[:1], Rules(search=".*", regex=True, keep_extension=False))[0][2])
        self.assertIsNotNone(plan(self.files[:1], Rules(suffix="/x"))[0][2])
        result = run(BatchRenameJob(plan(self.files, Rules(pattern="gleich"))))
        self.assertFalse(result.ok)
        self.assertTrue(os.path.exists(self.files[0]))

    def test_swap(self):
        entries = [(self.files[0], "IMG_2.JPG", None), (self.files[1], "IMG_1.JPG", None)]
        result = run(BatchRenameJob(entries))
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(self.read(self.dir / "IMG_1.JPG"), "2")
        self.assertEqual(self.read(self.dir / "IMG_2.JPG"), "1")
        undo = run(UndoJob(result.undo))
        self.assertTrue(undo.ok, undo.errors)
        self.assertEqual(self.read(self.dir / "IMG_1.JPG"), "1")

    def test_rollback(self):
        real = fsutil.rename_noreplace

        def failing(src, dst):
            if os.fspath(dst).endswith("zwei"):
                raise OSError(errno.EACCES, "nein")
            return real(src, dst)

        before = sorted(os.listdir(self.dir))
        with mock.patch.object(fsutil, "rename_noreplace", failing):
            with self.assertRaises(OSError):
                rename_two_phase([(self.files[0], str(self.dir / "eins")), (self.files[1], str(self.dir / "zwei"))])
        self.assertEqual(sorted(os.listdir(self.dir)), before)
        self.assertEqual(self.read(self.files[0]), "1")


if __name__ == "__main__":
    unittest.main()

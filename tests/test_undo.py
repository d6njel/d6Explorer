import os
import unittest

from tests.base import SafeTestCase
from tests.test_fileops import run

from d6explorer.core import trash
from d6explorer.core.fileops import CopyJob, CreateFolderJob, MoveJob, RenameJob, TrashJob
from d6explorer.core.undo import UndoStack


class UndoTest(SafeTestCase):
    def setUp(self):
        super().setUp()
        trash.empty_all()
        self.addCleanup(trash.empty_all)
        self.make_tree({"q": {"a": "1", "d": {"b": "2"}}, "z": {}})
        self.stack = UndoStack()

    def do(self, job):
        result = run(job)
        self.assertTrue(result.ok, result.errors)
        self.stack.push(result.undo)

    def undo(self):
        job = self.stack.undo()
        return run(job)

    def test_rename_move_trash_create_copy(self):
        q, z = self.tmp / "q", self.tmp / "z"
        self.do(RenameJob(str(q / "a"), "neu"))
        self.do(MoveJob([str(q / "neu"), str(q / "d")], str(z)))
        self.do(TrashJob([str(z / "neu")]))
        self.do(CreateFolderJob(str(z), "Ordner"))
        self.do(CopyJob([str(z / "d")], str(q)))
        self.assertEqual(len(self.stack), 5)
        for _ in range(5):
            result = self.undo()
            self.assertTrue(result.ok, result.errors)
        self.assertEqual(sorted(os.listdir(q)), ["a", "d"])
        self.assertEqual(os.listdir(z), [])
        self.assertEqual(self.read(q / "d" / "b"), "2")
        self.assertIsNone(self.stack.undo())

    def test_refused_when_changed(self):
        q = self.tmp / "q"
        self.do(RenameJob(str(q / "a"), "neu"))
        os.utime(q / "neu", (5, 5))
        result = self.undo()
        self.assertIn("Kann nicht rückgängig gemacht werden", result.errors[0])
        self.assertTrue((q / "neu").exists())

    def test_never_overwrites(self):
        q, z = self.tmp / "q", self.tmp / "z"
        self.do(MoveJob([str(q / "a")], str(z)))
        (q / "a").write_text("neuer Inhalt")
        result = self.undo()
        self.assertFalse(result.ok)
        self.assertEqual(self.read(q / "a"), "neuer Inhalt")
        self.assertEqual(self.read(z / "a"), "1")

    def test_undo_copy_goes_to_trash(self):
        self.do(CopyJob([str(self.tmp / "q" / "a")], str(self.tmp / "z")))
        self.assertTrue(self.undo().ok)
        self.assertEqual([i.orig_path for i in trash.list_items()], [str(self.tmp / "z" / "a")])


if __name__ == "__main__":
    unittest.main()

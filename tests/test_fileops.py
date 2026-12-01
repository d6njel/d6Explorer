import errno
import os
import stat
import unittest
from unittest import mock

from tests.base import SafeTestCase

from d6explorer.core import fileops
from d6explorer.core.fileops import (ChmodJob, CopyJob, CreateFileJob, CreateFolderJob, DeleteJob, LinkJob,
                                     MoveJob, RenameJob)
from d6explorer.util import fsutil


class Resolver:
    """Beantwortet Rückfragen nach Vorgabe und merkt sie sich."""

    def __init__(self, conflict=None, error="skip", confirm=True):
        self.conflict, self.error, self.confirm = conflict, error, confirm
        self.questions = []

    def __call__(self, question):
        self.questions.append(question)
        if question.kind == "conflict":
            reply = self.conflict
            if isinstance(reply, list):
                reply = reply.pop(0)
            return reply if isinstance(reply, dict) else {"action": reply or "skip"}
        if question.kind == "error":
            return self.error.pop(0) if isinstance(self.error, list) else self.error
        return self.confirm


def run(job, **answers):
    job.resolver = Resolver(**answers)
    return job.run_sync()


def part_files(root):
    return [name for _c, _d, files in os.walk(root) for name in files if name.startswith(".d6part-")]


def cross_device():
    """Simuliert zwei Laufwerke: jedes Umbenennen aus "quelle" heraus scheitert mit EXDEV."""
    real = fsutil.rename_noreplace

    def fake(src, dst):
        if "/quelle/" in os.fspath(src) and "/ziel/" in os.fspath(dst) and ".d6part-" not in os.fspath(src):
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return real(src, dst)

    return mock.patch.object(fsutil, "rename_noreplace", fake)


class CopyTest(SafeTestCase):
    def setUp(self):
        super().setUp()
        self.make_tree({"quelle": {"a.txt": "neu", "ordner": {"b.txt": "bbb", "tief": {"c.txt": "ccc"}}},
                        "ziel": {}})
        self.src, self.dst = self.tmp / "quelle", self.tmp / "ziel"

    def test_copy_tree_with_metadata(self):
        os.utime(self.src / "a.txt", (1_000_000, 1_000_000))
        os.chmod(self.src / "a.txt", 0o640)
        os.utime(self.src / "ordner", (2_000_000, 2_000_000))
        result = run(CopyJob([str(self.src / "a.txt"), str(self.src / "ordner")], str(self.dst)))
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(self.read(self.dst / "a.txt"), "neu")
        self.assertEqual(self.read(self.dst / "ordner" / "tief" / "c.txt"), "ccc")
        info = os.stat(self.dst / "a.txt")
        self.assertEqual((int(info.st_mtime), stat.S_IMODE(info.st_mode)), (1_000_000, 0o640))
        self.assertEqual(int(os.stat(self.dst / "ordner").st_mtime), 2_000_000)
        self.assertEqual(result.undo.kind, "copy")
        self.assertEqual(len(result.undo.items), 2)
        self.assertEqual(part_files(self.dst), [])

    def test_copy_into_same_folder(self):
        result = run(CopyJob([str(self.src / "a.txt")], str(self.src)))
        self.assertTrue(result.ok)
        self.assertEqual(self.read(self.src / "a (Kopie).txt"), "neu")

    def test_conflicts(self):
        (self.dst / "a.txt").write_text("alt")
        run(CopyJob([str(self.src / "a.txt")], str(self.dst)), conflict="skip")
        self.assertEqual(self.read(self.dst / "a.txt"), "alt")
        run(CopyJob([str(self.src / "a.txt")], str(self.dst)), conflict="keep_both")
        self.assertEqual(self.read(self.dst / "a.txt"), "alt")
        self.assertEqual(self.read(self.dst / "a (2).txt"), "neu")
        run(CopyJob([str(self.src / "a.txt")], str(self.dst)), conflict={"action": "keep_both", "name": "x.txt"})
        self.assertEqual(self.read(self.dst / "x.txt"), "neu")
        result = run(CopyJob([str(self.src / "a.txt")], str(self.dst)), conflict="replace")
        self.assertEqual(self.read(self.dst / "a.txt"), "neu")
        self.assertIsNone(result.undo, "Ersetzen ist nicht rückgängig zu machen")

    def test_merge(self):
        self.make_tree({"ordner": {"b.txt": "ALT", "eigene.txt": "bleibt"}}, self.dst)
        job = CopyJob([str(self.src / "ordner")], str(self.dst))
        result = run(job, conflict=["merge", "skip"])
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(self.read(self.dst / "ordner" / "b.txt"), "ALT")
        self.assertEqual(self.read(self.dst / "ordner" / "eigene.txt"), "bleibt")
        self.assertEqual(self.read(self.dst / "ordner" / "tief" / "c.txt"), "ccc")
        self.assertEqual([q.data["kind"] for q in job.resolver.questions], ["dir", "file"])
        self.assertEqual([p for p, _t in result.undo.items], [str(self.dst / "ordner" / "tief")])

    def test_file_folder_conflict_never_replaces(self):
        (self.dst / "a.txt").mkdir()
        (self.dst / "a.txt" / "inhalt").write_text("x")
        run(CopyJob([str(self.src / "a.txt")], str(self.dst)), conflict="replace")
        self.assertEqual(self.read(self.dst / "a.txt" / "inhalt"), "x")

    def test_default_without_answer_is_skip(self):
        (self.dst / "a.txt").write_text("alt")
        job = CopyJob([str(self.src / "a.txt")], str(self.dst))
        job.run_sync()
        self.assertEqual(self.read(self.dst / "a.txt"), "alt")

    def test_into_itself_refused(self):
        folder = self.src / "ordner"
        for job_class in (CopyJob, MoveJob):
            result = run(job_class([str(folder)], str(folder / "tief")))
            self.assertFalse(result.ok)
            self.assertIn("in sich selbst", result.errors[0])
            self.assertEqual(sorted(os.listdir(folder / "tief")), ["c.txt"])

    def test_symlink_copied_as_link(self):
        self.make_tree({"fremd": {"geheim.txt": "g"}})
        os.symlink(self.tmp / "fremd", self.src / "ordner" / "link")
        result = run(CopyJob([str(self.src / "ordner")], str(self.dst)))
        self.assertTrue(result.ok, result.errors)
        copied = self.dst / "ordner" / "link"
        self.assertTrue(os.path.islink(copied))
        self.assertEqual(os.readlink(copied), str(self.tmp / "fremd"))
        self.assertEqual(os.listdir(self.tmp / "fremd"), ["geheim.txt"])

    def test_special_file_skipped(self):
        os.mkfifo(self.src / "ordner" / "pipe")
        result = run(CopyJob([str(self.src / "ordner")], str(self.dst)))
        self.assertIn("Sonderdatei", result.errors[0])
        self.assertFalse(os.path.lexists(self.dst / "ordner" / "pipe"))
        self.assertTrue((self.dst / "ordner" / "b.txt").exists())

    def _abort_after_first_block(self, job):
        original = job._advance

        def advance(amount, label):
            original(amount, label)
            job.cancel()

        job._advance = advance

    def test_cancel_in_large_file(self):
        big = self.src / "gross.bin"
        big.write_bytes(os.urandom(1024) * 64 * 1024)  # 64 MiB
        job = CopyJob([str(big)], str(self.dst))
        self._abort_after_first_block(job)
        with mock.patch.object(fileops, "_try_reflink", return_value=False):
            result = run(job)
        self.assertTrue(result.cancelled)
        self.assertFalse((self.dst / "gross.bin").exists())
        self.assertEqual(part_files(self.dst), [])
        self.assertEqual(big.stat().st_size, 64 * 1024 * 1024)

    def test_replace_is_atomic_on_cancel(self):
        (self.src / "gross.bin").write_bytes(b"n" * (12 * 1024 * 1024))
        (self.dst / "gross.bin").write_text("altbestand")
        job = CopyJob([str(self.src / "gross.bin")], str(self.dst))
        self._abort_after_first_block(job)
        with mock.patch.object(fileops, "_try_reflink", return_value=False):
            result = run(job, conflict="replace")
        self.assertTrue(result.cancelled)
        self.assertEqual(self.read(self.dst / "gross.bin"), "altbestand")
        self.assertEqual(part_files(self.dst), [])

    def test_write_error_leaves_nothing(self):
        def fail(*_args):
            raise OSError(errno.ENOSPC, "No space left on device")

        job = CopyJob([str(self.src / "a.txt")], str(self.dst))
        with mock.patch.object(fileops, "_try_reflink", return_value=False), \
                mock.patch.object(fileops.os, "write", fail):
            result = run(job)
        self.assertIn("Datenträger ist voll", result.errors[0])
        self.assertEqual(os.listdir(self.dst), [])

    def test_retry(self):
        real = fileops.os.write
        calls = []

        def flaky(fd, data):
            if not calls:
                calls.append(1)
                raise OSError(errno.EIO, "kaputt")
            return real(fd, data)

        job = CopyJob([str(self.src / "a.txt")], str(self.dst))
        with mock.patch.object(fileops, "_try_reflink", return_value=False), \
                mock.patch.object(fileops.os, "write", flaky):
            result = run(job, error="retry")
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(self.read(self.dst / "a.txt"), "neu")

    def test_unreadable_folder_skip(self):
        locked = self.src / "ordner" / "tief"
        os.chmod(locked, 0)
        try:
            job = CopyJob([str(self.src / "ordner")], str(self.dst))
            result = run(job, error="skip")
        finally:
            os.chmod(locked, 0o755)
        self.assertEqual([q.kind for q in job.resolver.questions], ["error"])
        self.assertIn("Zugriff verweigert", result.errors[0])
        self.assertEqual(self.read(self.dst / "ordner" / "b.txt"), "bbb")
        self.assertFalse((self.dst / "ordner" / "tief").exists())

    def test_not_enough_space(self):
        fake = os.statvfs_result((4096, 4096, 100, 0, 0, 10, 5, 5, 0, 255))
        job = CopyJob([str(self.src / "a.txt")], str(self.dst))
        with mock.patch.object(fileops.os, "statvfs", return_value=fake):
            result = run(job, confirm=False)
        self.assertTrue(result.cancelled)
        self.assertEqual(os.listdir(self.dst), [])
        self.assertIn("Nicht genug Platz", job.resolver.questions[0].data["text"])

    def test_guard_refuses_outside(self):
        result = run(CopyJob([str(self.src / "a.txt")], "/tmp"))
        self.assertFalse(result.ok)
        self.assertIn("Testschutz", result.errors[0])


class MoveTest(SafeTestCase):
    def setUp(self):
        super().setUp()
        self.make_tree({"quelle": {"a.txt": "aaa", "ordner": {"b.txt": "bbb", "tief": {"c.txt": "ccc"}}},
                        "ziel": {}})
        self.src, self.dst = self.tmp / "quelle", self.tmp / "ziel"

    def test_move(self):
        result = run(MoveJob([str(self.src / "a.txt"), str(self.src / "ordner")], str(self.dst)))
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(os.listdir(self.src), [])
        self.assertEqual(self.read(self.dst / "ordner" / "tief" / "c.txt"), "ccc")
        self.assertEqual(result.undo.kind, "move")

    def test_move_same_folder_is_noop(self):
        result = run(MoveJob([str(self.src / "a.txt")], str(self.src)))
        self.assertTrue(result.ok)
        self.assertEqual(sorted(os.listdir(self.src)), ["a.txt", "ordner"])
        self.assertIsNone(result.undo)

    def test_replace_on_move(self):
        (self.dst / "a.txt").write_text("alt")
        run(MoveJob([str(self.src / "a.txt")], str(self.dst)), conflict="replace")
        self.assertEqual(self.read(self.dst / "a.txt"), "aaa")
        self.assertFalse((self.src / "a.txt").exists())

    def test_merge_keeps_skipped_source(self):
        self.make_tree({"ordner": {"b.txt": "ALT"}}, self.dst)
        result = run(MoveJob([str(self.src / "ordner")], str(self.dst)), conflict=["merge", "skip"])
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(self.read(self.src / "ordner" / "b.txt"), "bbb")
        self.assertEqual(self.read(self.dst / "ordner" / "b.txt"), "ALT")
        self.assertEqual(self.read(self.dst / "ordner" / "tief" / "c.txt"), "ccc")
        self.assertFalse((self.src / "ordner" / "tief").exists())

    def test_cross_device(self):
        with cross_device():
            result = run(MoveJob([str(self.src / "ordner"), str(self.src / "a.txt")], str(self.dst)))
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(os.listdir(self.src), [])
        self.assertEqual(self.read(self.dst / "ordner" / "tief" / "c.txt"), "ccc")
        self.assertEqual(sorted(new for new, _old, _t in result.undo.items),
                         [str(self.dst / "a.txt"), str(self.dst / "ordner")])

    def test_cross_device_error_keeps_source(self):
        real = fileops.FileJob.copy_file

        def failing(job, source, target, replace=False):
            if source.endswith("c.txt"):
                raise OSError(errno.EIO, "Lesefehler")
            return real(job, source, target, replace)

        with cross_device(), mock.patch.object(fileops.FileJob, "copy_file", failing):
            result = run(MoveJob([str(self.src / "ordner")], str(self.dst)), error="skip")
        self.assertFalse(result.ok)
        self.assertEqual(self.read(self.src / "ordner" / "b.txt"), "bbb")
        self.assertEqual(self.read(self.src / "ordner" / "tief" / "c.txt"), "ccc")
        self.assertEqual(os.listdir(self.dst), [], "unfertige Zielkopie muss weg sein")

    def test_cross_device_cancel_keeps_source(self):
        job = MoveJob([str(self.src / "ordner")], str(self.dst))
        real = job.copy_file

        def copy_then_cancel(source, target, replace=False):
            real(source, target, replace)
            job.cancel()

        job.copy_file = copy_then_cancel
        with cross_device():
            result = run(job)
        self.assertTrue(result.cancelled)
        self.assertEqual(os.listdir(self.dst), [])
        self.assertEqual(self.read(self.src / "ordner" / "tief" / "c.txt"), "ccc")

    def test_cross_device_incomplete_copy_keeps_source(self):
        def truncated(job, source, target, replace=False):
            with open(target, "wb") as handle:
                handle.write(b"x")

        with cross_device(), mock.patch.object(fileops.FileJob, "copy_file", truncated):
            result = run(MoveJob([str(self.src / "a.txt")], str(self.dst)))
        self.assertFalse(result.ok)
        self.assertEqual(self.read(self.src / "a.txt"), "aaa")
        self.assertEqual(os.listdir(self.dst), [])


class OtherOperationsTest(SafeTestCase):
    def test_delete_symlink_keeps_target(self):
        self.make_tree({"ziel": {"wichtig.txt": "w"}, "ordner": {}})
        os.symlink(self.tmp / "ziel", self.tmp / "ordner" / "link")
        os.symlink(self.tmp / "ziel", self.tmp / "direkt")
        result = run(DeleteJob([str(self.tmp / "ordner"), str(self.tmp / "direkt")]))
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(self.read(self.tmp / "ziel" / "wichtig.txt"), "w")
        self.assertFalse(os.path.lexists(self.tmp / "direkt"))

    def test_delete_protected(self):
        home = os.environ["HOME"]
        for path in ("/", home, os.path.dirname(home), os.path.join(home, "Dokumente")):
            self.assertIsNotNone(fileops.protected_reason(path), path)
        result = run(DeleteJob([os.path.join(home, "Dokumente")]))
        self.assertFalse(result.ok)
        self.assertTrue(os.path.isdir(os.path.join(home, "Dokumente")))

    def test_create_rename_link(self):
        first = run(CreateFolderJob(str(self.tmp)))
        second = CreateFolderJob(str(self.tmp))
        run(second)
        self.assertTrue(first.ok)
        self.assertEqual(sorted(os.listdir(self.tmp)), ["Neuer Ordner", "Neuer Ordner (2)"])
        (self.tmp / "vorlage").write_text("inhalt")
        run(CreateFileJob(str(self.tmp), "neu.txt", str(self.tmp / "vorlage")))
        self.assertEqual(self.read(self.tmp / "neu.txt"), "inhalt")
        result = run(RenameJob(str(self.tmp / "neu.txt"), "vorlage"))
        self.assertFalse(result.ok)
        self.assertEqual(self.read(self.tmp / "vorlage"), "inhalt")
        self.assertTrue((self.tmp / "neu.txt").exists())
        self.assertFalse(run(RenameJob(str(self.tmp / "neu.txt"), "a/b")).ok)
        self.assertTrue(run(RenameJob(str(self.tmp / "neu.txt"), "ok.txt")).ok)
        run(LinkJob([str(self.tmp / "ok.txt")], str(self.tmp)))
        self.assertTrue(os.path.islink(self.tmp / "Verknüpfung zu ok.txt"))

    def test_chmod(self):
        (self.tmp / "f").write_text("")
        self.assertTrue(run(ChmodJob(str(self.tmp / "f"), 0o700)).ok)
        self.assertEqual(stat.S_IMODE(os.stat(self.tmp / "f").st_mode), 0o700)

    def test_invalid_utf8_name(self):
        name = os.fsdecode(b"kaputt\xff.txt")
        self.make_tree({"q": {name: "x"}, "z": {}})
        result = run(CopyJob([str(self.tmp / "q" / name)], str(self.tmp / "z")))
        self.assertTrue(result.ok, result.errors)
        self.assertEqual(os.listdir(os.fsencode(self.tmp / "z")), [b"kaputt\xff.txt"])


if __name__ == "__main__":
    unittest.main()

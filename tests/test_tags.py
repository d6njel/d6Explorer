import os
import time
import unittest
from unittest import mock

from tests.base import SafeTestCase
from tests.test_fileops import cross_device, run

from d6explorer.core import fileops, trash
from d6explorer.core.fileops import CopyJob, DeleteJob, MoveJob, RenameJob, RestoreJob, TrashJob, UndoJob
from d6explorer.core.tags import FORGET_AFTER, TagStore
from d6explorer.core.undo import UndoRecord
from d6explorer.settings import Settings
from d6explorer.util import fsutil


class FakeIndex:
    def __init__(self):
        self.paths = {}

    def paths_for_inode(self, ino):
        return self.paths.get(ino, [])


class TagsTest(SafeTestCase):
    def setUp(self):
        super().setUp()
        self.settings = Settings(self.tmp / "settings.json")
        self.index = FakeIndex()
        self.store = TagStore(self.tmp / "tags.sqlite", self.settings, self.index)
        fileops.set_hooks(tags=self.store)
        self.addCleanup(fileops.set_hooks)
        self.addCleanup(self.store.close)
        self.make_tree({"w": {"foo": {"a": "1", "u": {"b": "2"}}, "foobar": {"c": "3"}, "einzeln": "x"}, "z": {}})
        self.w, self.z = self.tmp / "w", self.tmp / "z"

    def p(self, *parts):
        return str(self.tmp.joinpath(*parts))

    def tag(self, *parts, color="red"):
        self.store.set_tag([self.p(*parts)], color, True)

    def test_set_clear_counts(self):
        seen = []
        self.store.changed.connect(seen.append)
        self.tag("w", "einzeln", color="blue")
        self.tag("w", "einzeln", color="red")
        self.assertEqual(self.store.tags_for(self.p("w", "einzeln")), ("red", "blue"))
        self.assertEqual(self.store.tags_for_many([self.p("w", "einzeln"), self.p("w", "foo")]),
                         {self.p("w", "einzeln"): ("red", "blue")})
        self.assertEqual(self.store.counts()["red"], 1)
        self.assertEqual(self.store.paths_with("blue"), [self.p("w", "einzeln")])
        self.store.set_tag([self.p("w", "einzeln")], "red", False)
        self.assertEqual(self.store.tags_for(self.p("w", "einzeln")), ("blue",))
        previous = self.store.clear([self.p("w", "einzeln")])
        self.assertEqual(previous, [(self.p("w", "einzeln"), ("blue",))])
        self.assertEqual(self.store.tags_for(self.p("w", "einzeln")), ())
        self.assertTrue(seen)
        run(UndoJob(UndoRecord("tag", previous, "Tags")))
        self.assertEqual(self.store.tags_for(self.p("w", "einzeln")), ("blue",))
        with self.assertRaises(ValueError):
            self.store.set_tag([self.p("w", "einzeln")], "pink", True)
        with self.assertRaises(PermissionError):
            self.store.set_tag(["/etc/hostname"], "red", True)

    def test_rename_moves_subtree_but_not_prefix_neighbour(self):
        for parts in (("w", "foo"), ("w", "foo", "u", "b"), ("w", "foobar", "c"), ("w", "foobar")):
            self.tag(*parts)
        self.assertTrue(run(RenameJob(self.p("w", "foo"), "neu")).ok)
        self.assertEqual(self.store.paths_with("red"),
                         sorted([self.p("w", "neu"), self.p("w", "neu", "u", "b"), self.p("w", "foobar", "c"),
                                 self.p("w", "foobar")]))

    def test_move_and_cross_device_move(self):
        self.tag("w", "foo", "u", "b")
        self.tag("w", "foo")
        run(MoveJob([self.p("w", "foo")], self.p("z")))
        self.assertEqual(self.store.paths_with("red"), [self.p("z", "foo"), self.p("z", "foo", "u", "b")])
        os.rename(self.z / "foo", self.tmp / "quelle_tmp")
        os.mkdir(self.tmp / "quelle")
        os.rename(self.tmp / "quelle_tmp", self.tmp / "quelle" / "foo")
        self.store.on_moved(self.p("z", "foo"), self.p("quelle", "foo"))
        os.mkdir(self.tmp / "ziel")
        with cross_device():
            self.assertTrue(run(MoveJob([self.p("quelle", "foo")], self.p("ziel"))).ok)
        self.assertEqual(self.store.paths_with("red"), [self.p("ziel", "foo"), self.p("ziel", "foo", "u", "b")])

    def test_copy(self):
        self.tag("w", "foo", "a")
        run(CopyJob([self.p("w", "foo")], self.p("z")))
        self.assertEqual(self.store.tags_for(self.p("z", "foo", "a")), ("red",))
        self.assertEqual(self.store.tags_for(self.p("w", "foo", "a")), ("red",))
        self.settings.set("copy_tags_on_copy", False)
        run(CopyJob([self.p("w", "foo", "a")], self.p("z")))
        self.assertEqual(self.store.tags_for(self.p("z", "a")), ())

    def test_trash_restore_delete(self):
        trash.empty_all()
        self.addCleanup(trash.empty_all)
        self.tag("w", "foo", "a")
        job = TrashJob([self.p("w", "foo")])
        result = run(job)
        item = result.undo.items[0]
        self.assertEqual(self.store.paths_with("red"), [os.path.join(item.file_path, "a")])
        run(RestoreJob([item]))
        self.assertEqual(self.store.paths_with("red"), [self.p("w", "foo", "a")])
        run(DeleteJob([self.p("w", "foo")]))
        self.assertEqual(self.store.counts()["red"], 0)

    def test_repair_after_external_rename(self):
        self.tag("w", "einzeln")
        ino = os.lstat(self.p("w", "einzeln")).st_ino
        os.rename(self.w / "einzeln", self.z / "woanders")
        self.assertEqual(self.store.paths_with("red"), [])
        self.assertEqual(self.store.repair(), 0)
        self.assertEqual(self.store.counts()["red"], 1, "Eintrag bleibt zunächst erhalten")
        self.index.paths[ino] = [self.p("z", "woanders")]
        self.assertEqual(self.store.repair(), 1)
        self.assertEqual(self.store.paths_with("red"), [self.p("z", "woanders")])

    def test_repair_forgets_after_30_days(self):
        self.tag("w", "einzeln")
        os.unlink(self.w / "einzeln")
        self.store.repair()
        self.store._write([("UPDATE tags SET missing=?", (time.time() - FORGET_AFTER - 10,))])
        self.store.repair()
        self.assertEqual(self.store.counts()["red"], 0)

    def test_volume_key_stable_across_mountpoints(self):
        def mounted(point):
            info = fsutil.MountInfo(point, "ext4", "/dev/fake9", "8:9")
            return mock.patch.multiple(fsutil, mount_of=lambda _p: info,
                                                _uuid_map=lambda: {"/dev/fake9": "UUID-1"},
                                                mounts=lambda: [info])

        self.make_tree({"stick_a": {"f": "x"}, "stick_b": {"f": "x"}})
        with mounted(self.p("stick_a")):
            self.tag("stick_a", "f")
            first = fsutil.volume_key(self.p("stick_a", "f"))
        with mounted(self.p("stick_b")):
            self.assertEqual(fsutil.volume_key(self.p("stick_b", "f")), first)
            self.assertEqual(self.store.paths_with("red"), [self.p("stick_b", "f")])

    def test_remove_color_xattr_and_surrogates(self):
        name = os.fsdecode(b"x\xff")
        self.make_tree({name: "x"}, self.w)
        self.tag("w", name)
        self.assertEqual(self.store.paths_with("red"), [self.p("w", name)])
        self.settings.set("tags_xattr_mirror", True)
        self.tag("w", "einzeln", color="green")
        try:
            self.assertEqual(os.getxattr(self.p("w", "einzeln"), "user.xdg.tags"), "Grün".encode())
        except OSError:
            pass  # tmpfs ohne user-Attribute
        self.store.remove_color("red")
        self.assertEqual(self.store.counts()["red"], 0)
        self.assertEqual(self.store.counts()["green"], 1)


if __name__ == "__main__":
    unittest.main()

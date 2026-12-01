import os
import tempfile
import unittest

from d6explorer.core import foldersizes


class TreeSizeTest(unittest.TestCase):
    def test_recursive_without_following_links(self):
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as outside:
            os.makedirs(os.path.join(root, "a", "b"))
            for path, size in ((("a", "x"), 100), (("a", "b", "y"), 50)):
                with open(os.path.join(root, *path), "wb") as handle:
                    handle.write(b"x" * size)
            with open(os.path.join(outside, "gross"), "wb") as handle:
                handle.write(b"x" * 5000)
            os.symlink(outside, os.path.join(root, "link"))
            size, complete = foldersizes.tree_size(root)
            self.assertTrue(complete)
            # Die Verknüpfung zählt nur mit ihrer eigenen Länge.
            self.assertEqual(size, 150 + os.lstat(os.path.join(root, "link")).st_size)

    def test_missing_folder_is_incomplete(self):
        self.assertEqual(foldersizes.tree_size("/gibt/es/nicht"), (0, False))

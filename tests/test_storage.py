import os
import threading
import unittest
from unittest import mock

from tests.base import SafeTestCase

from d6explorer.core import storage


class StorageTest(SafeTestCase):
    def test_exact_text_from_statvfs(self):
        total, free = 512_000_000_000 // 4000, (512_000_000_000 - 214_500_000_000) // 4000
        fake = os.statvfs_result((4000, 4000, total, free, free, 0, 0, 0, 0, 255))
        with mock.patch.object(storage.os, "statvfs", return_value=fake):
            info = storage.describe(str(self.tmp))
        self.assertEqual(info["text"], "214,5 GB von 512,0 GB belegt (41,9 %)")
        self.assertAlmostEqual(info["fraction"], 0.419, places=3)
        self.assertIn("Mountpunkt", info["tooltip"])

    def test_timeout_and_error(self):
        release, ended = threading.Event(), threading.Event()

        def hanging(_path):
            release.wait(5)
            ended.set()
            raise OSError("Netzwerk weg")

        with mock.patch.object(storage.os, "statvfs", hanging):
            self.assertIsNone(storage.usage_for(str(self.tmp), timeout=0.05))
            release.set()
            self.assertTrue(ended.wait(5))
        self.assertIsNone(storage.usage_for(str(self.tmp / "fehlt")))
        self.assertEqual(storage.describe(str(self.tmp / "fehlt"))["text"], "Speicherbelegung nicht verfügbar")


if __name__ == "__main__":
    unittest.main()

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from d6explorer.core import thumbnails


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg fehlt")
class VideoThumbnailTest(unittest.TestCase):
    def test_short_and_long_video_and_broken_file(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder) / "cache"
            for name, seconds in (("kurz.mp4", 1), ("lang: mit Zeichen.mkv", 8)):
                path = os.path.join(folder, name)
                made = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                                       f"testsrc=size=640x360:rate=10:duration={seconds}", path],
                                      capture_output=True, text=True)
                if made.returncode != 0:
                    if "encoder" in made.stderr.lower():
                        self.skipTest("ffmpeg dieser Distribution kann kein MP4 erzeugen (z. B. openSUSE Leap)")
                    self.fail(made.stderr)
                image = thumbnails.load_thumbnail(path, os.path.getmtime(path), 128, cache)
                self.assertFalse(image.isNull(), name)
                self.assertEqual((image.width(), image.height()), (128, 72), name)
            broken = os.path.join(folder, "kaputt.mp4")
            Path(broken).write_bytes(b"kein Video")
            self.assertTrue(thumbnails.load_thumbnail(broken, 0, 128, cache).isNull())

"""Violation clips and the live feed keep the camera's own size (2K on the Tapo C310) at near-lossless quality.
Run from the detector folder:  python -m pytest tests"""
import glob
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from detector.config import Config  # noqa: E402
from detector.clips import ClipRecorder  # noqa: E402
from detector.livestream import LiveStream  # noqa: E402


class Settings(unittest.TestCase):
    def test_full_size_and_near_lossless_by_default(self):
        c = Config()
        self.assertEqual((c.clip_width, c.live_width), (0, 0))          # 0 = the camera's own size
        self.assertEqual((c.clip_crf, c.live_crf, c.clip_jpeg_quality), (20, 22, 95))


class ClipSize(unittest.TestCase):
    def test_the_frames_keep_the_cameras_size(self):
        rec = ClipRecorder(width=0, quality=95)
        if not rec.ready:
            self.skipTest("no ffmpeg")
        import cv2
        rec.add(np.full((1296, 2304, 3), 120, np.uint8), 1000.0)
        jpeg = rec._frames[-1][1]
        img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(img.shape[:2], (1296, 2304))

    def test_a_width_still_scales_down(self):
        rec = ClipRecorder(width=1280)
        if not rec.ready:
            self.skipTest("no ffmpeg")
        import cv2
        rec.add(np.full((1296, 2304, 3), 120, np.uint8), 1000.0)
        img = cv2.imdecode(np.frombuffer(rec._frames[-1][1], np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(img.shape[:2], (720, 1280))


class LiveSize(unittest.TestCase):
    def test_the_live_feed_takes_the_cameras_size(self):
        exe = shutil.which("ffmpeg")
        if not exe:
            self.skipTest("no ffmpeg")
        folder = tempfile.mkdtemp()
        ls = LiveStream(folder=folder, fps=12, size=None, exe=exe, crf=22)
        self.assertIsNone(ls.size)
        ls.start()
        end = time.monotonic() + 7
        while time.monotonic() < end:
            ls.add_frame(np.full((1296, 2304, 3), 180, np.uint8))
            time.sleep(0.2)
        ls.stop()
        self.assertEqual(ls.size, (2304, 1296))
        segs = sorted(glob.glob(os.path.join(folder, "seg_*.ts")))
        self.assertTrue(segs)
        probe = shutil.which("ffprobe")
        if probe:
            out = subprocess.run([probe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                                  "-of", "csv=p=0", segs[-1]], capture_output=True, text=True).stdout.strip()
            self.assertEqual(out.split()[0], "2304,1296")


if __name__ == "__main__":
    unittest.main()

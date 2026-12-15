"""All in One: the wide camera's picture shows every vehicle, its speed and its plate, whichever camera read the
plate, as when one camera did everything. It is what a violation's recording and photo show, and what the
website's Live Feed shows when All in One is chosen (it crops the side-by-side picture to this camera)."""
import os
import sys
import unittest
from types import SimpleNamespace

import numpy as np

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from detector import stamp                                  # noqa: E402
from detector.plates.reader import PlateReader, follow       # noqa: E402
from tests.test_plates import FakeDetector, FakeOcr, sharp_image   # noqa: E402


def changed_rows_cols(before, after):
    diff = np.any(before != after, axis=2)
    ys, xs = np.nonzero(diff)
    return diff, ys, xs


class PlateBoxFollowsTheVehicle(unittest.TestCase):
    """A sure plate is not read again: its box was left where it was last read while the vehicle drove on."""

    def test_follow_moves_and_scales_with_the_vehicle(self):
        then, now = (100, 100, 300, 300), (400, 150, 800, 550)          # moved, and twice as large (closer)
        self.assertEqual(follow((150, 250, 250, 280), then, now), (500, 450, 700, 510))
        self.assertEqual(follow((150, 250, 250, 280), then, None), (150, 250, 250, 280))
        self.assertIsNone(follow(None, then, now))
        self.assertEqual(follow((1, 2, 3, 4), (5, 5, 5, 9), now), (1, 2, 3, 4))      # a box with no width: as it was

    def test_a_settled_plate_keeps_its_place_on_the_vehicle(self):
        r = PlateReader(FakeDetector(), FakeOcr([("ABC1234", 0.97)]), every_n_frames=1)
        box = (200, 100, 600, 500)
        for _ in range(12):
            r.observe(1, sharp_image(), box)
        self.assertTrue(r.settled(1))                                    # no longer read
        first = r.visible(1, box)[0]
        moved = (900, 160, 1300, 560)                                    # the vehicle drove 700 px on
        r.observe(1, sharp_image(), moved)                               # (not read again)
        now = r.visible(1, moved)[0]
        self.assertEqual((now[0] - first[0], now[1] - first[1]), (700, 60))
        self.assertEqual(r.visible(1)[0], first)                         # without where it is: as before


class PlateOnTheSpeedCamera(unittest.TestCase):
    def test_a_plate_read_by_the_plate_camera_is_shown_under_its_vehicle(self):
        img = np.full((1296, 2304, 3), 60, np.uint8)
        out = img.copy()
        stamp.plate_under(out, (800, 400, 1300, 800), "ABC1234", 0.93)
        _, ys, xs = changed_rows_cols(img, out)
        self.assertGreater(ys.min(), 800)                                # under the vehicle
        self.assertLess(ys.max(), 800 + 120)
        self.assertGreaterEqual(xs.min(), 800)                           # lined up with its left edge
        yellow = out[ys.min():ys.max() + 1, xs.min():xs.max() + 1].reshape(-1, 3)
        self.assertTrue(((yellow[:, 2] > 230) & (yellow[:, 1] > 190) & (yellow[:, 0] < 60)).any())

    def test_at_the_bottom_of_the_picture_it_goes_inside_the_vehicle(self):
        img = np.full((720, 1280, 3), 60, np.uint8)
        out = img.copy()
        stamp.plate_under(out, (1100, 400, 1280, 720), "ABC1234", 0.93)
        _, ys, xs = changed_rows_cols(img, out)
        self.assertLess(ys.max(), 720)
        self.assertGreater(ys.min(), 400)
        self.assertLessEqual(xs.max(), 1279)                             # kept inside the picture

    def _drawn(self, visible):
        import run_detector
        track = SimpleNamespace(track_id=7, box=(800, 400, 1300, 800), name="car")
        calls = []
        plates = SimpleNamespace(visible=lambda tid, now_box=None: (calls.append(now_box), visible)[1],
                                 min_vehicle_width=120)
        estimator = SimpleNamespace(live_speed=lambda tid: 34.0)
        pipeline = SimpleNamespace(plates=plates, last_tracks=[track], measured={}, estimator=estimator,
                                   flag_above_kmh=20.0, show_raw=False, plates_on_main=True)
        img = np.full((1296, 2304, 3), 60, np.uint8)
        return img, run_detector.draw_preview(img, pipeline, None), calls

    def test_the_live_picture_shows_every_plate_whichever_camera_read_it(self):
        img, out, calls = self._drawn((None, "ABC1234", 0.93))           # read only by the plate camera
        self.assertEqual(calls, [(800, 400, 1300, 800)])                 # asked where the vehicle is now
        self.assertTrue(np.any(out[805:900, 800:1200] != img[805:900, 800:1200]))      # the plate under it
        img, out, _ = self._drawn(((950, 700, 1150, 760), "ABC1234", 0.93))            # also seen on this camera
        self.assertTrue(np.any(out[700:703, 950:1150] != img[700:703, 950:1150]))      # boxed where it is

    def test_the_detector_draws_plates_on_the_speed_camera(self):
        with open(os.path.join(HERE, "run_detector.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("pipeline.plates_on_main = True", src)


class RecordingsAllInOne(unittest.TestCase):
    def test_all_in_one_is_the_default_and_records_the_speed_camera(self):
        from detector.config import Config
        self.assertEqual(Config().clip_layout, "all")
        self.assertEqual(Config().live_layout, "side")
        with open(os.path.join(HERE, "run_detector.py"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn('clip_alone = cfg.clip_layout in ("all", "main")', src)
        self.assertIn("clips.add(main_shown, frame.wall.timestamp())", src)
        self.assertIn('pipeline.photo_layout = cfg.clip_layout if platecam else "all"', src)
        self.assertIn('LAYOUTS = ("side", "stack", "pip", "plate", "all", "main")', src)

    def test_compose_all_is_the_speed_camera_alone(self):
        from detector.platecam import compose
        main, plate = np.zeros((720, 1280, 3), np.uint8), np.full((720, 1280, 3), 200, np.uint8)
        self.assertIs(compose(main, plate, "all"), main)
        self.assertIs(compose(main, plate, "main"), main)

    def test_the_photo_is_the_speed_cameras_alone_unnamed(self):
        from detector.pipeline import Pipeline as P
        green = np.zeros((1296, 2304, 3), np.uint8)
        green[..., 1] = 255
        close = (np.full((300, 400, 3), 220, np.uint8), (10, 10, 390, 290), (150, 200, 250, 240))
        me = SimpleNamespace(plates=SimpleNamespace(close_view=lambda t: close), photo_layout="all",
                             plate_view=lambda at: green, camera_names=True)
        photo = np.zeros((1296, 2304, 3), np.uint8)
        self.assertIs(P._close_up(me, photo, 7, 100.0), photo)          # no close-up, no plate camera picture
        me.photo_layout = "pip"
        self.assertGreater(int(P._close_up(me, photo.copy(), 7, 100.0).max()), 200)   # "pip": its close-up


class CameraNames(unittest.TestCase):
    """The two lenses are named as Apple names an iPhone's: WIDE CAMERA and TELEPHOTO CAMERA, on every picture."""

    def test_the_names(self):
        self.assertEqual((stamp.MAIN_CAMERA, stamp.PLATE_CAMERA), ("WIDE CAMERA", "TELEPHOTO CAMERA"))
        for name in ("detector/platecam.py", "detector/pipeline.py", "detector/stamp.py", "run_detector.py"):
            with open(os.path.join(HERE, name), encoding="utf-8") as f:
                src = f.read()
            self.assertNotIn('"PLATE CAMERA"', src, name)
            self.assertNotIn("SPEED AND VEHICLE", src, name)

    def test_the_close_up_on_a_photo_is_named_telephoto(self):
        from detector import platecam
        seen = []
        real = platecam._paste
        platecam._paste = lambda base, small, label, corner="tr": (seen.append(label), base)[1]
        try:
            photo = np.zeros((720, 1280, 3), np.uint8)
            platecam.with_close_up(photo, (np.full((300, 400, 3), 220, np.uint8), (10, 10, 390, 290), (150, 200, 250, 240)))
            platecam.with_plate_view(photo, np.full((720, 1280, 3), 90, np.uint8))
        finally:
            platecam._paste = real
        self.assertEqual(seen, ["TELEPHOTO CAMERA", "TELEPHOTO CAMERA"])


if __name__ == "__main__":
    unittest.main()

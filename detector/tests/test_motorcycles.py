"""Motorcycles are found, confirmed, read and matched to horns like cars.
Run from the detector folder:  python -m pytest tests"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from detector import tracker  # noqa: E402
from detector.tracker import Detection, TrackVetter, label_for  # noqa: E402


class FakeYolo:
    def __init__(self, names):
        self.names = names


class ClassesByName(unittest.TestCase):
    def make(self, names, classes=(2, 3, 5, 7)):
        import types
        fake = types.ModuleType("ultralytics")
        fake.YOLO = lambda weights: FakeYolo(names)
        with mock.patch.dict(sys.modules, {"ultralytics": fake}):
            return tracker.YoloTracker("x.pt", "cpu", classes=classes)

    def test_the_coco_model_keeps_car_motorcycle_bus_and_truck(self):
        coco = {0: "person", 1: "bicycle", 2: "car", 3: "motorcycle", 4: "airplane", 5: "bus", 6: "train", 7: "truck"}
        self.assertEqual(self.make(coco).kw["classes"], [2, 3, 5, 7])

    def test_a_roadsense_model_gets_its_motorcycle_whatever_the_numbers(self):
        own = {0: "car", 1: "van", 2: "jeepney", 3: "tricycle", 4: "motorcycle", 5: "bus", 6: "truck", 7: "multicab"}
        got = self.make(own).kw["classes"]
        self.assertIn(4, got)                                  # with the COCO numbers it was left out
        self.assertIn(0, got)
        self.assertEqual(got, list(range(8)))

    def test_other_names_for_a_motorcycle(self):
        for n in ("motorcycle", "motorbike", "scooter", "moped"):
            self.assertEqual(label_for(n), "motorcycle")
        self.assertIsNone(label_for("person"))
        self.assertIsNone(label_for("bicycle"))


class Confirming(unittest.TestCase):
    def run_track(self, name, conf):
        v = TrackVetter(min_conf=0.5, min_frames=4, min_move=0.25)
        kept = []
        for i in range(8):
            x = 100 + i * 20
            kept = v.filter([Detection(1, (x, 200, x + 60, 400), conf, 3, name)], now=i * 0.1)
        return bool(kept)

    def test_a_motorcycle_the_model_is_less_sure_of_is_still_confirmed(self):
        self.assertTrue(self.run_track("motorcycle", 0.42))
        self.assertFalse(self.run_track("car", 0.42))          # a car still needs the 0.5 set
        self.assertFalse(self.run_track("motorcycle", 0.30))   # and a motorcycle not much less

    def test_a_motorcycle_that_does_not_move_is_still_left_out(self):
        v = TrackVetter(min_conf=0.5, min_frames=4, min_move=0.25)
        kept = []
        for i in range(8):
            kept = v.filter([Detection(1, (100, 200, 160, 400), 0.6, 3, "motorcycle")], now=i * 0.1)
        self.assertEqual(kept, [])


class WhyNotConfirmed(unittest.TestCase):
    """The test boxes (show_raw_boxes) say why a detection does not count yet."""

    def test_each_reason(self):
        v = TrackVetter(min_conf=0.5, min_frames=4, min_move=0.25, min_box_px=30)
        v.filter([Detection(1, (0, 0, 20, 100), 0.9, 3, "motorcycle")], now=0)
        self.assertEqual(v.reasons[1], "too small (20 px)")
        v.filter([Detection(2, (0, 0, 600, 40), 0.9, 3, "car")], now=0)
        self.assertEqual(v.reasons[2], "odd shape")
        v.filter([Detection(3, (100, 200, 160, 400), 0.6, 3, "car")], now=0)
        self.assertEqual(v.reasons[3], "seen 1 of 4 frames")
        for i in range(5):
            v.filter([Detection(4, (100 + i * 30, 200, 160 + i * 30, 400), 0.2, 3, "motorcycle")], now=i * 0.1)
        self.assertEqual(v.reasons[4], "unsure (20%, needs 38%)")
        for i in range(5):
            v.filter([Detection(5, (100, 200, 160, 400), 0.9, 3, "car")], now=i * 0.1)
        self.assertEqual(v.reasons[5], "not moving")
        for i in range(5):
            kept = v.filter([Detection(6, (100 + i * 30, 200, 160 + i * 30, 400), 0.9, 3, "car")], now=i * 0.1)
        self.assertEqual(len(kept), 1)
        self.assertNotIn(6, v.reasons)                           # confirmed: nothing to explain

    def test_the_orange_boxes_are_drawn_only_in_test_mode(self):
        import numpy as np
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
        import run_detector

        class P:
            pass
        raw = [Detection(1, (100, 100, 300, 300), 0.31, 3, "motorcycle"), Detection(2, (400, 100, 600, 300), 0.9, 0, "car")]
        p = P()
        p.tracker = P(); p.tracker.last_raw = raw
        p.tracker.vetter = P(); p.tracker.vetter.reasons = {1: "unsure (31%, needs 38%)"}
        p.last_tracks = [raw[1]]
        img = np.zeros((480, 800, 3), np.uint8)
        run_detector.draw_raw(img, p)
        self.assertGreater(int(img[100:300, 100:300].sum()), 0)     # the motorcycle that does not count: orange
        self.assertEqual(int(img[150:250, 450:550].sum()), 0)       # the confirmed car: left to the normal box


class SureIsSooner(unittest.TestCase):
    def test_a_vehicle_the_model_is_very_sure_of_counts_after_three_moving_frames(self):
        v = TrackVetter(min_conf=0.5, min_frames=6, min_move=0.25)
        got = [bool(v.filter([Detection(1, (100 + i * 40, 200, 260 + i * 40, 400), 0.85, 4, "motorcycle")], now=i * 0.09))
               for i in range(4)]
        self.assertEqual(got, [False, False, True, True])        # a close, fast motorcycle: a box from the 3rd frame

    def test_an_unsure_one_still_needs_every_frame(self):
        v = TrackVetter(min_conf=0.5, min_frames=6, min_move=0.25)
        got = [bool(v.filter([Detection(1, (100 + i * 40, 200, 260 + i * 40, 400), 0.55, 4, "motorcycle")], now=i * 0.09))
               for i in range(7)]
        self.assertEqual(got.index(True), 5)                     # the 6th frame, as before
        self.assertEqual(v.reasons, {})

    def test_a_sure_one_that_stands_still_is_still_left_out(self):
        v = TrackVetter(min_conf=0.5, min_frames=6, min_move=0.25)
        for i in range(5):
            kept = v.filter([Detection(1, (100, 200, 260, 400), 0.95, 0, "car")], now=i * 0.09)
        self.assertEqual(kept, [])
        self.assertEqual(v.reasons[1], "not moving")


class PlateOnAMotorcycle(unittest.TestCase):
    def test_a_narrow_but_near_motorcycle_is_read(self):
        from detector.plates.reader import PlateReader
        seen = []

        class Det:
            def detect(self, crop):
                seen.append(crop.shape)
                return []
        import numpy as np
        r = PlateReader(Det(), None, min_vehicle_width=120, every_n_frames=1)
        img = np.zeros((720, 1280, 3), np.uint8)
        r.observe(1, img, (600, 250, 690, 470))                # 90 px wide, 220 px tall: a motorcycle up close
        r.observe(2, img, (600, 400, 650, 440))                # small both ways: far away, not tried
        self.assertGreaterEqual(r._attempts.get(1, 0), 1)
        self.assertEqual(r._attempts.get(2, 0), 0)


if __name__ == "__main__":
    unittest.main()

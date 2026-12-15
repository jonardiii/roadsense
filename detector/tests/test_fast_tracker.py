"""The tracker keeps fast vehicles (fast_tracker), small plates are sharpened before reading, and the clip frames
are stored on a thread of their own."""
import os
import sys
import time
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from detector.tracker import buffered_iou, fast_tracker, kind_groups  # noqa: E402

try:
    import ultralytics.trackers.byte_tracker  # noqa: F401
    HAVE_ULTRALYTICS = True
except Exception:  # noqa: BLE001
    HAVE_ULTRALYTICS = False


class Boxes:
    """A frame's detections as the tracker reads them (like Ultralytics' Boxes after .cpu().numpy())."""

    def __init__(self, xyxy, conf, cls):
        self.xyxy = np.asarray(xyxy, np.float32).reshape(-1, 4)
        self.conf = np.asarray(conf, np.float32)
        self.cls = np.asarray(cls, np.float32)

    @property
    def xywh(self):
        b = self.xyxy
        if not len(b):
            return np.zeros((0, 4), np.float32)
        return np.stack([(b[:, 0] + b[:, 2]) / 2, (b[:, 1] + b[:, 3]) / 2, b[:, 2] - b[:, 0], b[:, 3] - b[:, 1]], 1)

    def __len__(self):
        return len(self.conf)

    def __getitem__(self, m):
        return Boxes(self.xyxy[m], self.conf[m], self.cls[m])


def crossing(kmh, length_m, y=700, x0=100, direction=1, conf=0.5, cls=4, height=260, fps=11.0, px_per_m=125.0):
    """One vehicle's boxes, frame by frame, crossing the picture at `kmh`, as the detector sees it at `fps`."""
    w = length_m * px_per_m
    step = kmh / 3.6 / fps * px_per_m * direction
    out, x = [], x0
    while -w < x < 2304:
        out.append(([x, y, x + w, y + height], conf, cls))
        x += step
    return out


def follow(make, *vehicles):
    """Feed the vehicles' boxes frame by frame. Returns, per vehicle: (frames in view, frames tracked, its track
    numbers), and how many frames a track number was on the wrong vehicle."""
    trk = make()
    trk.update(Boxes(np.zeros((0, 4)), [], []), None)          # a tracker already running: no free first frame
    n = max(len(v) for v in vehicles)
    seen = {i: [0, 0, set()] for i in range(len(vehicles))}
    owner, mixups = {}, 0
    for f in range(n):
        dets = [(i, v[f]) for i, v in enumerate(vehicles) if f < len(v)]
        res = trk.update(Boxes([d[1][0] for d in dets], [d[1][1] for d in dets], [d[1][2] for d in dets])
                         if dets else Boxes(np.zeros((0, 4)), [], []), None)
        for i, _ in dets:
            seen[i][0] += 1
        for row in res:
            i = dets[int(row[7])][0]
            tid = int(row[4])
            seen[i][1] += 1
            seen[i][2].add(tid)
            if owner.setdefault(tid, i) != i:
                mixups += 1
    return seen, mixups


GROUPS = {4: -1, 0: 1, 3: 0}            # motorcycle, car, tricycle (as kind_groups makes them)


@unittest.skipUnless(HAVE_ULTRALYTICS, "needs ultralytics")
class FastVehicles(unittest.TestCase):
    def make(self):
        return fast_tracker(groups=GROUPS)

    def stock(self):
        import yaml
        import ultralytics
        from ultralytics.trackers.byte_tracker import BYTETracker
        from ultralytics.utils import IterableSimpleNamespace
        cfg = yaml.safe_load(open(os.path.join(os.path.dirname(ultralytics.__file__), "cfg", "trackers", "bytetrack.yaml")))
        args = IterableSimpleNamespace(**cfg)
        try:
            return BYTETracker(args, frame_rate=30)
        except TypeError:
            return BYTETracker(args)

    def test_a_fast_motorcycle_keeps_one_track(self):
        for kmh in (20, 40, 60, 80, 100):
            seen, mix = follow(self.make, crossing(kmh, 2.0, conf=0.5))
            frames, tracked, ids = seen[0]
            self.assertGreaterEqual(tracked, frames - 1, f"{kmh} km/h")   # (its first frame starts the track)
            self.assertEqual(len(ids), 1, f"{kmh} km/h")

    def test_why_the_stock_tracker_lost_them(self):
        # Ultralytics' ByteTrack as it comes: a 50%-sure motorcycle at 40 km/h is never tracked at 11 fps
        seen, _ = follow(self.stock, crossing(40, 2.0, conf=0.5))
        self.assertEqual(seen[0][1], 0)

    def test_cars_keep_up_to_100_kmh(self):
        seen, _ = follow(self.make, crossing(100, 4.5, conf=0.6, cls=0))
        self.assertGreaterEqual(seen[0][1], seen[0][0] - 1)

    def test_side_by_side_and_crossing_are_not_mixed_up(self):
        cases = [
            (crossing(40, 2.0, y=700, x0=100), crossing(40, 2.0, y=820, x0=160, height=230)),       # side by side
            (crossing(60, 2.0, y=720, x0=0), crossing(25, 4.5, y=650, x0=300, cls=0, height=300)),  # overtaking
            (crossing(60, 2.0, y=700, x0=0), crossing(60, 2.0, y=740, x0=2100, direction=-1)),      # head on
            (crossing(50, 2.0, y=700, x0=600), crossing(50, 2.0, y=705, x0=100)),                   # one behind
        ]
        for a, b in cases:
            seen, mix = follow(self.make, a, b)
            self.assertEqual(mix, 0)
            for frames, tracked, ids in seen.values():
                self.assertEqual(len(ids), 1)
                self.assertGreaterEqual(tracked, frames - 1)

    def test_a_motorcycle_never_continues_a_cars_track(self):
        trk = self.make()
        trk.update(Boxes(np.zeros((0, 4)), [], []), None)
        car = trk.update(Boxes([[100, 600, 660, 900]], [0.9], [0]), None)
        car = trk.update(Boxes([[150, 600, 710, 900]], [0.9], [0]), None)
        moto = trk.update(Boxes([[180, 640, 430, 900]], [0.9], [4]), None)     # where the car was: another vehicle
        self.assertTrue(len(car) and len(moto) == 0 or int(moto[0][4]) != int(car[0][4]))


class Helpers(unittest.TestCase):
    def test_widened_boxes_overlap_when_plain_ones_do_not(self):
        a, b = [[0, 0, 100, 100]], [[120, 0, 220, 100]]
        self.assertEqual(float(buffered_iou(a, b, 0.0)[0, 0]), 0.0)
        self.assertGreater(float(buffered_iou(a, b, 0.6)[0, 0]), 0.25)

    def test_kind_groups(self):
        g = kind_groups({0: "car", 1: "van", 2: "jeepney", 3: "tricycle", 4: "motorcycle", 5: "bus", 6: "truck"})
        self.assertEqual((g[4], g[0], g[5], g[3]), (-1, 1, 1, 0))


class SmallPlates(unittest.TestCase):
    def test_a_small_plate_is_enlarged_and_sharpened_before_reading(self):
        from detector.plates.ocr import FastPlateOcr

        class Rec:
            def __init__(self):
                self.shapes = []

            def run(self, rgb, return_confidence=True):
                self.shapes.append(rgb.shape[:2])

                class P:
                    plate, char_probs = "AB12345", [0.9] * 7
                return [P()]
        rec = Rec()
        ocr = FastPlateOcr(recognizer=rec)
        ocr.read(np.full((30, 56, 3), 200, np.uint8))           # a 56-pixel motorcycle plate
        ocr.read(np.full((50, 120, 3), 200, np.uint8))          # a big car plate: as it is
        self.assertEqual(rec.shapes, [(60, 112), (50, 120)])


class Precision(unittest.TestCase):
    """Half precision on the graphics card, asked for the way the installed Ultralytics wants: newer versions
    warn on every look that "half" is deprecated ("Use 'quantize' instead")."""

    def _with_cfg(self, cfg):
        import types
        from unittest import mock
        mod = types.ModuleType("ultralytics.cfg")
        mod.DEFAULT_CFG_DICT = cfg
        pkg = types.ModuleType("ultralytics")
        pkg.cfg = mod
        return mock.patch.dict(sys.modules, {"ultralytics": pkg, "ultralytics.cfg": mod})

    def test_newer_ultralytics_gets_quantize(self):
        from detector.tracker import precision
        with self._with_cfg({"quantize": None, "half": False}):
            self.assertEqual(precision("0"), {"quantize": 16})

    def test_older_ultralytics_gets_half(self):
        from detector.tracker import precision
        with self._with_cfg({"half": False}):
            self.assertEqual(precision("0"), {"half": True})

    def test_processor_or_off_gets_nothing(self):
        from detector.tracker import precision
        self.assertEqual(precision("cpu"), {})
        self.assertEqual(precision("0", half=False), {})

    def test_the_plate_model_asks_the_same_way(self):
        from detector.plates.reader import PlateDetector
        import inspect
        self.assertIn("precision(device, half)", inspect.getsource(PlateDetector.__init__))


class ClipsInTheBackground(unittest.TestCase):
    def test_frames_are_stored_on_their_own_thread_in_order(self):
        from detector.clips import ClipRecorder
        rec = ClipRecorder(before_s=2, after_s=1, width=320, fps=10, background=True)
        if not rec.ready:
            self.skipTest("needs ffmpeg (imageio-ffmpeg)")
        img = np.zeros((480, 640, 3), np.uint8)
        t0 = time.time()
        start = time.perf_counter()
        for i in range(20):
            rec.add(img, t0 + i * 0.1)
        handed = time.perf_counter() - start
        rec.wait()
        stamps = [f[0] for f in rec._frames]
        self.assertEqual(len(stamps), 20)
        self.assertEqual(stamps, sorted(stamps))
        self.assertLess(handed, 0.5)                            # the camera's loop only hands them over


if __name__ == "__main__":
    unittest.main()

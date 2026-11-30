"""Few false reports: a speed is reported only when the measurement is sure of it, a track that switched vehicles
is not measured, and a plate read on a single frame never names a driver (run with pytest)."""
import os
import sys
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_detector import drive, make_cal, measure  # noqa: E402

ROUGH = dict(px_noise=3.0, t_noise=0.025, outlier_rate=0.10)


def switched(cal, rng, speed, gap_m, at_share):
    """One track number that jumps to the vehicle gap_m ahead partway through (a tracker ID switch)."""
    a = drive(cal, speed, rng)
    k = int(len(a) * at_share)
    out = a[:k]
    for t, px, py in a[k:]:
        x, y = cal.to_world(px, py)
        out.append((t,) + cal.to_pixel(x, y + gap_m))
    return out


class SpeedRange(unittest.TestCase):
    def test_the_95_percent_range_holds_the_true_speed(self):
        cal, rng = make_cal(), np.random.default_rng(5)
        for kw in ({}, ROUGH):
            inside = total = 0
            for speed in (8, 12, 20):
                for _ in range(150):
                    r = measure(cal, drive(cal, speed, rng, **kw))
                    if r and r.valid:
                        total += 1
                        inside += r.speed_low_kmh <= speed <= r.speed_high_kmh
                        self.assertLessEqual(r.speed_low_kmh, r.speed_kmh)
                        self.assertGreaterEqual(r.speed_high_kmh, r.speed_kmh)
            self.assertGreater(inside / total, 0.85)

    def test_a_vehicle_at_the_limit_is_almost_never_flagged_and_a_clear_speeder_always_is(self):
        cal, rng = make_cal(), np.random.default_rng(9)
        at_limit = [measure(cal, drive(cal, 10.0, rng, **ROUGH)) for _ in range(200)]
        flagged = sum(r.valid and r.speed_low_kmh > 10.0 for r in at_limit)
        self.assertLessEqual(flagged, 4)                                  # was about 30 % with the measured speed alone
        fast = [measure(cal, drive(cal, 11.0, rng, **ROUGH)) for _ in range(200)]
        self.assertGreaterEqual(sum(r.valid and r.speed_low_kmh > 10.0 for r in fast), 195)


class TrackerSwitchedVehicles(unittest.TestCase):
    def test_a_track_that_jumped_to_another_vehicle_is_not_measured_or_reported(self):
        cal, rng = make_cal(), np.random.default_rng(3)
        for gap in (1.5, 3.0, 5.0, -3.0):
            for share in (0.3, 0.5):
                for _ in range(40):
                    r = measure(cal, switched(cal, rng, 8.0, gap, share))
                    if r and r.valid:
                        self.assertLessEqual(r.speed_low_kmh, 10.0, (gap, share, r))   # never a speeding report

    def test_clean_tracks_are_not_mistaken_for_switches(self):
        cal, rng = make_cal(), np.random.default_rng(4)
        for kw in ({}, ROUGH):
            for speed in (6, 15, 30):
                for _ in range(100):
                    r = measure(cal, drive(cal, speed, rng, **kw))
                    self.assertNotEqual(r.reason, "track_jumped")


class OnlySureSpeedersAreReported(unittest.TestCase):
    def pipeline(self):
        from detector.pipeline import Pipeline
        sent = []

        class Sender:
            def send_violation(self, fields, jpeg, video=None, audio=None):
                sent.append(fields)
                return "sent"
        p = Pipeline(tracker=None, estimator=None, sender=Sender(), speed_limit_kmh=10)
        p._evidence = lambda reading, note=None: None
        return p, sent

    def test_too_close_to_the_line_is_not_reported(self):
        from datetime import datetime
        from detector.speed import SpeedReading
        p, sent = self.pipeline()
        p._handle(SpeedReading(1, True, "ok", speed_kmh=10.9, speed_low_kmh=9.8, speed_high_kmh=12.0),
                  datetime(2026, 11, 27, 9), [])
        self.assertEqual(sent, [])
        self.assertEqual(p.stats["unsure"], 1)
        p._handle(SpeedReading(2, True, "ok", speed_kmh=12.4, speed_low_kmh=11.6, speed_high_kmh=13.1),
                  datetime(2026, 11, 27, 9), [])
        self.assertEqual([f["speed_kmh"] for f in sent], ["12.4"])

    def test_calibration_tolerance_and_switching_it_off(self):
        from datetime import datetime
        from detector.speed import SpeedReading
        p, sent = self.pipeline()
        p.speed_tolerance_pct = 5.0                      # 10.4 less 5 % is 9.9: not sure
        p._handle(SpeedReading(1, True, "ok", speed_kmh=10.9, speed_low_kmh=10.4, speed_high_kmh=11.4),
                  datetime(2026, 11, 27, 9), [])
        self.assertEqual(sent, [])
        p.flag_on_lower_bound = False                    # the measured speed alone decides, as before
        p._handle(SpeedReading(2, True, "ok", speed_kmh=10.9, speed_low_kmh=10.4, speed_high_kmh=11.4),
                  datetime(2026, 11, 27, 9), [])
        self.assertEqual(len(sent), 1)


class PlatesNameADriverOnlyWhenSure(unittest.TestCase):
    def reader(self, min_reads=2):
        from detector.plates.reader import PlateReader
        from detector.plates.voting import PlateVote
        r = PlateReader(detector=None, ocr=None, verified=["ABC1234"], min_reads=min_reads)
        r._votes[1] = PlateVote()
        return r

    def test_one_frame_is_not_enough(self):
        r = self.reader()
        r._votes[1].add("NBC1234", 0.95, 1.0)
        self.assertEqual(r.result(1)[0], None)
        r._votes[1].add("NBC1234", 0.95, 1.0)
        self.assertEqual(r.result(1)[0], "NBC1234")

    def test_a_guess_is_not_changed_into_a_registered_plate_from_too_few_reads(self):
        from detector.plates.voting import PlateVote
        v = PlateVote()
        v.add("ABC1284", 0.9); v.add("ABC1234", 0.5)           # two reads: one character away from a registered plate
        self.assertEqual(v.consensus(["ABC1234"]).text, "ABC1284")
        v.add("ABC1284", 0.9)                                    # three reads, and the registered character was seen
        c = v.consensus(["ABC1234"])
        self.assertEqual(c.text, "ABC1234")
        self.assertTrue(c.snapped)


if __name__ == "__main__":
    unittest.main()

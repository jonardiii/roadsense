"""What the detector tells the website about how sure it is, so that the clear records go to the driver at once and
only the doubtful ones wait for an administrator. Run from the detector folder:  python -m pytest tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from detector.pipeline import Pipeline  # noqa: E402
from detector.tracker import Detection  # noqa: E402

import test_horn  # noqa: E402
import test_plates  # noqa: E402


class SpeedingSays(test_plates.PipelineWithPlates):
    def test_the_range_the_frames_and_the_plate_reads_go_with_it(self):
        sender = self.run_pipeline([("ABC1234", 0.95)])
        fields, _ = sender.sent[0]
        self.assertGreater(float(fields["speed_low_kmh"]), 10.0)          # sure it was over the line
        self.assertLessEqual(float(fields["speed_low_kmh"]), float(fields["speed_kmh"]))
        self.assertGreaterEqual(int(fields["track_frames"]), 6)
        self.assertEqual(fields["overlapped"], "0")                        # alone on the road
        self.assertGreaterEqual(int(fields["plate_reads"]), 2)

    def test_the_vehicle_s_pass_goes_with_it(self):
        # (so a horn from the same vehicle on the same pass is shown with it on the website)
        sender = self.run_pipeline([("ABC1234", 0.95)])
        self.assertRegex(sender.sent[0][0]["vehicle_ref"], r"^[0-9a-f]{8}-\d+$")


class Crossing(unittest.TestCase):
    def pipe(self):
        return Pipeline(None, None, None, 10.0, 0.0)

    def test_two_boxes_that_overlap_while_measured(self):
        p = self.pipe()
        car = lambda tid, x: Detection(tid, (x, 300, x + 200, 500), 0.9, 2, "car")
        p._history.extend([(100.0, None, [car(1, 100), car(2, 600)]), (100.2, None, [car(1, 300), car(2, 420)])])
        self.assertTrue(p._crossed(1, 99.0))
        self.assertFalse(p._crossed(1, 100.3))                             # (after the measurement: not counted)

    def test_two_that_never_touch(self):
        p = self.pipe()
        car = lambda tid, x: Detection(tid, (x, 300, x + 200, 500), 0.9, 2, "car")
        p._history.extend([(100.0, None, [car(1, 100), car(2, 600)]), (100.2, None, [car(1, 150), car(2, 700)])])
        self.assertFalse(p._crossed(1, 99.0))

    def test_a_touch_at_the_edge_is_not_a_crossing(self):
        p = self.pipe()
        p._history.append((100.0, None, [Detection(1, (100, 300, 300, 500), 0.9, 2, "car"),
                                         Detection(2, (290, 300, 490, 500), 0.9, 2, "car")]))   # 5% overlap
        self.assertFalse(p._crossed(1, 99.0))


class HornSays(test_horn.HornInThePipeline):
    def run_scored(self, scene, score=0.93, **kw):
        from detector import audio
        original = audio.HornEvent.__init__

        def scored(this, *a, **k):
            original(this, *a, **k)
            this.classifier_score = score
        audio.HornEvent.__init__ = scored
        self.addCleanup(setattr, audio.HornEvent, "__init__", original)
        return self.run_scene(scene, horn_start=2.0, **kw)

    def test_its_score_goes_with_it(self):
        sender, _ = self.run_scored(lambda i: [self.car(1)] if 10 <= i <= 40 else [])
        self.assertEqual(sender.sent[0][0]["horn_score"], "0.930")
        self.assertEqual(sender.sent[0][0]["plate"], "ABC1234")

    def test_the_vehicle_s_pass_goes_with_it(self):
        sender, _ = self.run_scored(lambda i: [self.car(1)] if 10 <= i <= 40 else [])
        self.assertTrue(sender.sent[0][0]["vehicle_ref"].endswith("-1"))

    def test_a_horn_of_nobody_in_particular_names_no_vehicle(self):
        sender, _ = self.run_scored(lambda i: [self.car(1, 200, w=220), self.car(2, 900, w=200)] if 10 <= i <= 40 else [])
        self.assertNotIn("vehicle_ref", sender.sent[0][0])

    def test_with_no_vehicle_in_view_too(self):
        sender, _ = self.run_scored(lambda i: [])
        self.assertEqual((sender.sent[0][0]["horn_source"], sender.sent[0][0]["horn_score"]), ("none", "0.930"))

    def test_the_clearly_nearest_of_several_is_named(self):
        sender, _ = self.run_scored(lambda i: [self.car(1, 200, w=420), self.car(2, 900, w=180)] if 10 <= i <= 40 else [])
        fields, _ = sender.sent[0]
        self.assertEqual(fields["horn_source"], "several")
        self.assertNotIn("plate", fields)                                  # still nobody's horn by itself
        self.assertEqual((fields["nearest_plate"], fields["nearest_class"]), ("ABC1234", "car"))

    def test_two_about_as_near_name_nobody(self):
        sender, _ = self.run_scored(lambda i: [self.car(1, 200, w=220), self.car(2, 900, w=200)] if 10 <= i <= 40 else [])
        self.assertNotIn("nearest_plate", sender.sent[0][0])

    def test_without_the_sound_model_no_score_is_sent(self):
        sender, _ = self.run_scene(lambda i: [self.car(1)] if 10 <= i <= 40 else [], horn_start=2.0)
        self.assertNotIn("horn_score", sender.sent[0][0])


if __name__ == "__main__":
    unittest.main()

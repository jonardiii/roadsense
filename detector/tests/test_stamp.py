"""The evidence photo's stamp: a data strip under the picture, and both violations of one pass named on both photos."""
import unittest

import numpy as np


class Sender:
    def __init__(self):
        self.sent = []

    def send_violation(self, fields, jpeg=None, video=None, audio=None, partner=None):
        self.sent.append((dict(fields), jpeg, partner))
        return "sent"


class StripTests(unittest.TestCase):
    def test_the_picture_is_never_covered(self):
        from detector import stamp
        img = np.random.default_rng(0).integers(0, 255, (720, 1280, 3), dtype=np.uint8)
        out = stamp.data_strip(img, "SPEEDING", stamp.RED, "40.0 km/h · limit 20 km/h", "Wed, 9 Dec 2026", "ABC 1234")
        self.assertEqual(out.shape[1], 1280)
        self.assertGreater(out.shape[0], 720)
        self.assertTrue(np.array_equal(out[:720], img))            # every pixel of the picture is as it was

    def test_glass_over_a_bright_picture_stays_dark_enough_for_white_text(self):
        from detector import stamp
        g = stamp.glass(np.full((720, 1280, 3), 250, np.uint8), 90)
        self.assertLess(float(g[10:].mean()), 120)


class PassTests(unittest.TestCase):
    def make(self):
        from detector.pipeline import Pipeline
        sender = Sender()
        return Pipeline(None, None, sender), sender

    def photo(self, pl, kind, t, ref="run-7"):
        from detector import stamp
        img = np.full((360, 640, 3), 90, np.uint8)
        return pl._stamped(img, None, None, kind, stamp.RED if kind == "SPEEDING" else stamp.ORANGE, "x", t,
                           ref=ref, order_t=t)

    def test_both_violations_are_named_in_the_order_they_happened(self):
        pl, sender = self.make()
        pl._deliver({"type": "speeding"}, self.photo(pl, "SPEEDING", 100.0), 0)
        self.assertEqual(pl.pass_label("run-7"), "SPEEDING")
        pl._deliver({"type": "honking"}, self.photo(pl, "HONKING", 104.0), 0)
        self.assertEqual(pl.pass_label("run-7"), "SPEEDING AND HONKING")
        first, second = sender.sent
        self.assertIsNone(first[2])                                    # nothing to replace yet
        # the honking record brings the speeding record's photo again, now stamped with both names
        self.assertEqual(second[0]["partner_event_id"], first[0]["event_id"])
        self.assertTrue(second[2] and second[2][:2] == b"\xff\xd8")
        self.assertNotEqual(second[2], first[1])

    def test_honking_first(self):
        pl, sender = self.make()
        pl._deliver({"type": "honking"}, self.photo(pl, "HONKING", 50.0), 0)
        pl._deliver({"type": "speeding"}, self.photo(pl, "SPEEDING", 58.0), 0)
        self.assertEqual(pl.pass_label("run-7"), "HONKING AND SPEEDING")

    def test_another_vehicle_is_not_mixed_in(self):
        pl, sender = self.make()
        pl._deliver({"type": "speeding"}, self.photo(pl, "SPEEDING", 10.0, ref="run-1"), 0)
        pl._deliver({"type": "honking"}, self.photo(pl, "HONKING", 12.0, ref="run-2"), 0)
        self.assertEqual(pl.pass_label("run-2"), "HONKING")
        self.assertNotIn("partner_event_id", sender.sent[1][0])


if __name__ == "__main__":
    unittest.main()

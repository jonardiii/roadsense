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


class GlassPill(unittest.TestCase):
    """The cameras' names are Liquid Glass pills: made from the picture behind them, readable on any picture."""

    def body(self, img, x, y, w, h):
        return img[y + h // 2 - 2:y + h // 2 + 2, x + 3:x + 10].reshape(-1, 3).mean(axis=0)   # glass, left of the text

    def test_it_takes_its_colour_from_the_picture_behind_it(self):
        from detector import stamp
        green = np.zeros((400, 1200, 3), np.uint8); green[..., 1] = 160
        red = np.zeros((400, 1200, 3), np.uint8); red[..., 2] = 160
        x, y, w, h = stamp.glass_tag(green, "PLATE CAMERA", 20, 20, px=24)
        g = self.body(green, x, y, w, h)
        stamp.glass_tag(red, "PLATE CAMERA", 20, 20, px=24)
        r = self.body(red, x, y, w, h)
        self.assertGreater(g[1], g[2] + 30)                     # green behind: greenish glass
        self.assertGreater(r[2], r[1] + 30)                     # red behind: reddish glass

    def test_over_a_bright_picture_light_glass_and_a_dark_name(self):
        from detector import stamp
        stamp._LOOK.clear()
        white = np.full((400, 1200, 3), 250, np.uint8)
        x, y, w, h = stamp.glass_tag(white, stamp.MAIN_CAMERA, 20, 20, px=24)
        self.assertGreater(self.body(white, x, y, w, h).mean(), 200)    # light glass, as Apple's over a bright picture
        self.assertLess(int(white[y + h // 2, x + w // 2:x + w // 2 + 60].min()), 80)   # the name in dark ink
        self.assertLess(int(white[y + h + 3, x + w // 2].max()), 250)   # a soft shadow under the pill
        self.assertEqual(int(white[150:, :].min()), 250)                # nothing else touched

    def test_over_a_dark_picture_dim_glass_and_a_white_name(self):
        from detector import stamp
        stamp._LOOK.clear()
        dark = np.full((400, 1200, 3), 30, np.uint8)
        x, y, w, h = stamp.glass_tag(dark, stamp.MAIN_CAMERA, 20, 20, px=24)
        self.assertLess(self.body(dark, x, y, w, h).mean(), 60)
        self.assertEqual(int(dark[y + h // 2, x + w // 2:x + w // 2 + 60].max()), 255)

    def test_it_does_not_flicker_between_light_and_dark(self):
        from detector import stamp
        stamp._LOOK.clear()
        def look(level):
            img = np.full((400, 1200, 3), level, np.uint8)
            x, y, w, h = stamp.glass_tag(img, stamp.PLATE_CAMERA, 20, 20, px=24)
            return "light" if self.body(img, x, y, w, h).mean() > 150 else "dark"
        seen = [look(v) for v in (60, 150, 170, 150, 135, 150, 110)]
        # it turns light only once the picture is clearly bright, and dark again only once it is clearly dark
        self.assertEqual(seen, ["dark", "dark", "light", "light", "light", "light", "dark"])

    def test_near_the_edge_a_plain_capsule(self):
        from detector import stamp
        img = np.full((60, 200, 3), 100, np.uint8)
        stamp.glass_tag(img, stamp.MAIN_CAMERA, 0, 0, px=24)        # too big to fit: no error

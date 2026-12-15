"""The plate camera (a second, zoomed-in lens such as the Tapo C246D's telephoto one). Run with pytest."""
import os
import sys
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace

import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from detector.pipeline import Pipeline  # noqa: E402
from detector.platecam import (PlateCamera, TrackLog, compose, find_view, link, map_box, outline,  # noqa: E402
                               view_from_area, with_close_up)
from detector.plates.reader import PlateReader  # noqa: E402
from detector.speed import SpeedEstimator  # noqa: E402
from detector.tracker import Detection  # noqa: E402
from detector.video import Frame  # noqa: E402
from test_detector import FRAME, JPEG_TZ, FakeSender, FakeTracker, drive, make_cal, script_for  # noqa: E402
from test_plates import FakeDetector, FakeOcr, sharp_image  # noqa: E402


def scene(seed, w=2304, h=1296):
    """A road-like picture with plenty of detail (kerbs, signs, markings) for the two views to be matched on."""
    rng = np.random.default_rng(seed)
    img = np.full((h, w, 3), 90, np.uint8)
    for _ in range(260):
        x, y = int(rng.integers(0, w)), int(rng.integers(0, h))
        colour = tuple(int(c) for c in rng.integers(0, 255, 3))
        if rng.random() < 0.5:
            cv2.rectangle(img, (x, y), (x + int(rng.integers(20, 160)), y + int(rng.integers(20, 120))), colour, -1)
        else:
            cv2.circle(img, (x, y), int(rng.integers(8, 60)), colour, -1)
    for _ in range(60):
        cv2.putText(img, "".join(rng.choice(list("ABCDEFGH0123456789"), 4)), (int(rng.integers(0, w)), int(rng.integers(0, h))),
                    cv2.FONT_HERSHEY_SIMPLEX, float(rng.uniform(0.8, 2.5)), (255, 255, 255), 3)
    return cv2.GaussianBlur(img, (3, 3), 0)


class FindingTheView(unittest.TestCase):
    def test_the_zoomed_view_is_found_inside_the_wide_one(self):
        wide = scene(1)
        x0, y0, x1, y1 = 1000, 560, 1900, 1066          # where the telephoto lens looks (about 2.6x closer)
        tele = cv2.resize(wide[y0:y1, x0:x1], (2304, 1296), interpolation=cv2.INTER_CUBIC)
        tele = cv2.convertScaleAbs(tele, alpha=1.15, beta=-12)      # the other lens exposes a little differently
        found = find_view(tele, wide)
        self.assertIsNotNone(found)
        H, inliers = found
        self.assertGreater(inliers, 50)
        q = outline(H, tele.shape)
        want = np.float32([[x0, y0], [x1, y0], [x1, y1], [x0, y1]])
        self.assertLess(np.abs(q - want).max(), 0.01 * wide.shape[1], q)
        # a vehicle's box on the plate camera lands on the same place in the main picture
        bx = map_box(H, (1152, 648, 1728, 1200))
        self.assertAlmostEqual(bx[0], x0 + 1152 * (x1 - x0) / 2304, delta=12)
        self.assertAlmostEqual(bx[3], y0 + 1200 * (y1 - y0) / 1296, delta=12)

    def test_two_unrelated_pictures_are_not_matched(self):
        self.assertIsNone(find_view(scene(2), scene(3)))

    def test_the_area_set_by_hand(self):
        H = view_from_area([0.25, 0.5, 0.75, 1.0], (720, 1280), (720, 1280))
        self.assertEqual(tuple(round(v) for v in map_box(H, (0, 0, 1280, 720))), (320, 360, 960, 720))


class LinkingVehicles(unittest.TestCase):
    def test_the_vehicle_in_that_place_is_chosen(self):
        main = [(4, (100, 100, 300, 300)), (9, (600, 120, 800, 320))]
        self.assertEqual(link((610, 130, 790, 330), main), 9)
        self.assertEqual(link((90, 110, 280, 290), main), 4)

    def test_no_vehicle_there_or_two_side_by_side_is_no_link(self):
        main = [(4, (100, 100, 300, 300)), (9, (290, 100, 490, 300))]
        self.assertIsNone(link((900, 100, 1000, 200), main))
        self.assertIsNone(link((200, 100, 390, 300), main))     # half on each: cannot tell

    def test_the_log_gives_the_nearest_moment(self):
        log = TrackLog()
        for i in range(30):
            log.add(i / 15.0, [Detection(1, (i, 0, i + 10, 10), 0.9, 2, "car")])
        self.assertEqual(log.at(1.0, 0.1)[0][1][0], 15)
        self.assertIsNone(log.at(5.0, 0.3))


def tele_frames(cal, samples, area, main_shape, tele_shape, track_id=7):
    """The plate camera's frames for a drive: the vehicle is seen (bigger) while it is inside `area` of the main
    picture, with its own track number."""
    H = view_from_area(area, tele_shape, main_shape)
    Hi = np.linalg.inv(H)
    img = np.random.default_rng(9).integers(0, 255, tele_shape, dtype=np.uint8)
    img[..., 1] = 255                                   # (greenish: its close-up is easy to spot in a photo)
    frames, script = [], []
    for i, (t, px, py) in enumerate(samples):
        box = (px - 70, py - 110, px + 70, py)
        pts = cv2.perspectiveTransform(np.float32([[box[0], box[1]], [box[2], box[3]]]).reshape(-1, 1, 2), Hi).reshape(-1, 2)
        tb = (float(pts[0][0]), float(pts[0][1]), float(pts[1][0]), float(pts[1][1]))
        inside = tb[0] >= 0 and tb[1] >= 0 and tb[2] <= tele_shape[1] and tb[3] <= tele_shape[0]
        script.append([Detection(track_id, tb, 0.9, 2, "car")] if inside else [])
        frames.append(Frame(i, t, None, img))
    return frames, script


class ByFrame:
    """A plate-camera tracker that answers for the frame being searched (by its number), so frames the plate camera
    skips do not shift the script."""

    def __init__(self, script):
        self.script, self.cam, self.calls = script, None, 0

    def track(self, image):
        self.calls += 1
        i = self.cam._last_index
        return self.script[i] if i < len(self.script) else []


class TwoCamerasTogether(unittest.TestCase):
    def run_both(self, area=(0.3, 0.2, 0.9, 0.95), main_reads=False, every_n=1, only_when_needed=False):
        cal = make_cal()
        samples = drive(cal, 22, np.random.default_rng(11))
        sender = FakeSender()
        # main-camera boxes are 140 px wide: with a 200 px minimum the main camera cannot read the plate at all, so
        # whatever is read comes from the plate camera, where the same vehicle is bigger
        reader = PlateReader(FakeDetector(plate_w=80), FakeOcr([("ABC1234", 0.93)]), every_n_frames=1,
                             min_vehicle_width=100 if main_reads else 200, min_plate_width=50, min_sharpness=5)
        pipe = Pipeline(FakeTracker(script_for(cal, samples)), SpeedEstimator(cal), sender, 10.0, 0.0,
                        plate_reader=reader)
        main_img = sharp_image()
        frames, script = tele_frames(cal, samples, area, main_img.shape, (720, 1280, 3))
        cam = PlateCamera("unused", ByFrame(script), reader, area=list(area), every_n=every_n,
                          only_when_needed=only_when_needed)
        cam.tracker.cam = cam
        cam.is_file, cam._gen = True, iter(frames)
        cam._next_find = 1e18                               # (no picture matching: the area set by hand is used)
        wall = datetime(2026, 12, 3, 9, 0, 0, tzinfo=JPEG_TZ)
        pipe.plate_view = cam.picture_near
        for t, _, _ in samples:
            pipe.process(main_img, t, wall + timedelta(seconds=t))
            cam.step(pipe.track_log, t, main_img, wall + timedelta(seconds=t))
        pipe.process(main_img, samples[-1][0] + 5, wall + timedelta(seconds=samples[-1][0] + 5))
        return sender, cam, script

    def test_the_plate_read_by_the_plate_camera_goes_with_the_main_cameras_vehicle(self):
        sender, cam, script = self.run_both()
        self.assertTrue(any(script))                        # (the vehicle did pass through the plate camera's view)
        self.assertEqual(len(sender.sent), 1)
        fields, jpeg = sender.sent[0]
        self.assertEqual(fields["type"], "speeding")
        self.assertEqual(fields["plate"], "ABC1234")
        self.assertGreaterEqual(int(fields["plate_reads"]), 2)
        self.assertGreater(cam.stats["linked"], 2)
        # the photo is the main camera's, with the plate camera's close-up in its top right corner
        photo = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        # (the picture keeps its size; the data strip with the violation's facts is added under it)
        self.assertEqual(photo.shape[1], FRAME[0])
        self.assertGreater(photo.shape[0], FRAME[1])
        corner = photo[60:160, -200:-40].astype(float)
        self.assertGreater(corner[..., 1].mean(), corner[..., 0].mean() + 40)
        self.assertGreater(photo[:300, :300, 1].mean(), 0)

    def test_without_the_plate_camera_seeing_it_nothing_changes(self):
        sender, cam, script = self.run_both(area=(0.0, 0.0, 0.05, 0.05), main_reads=True)
        self.assertFalse(any(script))
        fields, jpeg = sender.sent[0]
        self.assertEqual(fields["plate"], "ABC1234")        # read by the main camera, as with one camera
        photo = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        corner = photo[60:160, -200:-40].astype(float)
        # no close-up of the vehicle, but the plate camera's whole picture from that moment is in the corner
        self.assertGreater(corner[..., 1].mean(), corner[..., 0].mean() + 40)

    def test_a_photo_without_a_vehicle_still_gets_the_plate_cameras_picture(self):
        from detector.pipeline import Pipeline as P
        green = np.zeros((360, 640, 3), np.uint8)
        green[..., 1] = 255
        me = SimpleNamespace(plates=SimpleNamespace(close_view=lambda t: None),
                             plate_view=lambda at: green if abs(at - 100.0) < 1 else None)
        photo = np.zeros((720, 1280, 3), np.uint8)
        out = P._close_up(me, photo, None, 100.0)
        corner = out[60:160, -200:-40].astype(float)
        self.assertGreater(corner[..., 1].mean(), 200)               # the plate camera's picture is there
        self.assertIs(P._close_up(me, photo, None, 500.0), photo)     # none from that moment: the photo as it was
        me.plate_view = None
        self.assertIs(P._close_up(me, photo, None, 100.0), photo)     # one camera: nothing changes

    def test_the_plate_camera_keeps_pictures_by_time(self):
        reader = PlateReader(FakeDetector(plate_w=80), FakeOcr([("ABC1234", 0.93)]))
        img = sharp_image()
        cam = PlateCamera("unused", ByFrame([[]] * 10), reader)
        cam.tracker.cam = cam
        cam._next_find = 1e18
        wall = datetime(2026, 12, 8, 1, 0, 0, tzinfo=JPEG_TZ)
        cam.is_file, cam._gen = True, iter([Frame(i, i * 0.25, None, img) for i in range(10)])
        for i in range(10):
            cam.step(TrackLog(), i * 0.25, img, wall + timedelta(seconds=i * 0.25))
        self.assertEqual(len(cam._shots), 5)                          # twice a second
        self.assertIsNotNone(cam.picture_near(wall.timestamp() + 1.1))
        self.assertIsNone(cam.picture_near(wall.timestamp() + 60))

    def test_less_work_still_reads_the_plate(self):
        sender, cam, script = self.run_both(every_n=2, only_when_needed=True)
        self.assertEqual(sender.sent[0][0]["plate"], "ABC1234")
        self.assertGreater(cam.stats.get("skipped", 0), 0)           # (frames with no vehicle there were skipped)
        self.assertLess(cam.stats["frames"], len(script))

    def test_nothing_is_searched_without_a_vehicle_where_it_looks(self):
        reader = PlateReader(FakeDetector(plate_w=80), FakeOcr([("ABC1234", 0.93)]), every_n_frames=1,
                             min_vehicle_width=100, min_plate_width=50, min_sharpness=5)
        img = sharp_image()
        frames = [Frame(i, float(i), None, img) for i in range(3)]
        tracker = ByFrame([[], [], []])
        cam = PlateCamera("unused", tracker, reader, only_when_needed=True)
        tracker.cam = cam
        cam.is_file, cam._gen, cam._next_find = True, iter(frames), 1e18
        cam.H = view_from_area([0.5, 0.5, 0.9, 0.9], img.shape, img.shape)
        cam.how = "set by hand"
        h, w = img.shape[:2]
        log = TrackLog()
        log.add(0.0, [])                                               # an empty road
        log.add(1.0, [Detection(1, (0, 0, 0.2 * w, 0.2 * h), 0.9, 2, "car")])        # a car far from its view
        log.add(2.0, [Detection(2, (0.6 * w, 0.6 * h, 0.8 * w, 0.8 * h), 0.9, 2, "car")])   # a car in its view
        cam.step(log, 0.0, img)
        cam.step(log, 1.0, img)
        self.assertEqual(cam.stats["frames"], 0)
        self.assertIsNotNone(cam.live_picture()[0])                   # the live feed still has its picture
        cam.step(log, 2.0, img)
        self.assertEqual(cam.stats["frames"], 1)
        self.assertEqual(tracker.calls, 0)                            # (no vehicle detection on the plate camera)

    def test_a_failed_match_is_tried_less_and_less_often(self):
        reader = PlateReader(FakeDetector(plate_w=80), FakeOcr([("ABC1234", 0.93)]))
        img = sharp_image()
        cam = PlateCamera("unused", ByFrame([]), reader)
        cam.tracker.cam = cam
        cam._find = lambda a, b: None                                  # (never matches)
        waits = []
        for i in range(7):
            cam.is_file, cam._gen, cam._pending, cam._next_find = True, iter([Frame(i, float(i), None, img)]), None, 0.0
            before = __import__("time").monotonic()
            cam.step(TrackLog(), float(i), img)
            waits.append(round(cam._next_find - before))
        self.assertEqual(waits, [5, 10, 20, 40, 60, 60, 60])

    def test_a_vehicle_is_not_linked_while_two_could_be_it(self):
        reader = PlateReader(FakeDetector(plate_w=80), FakeOcr([("ABC1234", 0.93)]), every_n_frames=1,
                             min_vehicle_width=100, min_plate_width=50, min_sharpness=5)
        log = TrackLog()
        log.add(1.0, [Detection(1, (100, 300, 400, 600), 0.9, 2, "car"), Detection(2, (110, 310, 410, 610), 0.9, 2, "car")])
        img = sharp_image()
        cam = PlateCamera("unused", FakeTracker([[Detection(5, (0, 0, 600, 600), 0.9, 2, "car")]]), reader,
                          area=[0.0, 0.0, 1.0, 1.0])
        cam.is_file, cam._gen, cam._next_find = True, iter([Frame(0, 1.0, None, img)]), 1e18
        cam.H = view_from_area([0.078, 0.416, 0.31, 0.83], img.shape, img.shape)
        cam.how = "set by hand"
        self.assertTrue(cam.step(log, 1.0, img))
        self.assertEqual(cam.stats["linked"], 0)
        self.assertEqual(reader.reads(1) + reader.reads(2), 0)


class PlateCameraPicture(unittest.TestCase):
    """The plate camera's live picture (and so the violation's video): only the plate, boxed with its reading; the
    vehicle is boxed and numbered on the speed camera, not here."""

    def test_only_the_plate_is_boxed(self):
        class Reader:
            def visible_close(self, wid):
                return ((300, 420, 420, 470), "ABC1234", 0.91) if wid == 3 else None
        cam = PlateCamera("unused", None, Reader())
        img = np.full((720, 1280, 3), 40, np.uint8)
        places = [(3, (200, 150, 600, 520)), (4, (700, 150, 1100, 520))]   # vehicle #3 with its plate read, #4 not
        out = cam._draw(img, places)
        changed = np.any(out != img, axis=2)
        ys, xs = np.nonzero(changed)
        self.assertTrue(changed.any())
        # everything drawn sits on and around the plate (its box and its reading), nowhere along the vehicle's edges
        self.assertFalse(changed[150:160, 200:600].any())            # the car's top edge
        self.assertFalse(changed[150:520, 700:1100].any())           # the vehicle with no plate read
        self.assertGreaterEqual(xs.min(), 230)
        self.assertLessEqual(xs.max(), 520)


class OnlyPlatesOnThePlateCamera(unittest.TestCase):
    """No vehicle detection on the plate camera: the main camera's vehicles are placed on its picture."""

    def setUp(self):
        self.cam = PlateCamera("unused", None, None)
        self.shape = (720, 1280, 3)
        # the plate camera sees the middle of a 1280 x 720 main picture, twice as close
        self.cam.H = view_from_area([0.25, 0.25, 0.75, 0.75], self.shape, self.shape)

    def test_a_vehicle_is_placed_where_the_plate_camera_sees_it(self):
        places = self.cam._places([(7, (480, 300, 640, 420))], self.shape)
        self.assertEqual(len(places), 1)
        tid, (x1, y1, x2, y2) = places[0]
        self.assertEqual(tid, 7)
        # (480..640, 300..420) on the main picture is (320..640, 240..480) here, a little wider and longer below
        self.assertTrue(280 <= x1 <= 320 and 640 <= x2 <= 690 and 220 <= y1 <= 240 and 480 <= y2 <= 520, places)

    def test_outside_its_view_or_two_in_one_place_are_left_out(self):
        outside = (10, 10, 200, 120)                                         # top left of the main picture
        self.assertEqual(self.cam._places([(1, outside)], self.shape), [])
        twins = [(1, (480, 300, 640, 420)), (2, (490, 305, 650, 425))]       # two vehicles in about the same place
        self.assertEqual(self.cam._places(twins, self.shape), [])
        apart = [(1, (330, 300, 470, 420)), (2, (700, 300, 840, 420))]
        self.assertEqual([t for t, _ in self.cam._places(apart, self.shape)], [1, 2])

    def test_without_the_views_matched_only_a_lone_vehicle_is_read_on_the_whole_picture(self):
        self.cam.H = None
        self.assertEqual(self.cam._places([(5, (1, 2, 3, 4))], self.shape), [(5, (0, 0, 1280, 720))])
        self.assertEqual(self.cam._places([(5, (1, 2, 3, 4)), (6, (5, 6, 7, 8))], self.shape), [])

    def test_the_vehicle_is_placed_at_the_moment_of_the_plate_cameras_picture(self):
        log = TrackLog()
        log.add(1.0, [Detection(1, (100, 0, 200, 50), 0.9, 2, "car")])
        log.add(1.1, [Detection(1, (130, 0, 230, 50), 0.9, 2, "car")])     # 30 px in a tenth of a second
        mid = log.around(1.05, 0.35)
        self.assertAlmostEqual(mid[0][1][0], 115.0)
        ahead = log.around(1.15, 0.35)                                     # a little after the last frame
        self.assertAlmostEqual(ahead[0][1][0], 145.0)
        self.assertIsNone(log.around(3.0, 0.35))


class Pictures(unittest.TestCase):
    def test_both_views_in_one_picture_keep_the_main_size(self):
        main = np.zeros((1296, 2304, 3), np.uint8)
        plate = np.full((1296, 2304, 3), 200, np.uint8)
        for layout in ("pip", "plate"):
            out = compose(main, plate, layout)
            self.assertEqual(out.shape, main.shape)
        self.assertIs(compose(main, None, "pip"), main)
        self.assertIs(compose(main, plate, "main"), main)
        pip = compose(main, plate, "pip")
        self.assertGreater(pip[100:200, -300:-100].mean(), 150)          # the plate camera in the corner
        self.assertEqual(pip[-400:, :400].max(), 0)                      # the rest is the main picture
        self.assertGreater(pip[10:60, 20:200].max(), 200)               # named "SPEED AND VEHICLE CAMERA" in its top left
        self.assertEqual(main.max(), 0)                                  # (on a copy: the camera's picture is untouched)
        dim = compose(main, plate, "pip", note="reconnecting")
        self.assertLess(dim[100:200, -300:-100].mean(), 120)            # an old picture is dimmed

    def test_stacked_like_facetime_nothing_covered(self):
        main = np.zeros((1296, 2304, 3), np.uint8)
        main[400:900, 800:1500] = (0, 0, 255)                             # something red in the middle of the wide view
        plate = np.zeros((1296, 2304, 3), np.uint8)
        plate[..., 1] = 200                                               # the plate camera: green
        out = compose(main, plate, "stack", width=1600)
        th, gap = 900, max(8, 1600 // 90) // 2 * 2
        self.assertEqual(out.shape, (2 * th + 3 * gap, 1600 + 2 * gap, 3))
        top = out[gap:gap + th, gap:gap + 1600]
        bottom = out[2 * gap + th:2 * gap + 2 * th, gap:gap + 1600]
        self.assertGreater(top[100:800, 100:1500, 1].mean(), 190)        # the plate camera on top, the same size
        self.assertGreater(bottom[300:600, 600:1000, 2].mean(), 250)     # the wide view below, its middle uncovered
        self.assertEqual(int(bottom[300:600, 1100:1500].max()), 0)       # no corner picture over the wide view
        self.assertGreater(int(out[gap + 15:gap + 50, gap + 15:gap + 150].max()), 200)            # "PLATE CAMERA"
        self.assertGreater(int(out[2 * gap + th + 15:2 * gap + th + 50, gap + 15:gap + 150].max()), 200)  # "SPEED AND VEHICLE CAMERA"
        self.assertEqual(tuple(int(v) for v in out[1, 1]), (16, 15, 13))  # the tiles sit on the player's black
        self.assertEqual(tuple(int(v) for v in out[gap, gap]), (16, 15, 13))   # rounded corners
        self.assertEqual(int(main[:, :, 1].max()), 0)                     # the camera's picture is untouched
        # while the plate camera has no picture yet: the same size (a live stream cannot change size), and it says so
        waiting = compose(main, None, "stack", width=1600)
        self.assertEqual(waiting.shape, out.shape)
        self.assertGreater(int(waiting[gap + th // 2 - 20:gap + th // 2 + 20, gap + 600:gap + 1000].max()), 200)
        dim = compose(main, plate, "stack", note="reconnecting", width=1600)
        self.assertLess(dim[gap + 100:gap + 300, gap + 100:gap + 500, 1].mean(), 120)   # an old picture is dimmed
        a, b = compose(main, plate, "stack", width=1600), compose(main, plate, "stack", width=1600)
        self.assertFalse(np.shares_memory(a, b))                          # a new picture each time (the stream keeps them)

    def test_side_by_side_half_each_nothing_covered(self):
        # the plate camera as large as the wide one (in a corner it was small), the picture still wide like the player
        main = np.zeros((1296, 2304, 3), np.uint8)
        main[400:900, 800:1500] = (0, 0, 255)                             # something red in the middle of the wide view
        plate = np.zeros((1296, 2304, 3), np.uint8)
        plate[..., 1] = 200                                               # the plate camera: green
        out = compose(main, plate, "side", width=1600)
        th, gap = 900, max(8, 1600 // 90) // 2 * 2
        self.assertEqual(out.shape, (th + 2 * gap, 2 * 1600 + 3 * gap, 3))
        self.assertLess(abs(out.shape[0] * out.shape[1] - 2304 * 1296) / (2304 * 1296), 0.02)   # the pixels of one picture
        left = out[gap:gap + th, gap:gap + 1600]
        right = out[gap:gap + th, 2 * gap + 1600:2 * gap + 3200]
        self.assertGreater(left[300:600, 600:1000, 2].mean(), 250)       # the wide view on the left, its middle uncovered
        self.assertEqual(int(left[300:600, 1100:1500].max()), 0)          # no corner picture over it
        self.assertGreater(right[100:800, 100:1500, 1].mean(), 190)      # the plate camera on the right, the same size
        self.assertGreater(int(out[gap + 15:gap + 50, gap + 15:gap + 150].max()), 200)                # "SPEED AND VEHICLE CAMERA"
        self.assertGreater(int(out[gap + 15:gap + 50, 2 * gap + 1600 + 15:2 * gap + 1750].max()), 200)  # "PLATE CAMERA"
        self.assertEqual(tuple(int(v) for v in out[1, 1]), (16, 15, 13))  # the tiles sit on the player's black
        self.assertEqual(tuple(int(v) for v in out[gap, 2 * gap + 1600]), (16, 15, 13))   # rounded corners
        self.assertEqual(int(out[gap + th // 2, gap + 1600 + gap // 2].max()), 16)        # the gap between the two
        self.assertEqual(int(main[:, :, 1].max()), 0)                     # the camera's picture is untouched
        # while the plate camera has no picture yet: the same size (a live stream cannot change size), and it says so
        waiting = compose(main, None, "side", width=1600)
        self.assertEqual(waiting.shape, out.shape)
        mid = 2 * gap + 1600 + 800
        self.assertGreater(int(waiting[gap + th // 2 - 20:gap + th // 2 + 20, mid - 200:mid + 200].max()), 200)
        dim = compose(main, plate, "side", note="reconnecting", width=1600)
        self.assertLess(dim[gap + 100:gap + 300, 2 * gap + 1700:2 * gap + 2100, 1].mean(), 120)   # an old picture is dimmed
        a, b = compose(main, plate, "side", width=1600), compose(main, plate, "side", width=1600)
        self.assertFalse(np.shares_memory(a, b))                          # a new picture each time (the stream keeps them)

    def test_side_by_side_is_the_default_with_two_cameras(self):
        from detector.config import Config
        import inspect
        self.assertEqual(Config().live_layout, "side")
        self.assertEqual(inspect.signature(compose).parameters["layout"].default, "side")
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "run_detector.py")) as f:
            src = f.read()
        self.assertIn("cfg.live_layout not in LAYOUTS", src)
        self.assertIn('LAYOUTS = ("side", "stack", "pip", "plate", "all", "main")', src)

    def test_a_close_up_of_another_shape_fills_its_tile(self):
        from detector.stamp import fill_tile
        crop = np.full((500, 300, 3), 220, np.uint8)                      # a tall close-up of one vehicle
        tile = fill_tile(crop, 1600, 900)
        self.assertEqual(tile.shape, (900, 1600, 3))
        self.assertGreater(tile[450, 800].min(), 200)                     # the close-up whole, in the middle
        self.assertLess(tile[450, 50].max(), 120)                         # on a dimmed, blurred copy of itself
        tiny = fill_tile(np.full((40, 60, 3), 220, np.uint8), 1600, 900)
        self.assertLess(tiny[450, 400].max(), 120)                        # at most twice enlarged: not blown up soft

    def test_the_photo_stacked_too(self):
        from detector.pipeline import Pipeline as P
        green = np.zeros((1296, 2304, 3), np.uint8)
        green[..., 1] = 255
        me = SimpleNamespace(plates=SimpleNamespace(close_view=lambda t: None), photo_layout="stack",
                             plate_view=lambda at: green if abs(at - 100.0) < 1 else None, camera_names=True)
        me._stacked_photo = lambda img, view, at: P._stacked_photo(me, img, view, at)
        photo = np.zeros((1296, 2304, 3), np.uint8)
        out = P._close_up(me, photo, None, 100.0)
        self.assertEqual(out.shape[1], 2304 + 2 * (max(8, 2304 // 90) // 2 * 2))   # the photo keeps its full width
        self.assertGreater(out.shape[0], 2 * 1296)                                  # the plate camera above it
        self.assertGreater(out[200:1000, 200:2000, 1].mean(), 200)
        self.assertLess(out[-1000:-200, 200:2000, 1].mean(), 30)
        alone = P._close_up(me, photo.copy(), None, 500.0)                # nothing from the plate camera then
        self.assertEqual(alone.shape, photo.shape)
        self.assertGreater(int(alone[10:80, 10:300].max()), 200)          # the wide photo alone, named
        me.camera_names = False                                           # one camera: nothing to tell apart
        one = P._close_up(me, photo.copy(), None, 500.0)
        self.assertEqual(int(one.max()), 0)                               # no name on it

    def test_close_up_on_the_photo(self):
        photo = np.zeros((720, 1280, 3), np.uint8)
        crop = np.full((300, 400, 3), 220, np.uint8)
        out = with_close_up(photo, (crop, (0, 0, 400, 300), (120, 200, 280, 250)))
        self.assertEqual(out.shape, photo.shape)
        self.assertGreater(out[40:100, -150:-30].mean(), 100)
        self.assertIs(with_close_up(photo, None), photo)


if __name__ == "__main__":
    unittest.main()

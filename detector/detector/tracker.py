"""YOLO11 vehicle detection with tracking. Each vehicle keeps one ID across frames."""
import math
import time
from dataclasses import dataclass

import cv2
import numpy as np


# What the program reports. The model's own types are mapped onto these three:
#   car (cars, vans and pickups), motorcycle, and other (multicabs, trucks, tricycles, buses, jeepneys).
REPORT_LABELS = ("car", "motorcycle", "other")
LABEL_MAP = {"car": "car", "van": "car", "pickup": "car", "motorcycle": "motorcycle",
             "motorbike": "motorcycle", "scooter": "motorcycle", "moped": "motorcycle"}   # (names other datasets use)
OTHER_VEHICLES = ("multicab", "truck", "tricycle", "bus", "jeepney")


def label_for(name):
    """The reported type of a model class name, or None if the name is not a vehicle type at all."""
    if name in LABEL_MAP:
        return LABEL_MAP[name]
    if name in OTHER_VEHICLES:
        return "other"
    return None


def enhance_for_detection(frame, luma_below):
    """Lift contrast in a dark frame (night, a shaded road) so the detector can see vehicles in it.
    Only the copy handed to the detector changes; evidence photos and clips keep the true picture.
    Frames whose average brightness (0-255) is below luma_below are enhanced; 0 turns this off."""
    if not luma_below or float(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).mean()) >= luma_below:
        return frame
    l, a, b = cv2.split(cv2.cvtColor(frame, cv2.COLOR_BGR2LAB))
    l = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8)).apply(l)
    return cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR)


@dataclass
class Detection:
    track_id: int
    box: tuple          # x1, y1, x2, y2 in pixels
    conf: float
    cls: int
    name: str


def _middle(points):
    """The median place of some (time, x, y): each way on its own, so one odd frame does not move it."""
    xs, ys = sorted(p[1] for p in points), sorted(p[2] for p in points)
    n, h = len(xs), len(xs) // 2
    if n % 2:
        return xs[h], ys[h]
    return (xs[h - 1] + xs[h]) / 2.0, (ys[h - 1] + ys[h]) / 2.0


# Student's t a track's way must reach (see TrackVetter._went_somewhere), by the number of places seen less two:
# noise takes a box that far, across or up and down, about once in a million windows (two-sided, the 1e-6 shared by
# the two ways). A vehicle is far past it: 30 to 70 times its noise at 7 places in a simulation, night jitter too.
_T_NEEDED = {5: 32.7, 6: 22.5, 7: 17.4, 8: 14.5, 9: 12.6, 10: 11.3, 11: 10.4, 12: 9.7, 13: 9.1, 14: 8.7, 15: 8.4,
             16: 8.1, 17: 7.8, 18: 7.6, 19: 7.4, 20: 7.3, 21: 7.1, 22: 7.0, 23: 6.9, 24: 6.8, 25: 6.7, 26: 6.6,
             27: 6.6, 28: 6.5, 29: 6.4, 30: 6.4}


def _t_needed(dof):
    if dof < 5:
        return math.inf
    return _T_NEEDED.get(dof, 6.3)


def _line_t(recent):
    """The straight line (least squares, over time) that best follows a track's places `recent` (time, x, y):
    the way it went along it in the window (dx, dy), and how many times further than the noise in its places
    could seem to take it (Student's t of the slope, across and up and down each against its own noise: the
    larger). (None, 0) when it cannot be told."""
    n = len(recent)
    if n < 3:
        return None, 0.0
    t0 = recent[0][0]
    ts = [r[0] - t0 for r in recent]
    span = ts[-1]
    mt = sum(ts) / n
    vt = sum((t - mt) ** 2 for t in ts)
    if span <= 0 or vt <= 0:
        return None, 0.0
    way, best = [], 0.0
    for axis in (1, 2):
        vs = [r[axis] for r in recent]
        mv = sum(vs) / n
        slope = sum((t - mt) * (v - mv) for t, v in zip(ts, vs)) / vt
        way.append(slope * span)
        # how far noise alone could seem to take it this way (two of the places were spent drawing the line)
        strays = sum((v - mv - slope * (t - mt)) ** 2 for t, v in zip(ts, vs)) / (n - 2)
        could = span * math.sqrt(strays / vt)
        best = max(best, abs(slope * span) / could if could > 0 else (math.inf if slope else 0.0))
    return way, best


class TrackVetter:
    """Keeps false detections (a "car" on an empty road, a bush, a shadow) out of the system.

    A detection is shown and used only after its track has proved to be a real vehicle:
      - the box has a sane size and shape (not a sliver, not a thin strip),
      - the track has lasted `min_frames` frames (a false detection flickers for a frame or two),
      - the detector has been at least `min_conf` sure of it on average, and
      - it has gone somewhere: within `window_s` seconds it travelled `min_move` of its own width, steadily one
        way (see _went_somewhere). A box that only wobbles or drifts slowly (wind in the leaves, a changing
        shadow), shakes with the noise of a dark picture, or jumps between two dark spots taking turns never
        does that. A vehicle that has never moved is either parked, which is ignored anyway, or not a vehicle.
    Once confirmed, a track stays confirmed until it has been out of sight for `forget_s` seconds."""

    # A motorcycle is a small, thin box with a rider on it, and the model is less sure of it than of a car: at a
    # gate its average confidence is often 0.4 to 0.5, so with the car's 0.5 it was never confirmed. It still has to
    # last the frames and move like a vehicle, which is what keeps bushes and shadows out.
    MOTORCYCLE_CONF = 0.38
    # A vehicle the model is very sure of is confirmed sooner. A motorcycle crossing close to the camera is in view
    # for well under a second, about 8 frames at 11 fps; needing 4 to 6 of them in a row (and the tracker sometimes
    # numbering it anew while it moves fast up close) meant it was confirmed as it left, or never. A detection this
    # sure, that also moves like a vehicle, is no shadow or bush: three frames are enough (two were not: a ghost
    # "car" can be that sure for two frames before it vanishes, see FalseDetectionFilter in the tests).
    SURE_CONF = 0.7
    SURE_FRAMES = 3

    def __init__(self, min_conf=0.5, min_frames=4, min_move=0.25, min_box_px=30, max_aspect=5.0, forget_s=5.0,
                 window_s=1.5):
        self.min_conf, self.min_frames, self.min_move = min_conf, min_frames, min_move
        self.min_box_px, self.max_aspect, self.forget_s = min_box_px, max_aspect, forget_s
        self.window_s = window_s
        self._tracks = {}
        self.reasons = {}

    def _sane(self, box):
        w, h = box[2] - box[0], box[3] - box[1]
        if w < self.min_box_px or h < self.min_box_px:
            return False
        return 1.0 / self.max_aspect <= w / h <= self.max_aspect

    # Places it must have been seen at (in the last `window_s`) before its way is judged, when the model is not
    # sure of it (under SURE_CONF): from 4 to 6 places a box shaking in the dark lined up like a drive by chance
    # (most of the night ghosts that got through, in a simulation). About half a second.
    MOVE_SAMPLES = 7
    # Where it was in the middle third of the window, along the way from the first third to the last: at least
    # this share of the way from each end (a vehicle is about half way; something that jumped is at one end).
    STEADY_SHARE = 0.2
    # Sooner, from min_frames places, for one that clearly drives: half its own width (twice min_move), every step
    # forward. A motorcycle near the camera is in view for under a second, and the model is often under SURE_CONF
    # about it (0.4 to 0.5 at a gate): waiting for MOVE_SAMPLES would cost its speed (frames before a track is
    # confirmed are not measured). A ghost shaking by less than half its width cannot do this; the old test asked
    # only a quarter. And its way, against the noise in its places (as _T_NEEDED), at least FAST_T: a vehicle's
    # few places lie on a line (19 to 32 in a simulation); a shaking box's that happen to line up, about 7.
    FAST_SHARE = 0.5
    FAST_T = 12.0

    def _went_somewhere(self, recent, width, sure=False):
        """Whether the box has really gone somewhere in the last `window_s` seconds: `recent` is (time, x, y) of
        its middle. Seen at night (Dec 2026): "cars" in the dark trees and on a hanging white cloth, 44 to 51%
        sure. Measuring only how far the middle wandered (the old test) let such a box through if it shook with
        the picture's noise, jumped between two dark spots taking turns, or swayed in the wind: it wanders far
        without going anywhere. Now it must:
          - have travelled `min_move` of its width along the straight line that best follows it (least squares);
          - when the model is not `sure` of it: have gone further along that line, across or up and down, than
            the noise in its places could take it (a t-test on the line's slope, each way against its own noise,
            needing what noise reaches about once in a million windows: _T_NEEDED), so a shaking box's noise does
            not add up to a journey; and
          - have gone there steadily: the middles (medians) of the first, the middle and the last third of the
            window follow one another along the way, so a box that jumped once, or takes turns between two
            places, is not a vehicle driving (its middle third is at one end, not between them).
        A track the model is `sure` of is judged from 3 places (a motorcycle close to the camera is in view for
        well under a second); any other from MOVE_SAMPLES, or sooner if it clearly drives (_drives_off)."""
        n = len(recent)
        if not sure and n < self.MOVE_SAMPLES:
            return n >= 3 and self._drives_off(recent, width)
        if n < 3:
            return False
        way, beyond_noise = _line_t(recent)
        if way is None or math.hypot(way[0], way[1]) < self.min_move * width:
            return False
        if not sure and beyond_noise < _t_needed(n - 2):
            return False
        k = max(1, n // 3)
        mid = recent[k:n - k]
        if len(mid) % 2 == 0:
            mid = mid[:-1]                  # an odd count, so its middle is one of the places it really was
        a, b, c = _middle(recent[:k]), _middle(mid), _middle(recent[-k:])
        dx, dy = c[0] - a[0], c[1] - a[1]
        net = math.hypot(dx, dy)
        if net <= 0:
            return False
        first = ((b[0] - a[0]) * dx + (b[1] - a[1]) * dy) / net
        second = ((c[0] - b[0]) * dx + (c[1] - b[1]) * dy) / net
        return first >= self.STEADY_SHARE * net and second >= self.STEADY_SHARE * net

    def _drives_off(self, recent, width):
        """From a few places: it went FAST_SHARE of its width from the first to the last, and every step on the
        way went forward by a quarter to two and a half even steps (no step back, no standing still, no jump):
        a vehicle's steps are about even; a shaking box that happens to line up has some tiny, some huge."""
        n = len(recent)
        dx, dy = recent[-1][1] - recent[0][1], recent[-1][2] - recent[0][2]
        net = math.hypot(dx, dy)
        if net < self.FAST_SHARE * width:
            return False
        even = net / (n - 1)
        for p, q in zip(recent, recent[1:]):
            if not 0.25 * even <= ((q[1] - p[1]) * dx + (q[2] - p[2]) * dy) / net <= 2.5 * even:
                return False
        return _line_t(recent)[1] >= self.FAST_T

    def filter(self, detections, now=None):
        """The detections that belong to confirmed vehicles."""
        now = time.monotonic() if now is None else now
        kept = []
        # why each detection of this frame is not (yet) a confirmed vehicle, for the test boxes on the live feed
        # (show_raw_boxes); a confirmed one is not listed
        self.reasons = {}
        for d in detections:
            if not self._sane(d.box):
                w, h = d.box[2] - d.box[0], d.box[3] - d.box[1]
                self.reasons[d.track_id] = (f"too small ({min(w, h):.0f} px)" if min(w, h) < self.min_box_px
                                            else "odd shape")
                continue
            cx, cy = (d.box[0] + d.box[2]) / 2.0, (d.box[1] + d.box[3]) / 2.0
            st = self._tracks.get(d.track_id)
            if st is None:
                st = self._tracks[d.track_id] = {"n": 0, "conf": 0.0, "recent": [], "ok": False}
            st["n"] += 1
            st["conf"] += d.conf
            st["seen"] = now
            if not st["ok"]:
                recent = st["recent"]
                recent.append((now, cx, cy))
                while recent[0][0] < now - self.window_s:
                    recent.pop(0)
                need = min(self.min_conf, self.MOTORCYCLE_CONF) if d.name == "motorcycle" else self.min_conf
                avg = st["conf"] / st["n"]
                frames = min(self.min_frames, self.SURE_FRAMES) if avg >= self.SURE_CONF else self.min_frames
                if st["n"] < frames:
                    self.reasons[d.track_id] = f"seen {st['n']} of {frames} frames"
                elif avg < need:
                    self.reasons[d.track_id] = f"unsure ({avg:.0%}, needs {need:.0%})"
                else:
                    st["ok"] = self._went_somewhere(recent, d.box[2] - d.box[0], sure=avg >= self.SURE_CONF)
                    if st["ok"]:
                        st["recent"] = []
                    else:
                        self.reasons[d.track_id] = "not moving"
            if st["ok"]:
                kept.append(d)
        for k in [k for k, st in self._tracks.items() if now - st["seen"] > self.forget_s]:
            del self._tracks[k]
        return kept


def buffered_iou(a, b, buffer):
    """(See below. `buffer` may be one number, or one per box of `a`.)"""
    return _buffered_iou(a, b, buffer)


def _buffered_iou(a, b, buffer):
    """IoU of every box in `a` with every box in `b` (x1, y1, x2, y2 rows), each widened by `buffer` times its own
    width and height on every side first (the "buffered IoU" of the C-BIoU tracker, made for fast, irregular motion).
    Two boxes of one vehicle that moved most of its length between two frames barely overlap, or not at all; widened,
    they still do, while the nearest of several vehicles still overlaps most."""
    a = np.asarray(a, np.float32).reshape(-1, 4)
    b = np.asarray(b, np.float32).reshape(-1, 4)
    if not len(a) or not len(b):
        return np.zeros((len(a), len(b)), np.float32)
    def widen(x, k):
        w, h = x[:, 2] - x[:, 0], x[:, 3] - x[:, 1]
        return np.stack([x[:, 0] - k * w, x[:, 1] - k * h, x[:, 2] + k * w, x[:, 3] + k * h], 1)
    ka = np.broadcast_to(np.asarray(buffer, np.float32), (len(a),))
    a, b = widen(a, ka), widen(b, ka.mean() if ka.size else 0.0)
    iw = np.clip(np.minimum(a[:, None, 2], b[None, :, 2]) - np.maximum(a[:, None, 0], b[None, :, 0]), 0, None)
    ih = np.clip(np.minimum(a[:, None, 3], b[None, :, 3]) - np.maximum(a[:, None, 1], b[None, :, 1]), 0, None)
    inter = iw * ih
    area_a = (a[:, 2] - a[:, 0]) * (a[:, 3] - a[:, 1])
    area_b = (b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1])
    return inter / np.maximum(area_a[:, None] + area_b[None, :] - inter, 1e-6)


def use_half(device):
    """Half precision (FP16) on an NVIDIA card: the model runs about 1.5 to 2 times as fast for the same boxes
    (the RTX cards are built for it); never on the processor, where it is slower or not supported."""
    d = str(device).strip().lower()
    return d not in ("cpu", "mps", "") and not d.startswith("cpu")


def precision(device, half=True):
    """The model's precision setting for this version of Ultralytics: {"quantize": 16} where it has that setting
    (newer versions, which warn on every look that "half" is deprecated), {"half": True} on older ones, nothing on
    the processor or when half precision is off."""
    if not (half and use_half(device)):
        return {}
    try:
        from ultralytics.cfg import DEFAULT_CFG_DICT
        if "quantize" in DEFAULT_CFG_DICT:
            return {"quantize": 16}
    except Exception:  # noqa: BLE001 - an older version, or none (tests)
        pass
    return {"half": True}


def kind_groups(names):
    """The model's classes in two groups for the tracker: two wheels (-1: motorcycle) and four or more (+1: car,
    van, jeepney, multicab, bus, truck); 0 = either (a tricycle, which the model often sees as a motorcycle, and any
    other class). A box of one group never continues a track of the other."""
    groups = {}
    for i, n in (names.items() if isinstance(names, dict) else enumerate(names or ())):
        label = label_for(str(n))
        tricycle = any(w in str(n).lower() for w in ("tricycle", "trike", "pedicab"))
        groups[int(i)] = -1 if label == "motorcycle" else (0 if label is None or tricycle else 1)
    return groups


def _box_of(track):
    """A track's box as (x1, y1, x2, y2), in any version of Ultralytics' tracker."""
    if hasattr(track, "xyxy"):
        return track.xyxy
    tlwh = track.tlwh
    return (tlwh[0], tlwh[1], tlwh[0] + tlwh[2], tlwh[1] + tlwh[3])


def fast_tracker(buffer=0.6, track_buffer=30, frame_rate=30, groups=None, new_buffer=0.8):
    """Ultralytics' ByteTrack, made to keep fast vehicles. Out of the box it links a vehicle's boxes in two frames
    only when they overlap enough, and a new track's second box must overlap its first by about 60% when the
    detection is only 50% sure (the overlap is multiplied by the confidence). At the detector's 11 frames a second a
    2 m motorcycle at 40 km/h moves 0.5 m between frames: its boxes overlap too little, every frame starts a new
    track that is dropped on the next, and it is never seen, while cars (longer) were. Here the overlap is measured
    on widened boxes (buffered_iou), without multiplying by the confidence (how sure the model is says nothing about
    which vehicle a box belongs to). The Kalman filter still predicts each track's next place once it has moved."""
    from ultralytics.trackers.byte_tracker import BYTETracker
    try:
        from ultralytics.utils import IterableSimpleNamespace
    except ImportError:  # (older versions)
        from ultralytics.utils import IterableSimpleNamespace  # noqa: F811

    class FastByteTracker(BYTETracker):
        def get_dists(self, tracks, detections):
            if not tracks or not detections:
                return np.zeros((len(tracks), len(detections)), np.float32)
            # How far to look depends on how well the track's next place is known. A new track (its speed and
            # direction not known yet) is looked for widely (new_buffer). A moving one is looked for around the
            # Kalman filter's prediction, as widely as it moves in a frame (in its own widths): a slow one closely,
            # so two vehicles crossing or overtaking are not swapped; a fast one more widely, because the prediction
            # lags behind a fast vehicle for its first frames. Missed for a frame or two: more widely again.
            # (Tried on simulated crossings at 11 fps: with this, motorcycles are kept up to 100 km/h and 91% of the
            # frames of two vehicles crossing with missed and shaky detections are tracked, against 40% before.)
            ks = []
            for t in tracks:
                n = int(getattr(t, "tracklet_len", 0) or 0)
                missed = max(0, int(getattr(self, "frame_id", 0)) - int(getattr(t, "frame_id", 0)) - 1)
                if n < 2:
                    ks.append(new_buffer)
                    continue
                m = np.asarray(getattr(t, "mean", None) if getattr(t, "mean", None) is not None else np.zeros(8), float)
                width = max(1.0, float(m[2] * m[3])) if len(m) >= 6 else 1.0      # (state: x, y, aspect, height, ...)
                speed = float(np.hypot(m[4], m[5])) / width if len(m) >= 6 else 1.0
                ks.append(float(np.clip(0.15 + 0.6 * speed + 0.15 * missed, 0.15, buffer)))
            sim = np.stack([_buffered_iou([_box_of(t)], [_box_of(d) for d in detections], k)[0] for t, k in zip(tracks, ks)])
            # a motorcycle's box never continues a car's track, nor the other way round (a tricycle may be either)
            g = self.groups
            tk = np.array([g.get(int(getattr(t, "cls", -1)), 0) for t in tracks])
            dk = np.array([g.get(int(getattr(d, "cls", -1)), 0) for d in detections])
            clash = (tk[:, None] * dk[None, :]) < 0
            sim[clash] = 0.0
            return 1.0 - sim

    args = IterableSimpleNamespace(tracker_type="bytetrack", track_high_thresh=0.25, track_low_thresh=0.1,
                                   new_track_thresh=0.25, track_buffer=track_buffer, match_thresh=0.8,
                                   fuse_score=False)
    try:
        tracker = FastByteTracker(args, frame_rate=frame_rate)
    except TypeError:                     # newer versions take the frame rate from the settings only
        tracker = FastByteTracker(args)
    tracker.groups = dict(groups or {})
    return tracker


class YoloTracker:
    # Motorcycles are kept from this confidence (other vehicles from `conf`): small, thin and often half hidden
    # by their rider, the model is less sure of them than of cars. The track still has to prove itself (TrackVetter:
    # several frames, moving, 38% on average for a motorcycle), so a passing shadow does not become one.
    MOTORCYCLE_FIRST_CUT = 0.25

    def __init__(self, weights="yolo11s.pt", device="0", imgsz=1280, conf=0.35, iou=0.5,
                 classes=(2, 3, 5, 7), tracker="fast", low_light_luma=0.0, vetter=None, half=True):
        try:
            from ultralytics import YOLO
        except ImportError as exc:
            raise RuntimeError("Install the detector packages first: pip install -r requirements.txt") from exc
        self.model = YOLO(weights)
        self.low_light_luma = low_light_luma
        # The vehicle kinds are picked by name, not by number. The numbers in vehicle_classes (2, 3, 5, 7) are the
        # COCO model's car, motorcycle, bus and truck; a model trained on RoadSense's own classes numbers them
        # differently (there 3 is a tricycle and 4 the motorcycle), and with the COCO numbers it never saw a
        # motorcycle. Every class of the model whose name is a vehicle kind is used, whatever the numbers say.
        names = getattr(self.model, "names", None) or {}
        by_name = sorted(i for i, n in (names.items() if isinstance(names, dict) else enumerate(names)) if label_for(str(n)))
        if by_name:
            if list(classes) and sorted(classes) != by_name:
                import logging
                logging.getLogger(__name__).info(
                    "Vehicle classes taken by name from the model: %s (the numbers in the settings, %s, are not used)",
                    ", ".join(f"{i} {names[i]}" for i in by_name), list(classes))
            classes = by_name
        self.last_raw = []
        self.vetter = vetter       # TrackVetter: keeps false detections out; None = trust every detection
        # an empty list means every class of the model (a model trained on RoadSense vehicle classes)
        # agnostic_nms: one vehicle seen as both "car" and "truck" in the same frame is one box, not two. Without it
        # both boxes survive (the overlap check only merges boxes of the same kind), become two tracks, and one
        # vehicle is measured and reported twice.
        self.kw = dict(conf=conf, iou=iou, imgsz=imgsz, classes=list(classes) or None, device=device,
                       tracker=tracker, persist=True, verbose=False, agnostic_nms=True, **precision(device, half))
        # "fast" (the default): the model finds the vehicles, and RoadSense's own tracker (fast_tracker) links them
        # from frame to frame, so fast vehicles keep their track. A tracker file such as "bytetrack.yaml" uses
        # Ultralytics' own tracking instead, as before.
        self.conf = conf
        self._fast = None                  # the tracker itself, made on the first frame
        self._fast_on = False
        self._moto = set()
        if str(tracker).lower() in ("fast", "roadsense", ""):
            self._fast_on = True
            self._groups = kind_groups(names)
            self._moto = {int(i) for i, n in (names.items() if isinstance(names, dict) else enumerate(names))
                          if label_for(str(n)) == "motorcycle"}
            first_cut = min(conf, self.MOTORCYCLE_FIRST_CUT) if self._moto else conf
            self._predict_kw = {k: v for k, v in self.kw.items() if k not in ("tracker", "persist")}
            self._predict_kw["conf"] = first_cut

    def warm(self, shape=(1296, 2304)):
        """One look at a blank picture of the camera's shape, at start-up: the model takes all the graphics memory
        it works with now, before the live feed's video encoder (NVENC) takes its share of the card. Started the
        other way round, both reached for the memory at once and the model ran out (CUDA out of memory). A blank
        picture has no vehicles in it, so the tracker is left as it was."""
        import numpy as np
        self.track(np.zeros((int(shape[0]), int(shape[1]), 3), np.uint8))

    def _fast_track(self, frame):
        """(ids, boxes, confidences, classes, names) of this frame's vehicles, found by the model and numbered by
        RoadSense's own tracker."""
        if self._fast is None:
            self._fast = fast_tracker(groups=self._groups)
        result = self.model.predict(frame, **self._predict_kw)[0]
        det = result.boxes.cpu().numpy()
        if len(det) and self._moto:
            # motorcycles from MOTORCYCLE_FIRST_CUT, everything else from conf
            cls = det.cls.astype(int)
            need = np.where(np.isin(cls, list(self._moto)), min(self.conf, self.MOTORCYCLE_FIRST_CUT), self.conf)
            det = det[det.conf >= need]
        rows = self._fast.update(det, frame)
        if rows is None or not len(rows):
            return [], [], [], [], result.names
        rows = np.asarray(rows)
        return (rows[:, 4].astype(int).tolist(), rows[:, :4].tolist(), rows[:, 5].tolist(),
                rows[:, 6].astype(int).tolist(), result.names)

    def track(self, frame):
        frame = enhance_for_detection(frame, self.low_light_luma)
        self.last_raw = []
        if self._fast_on:
            ids, xyxy, confs, classes, names = self._fast_track(frame)
            if not ids:
                if self.vetter:
                    self.vetter.filter([])     # lets tracks that disappeared be forgotten
                return []
        else:
            result = self.model.track(frame, **self.kw)[0]
            boxes = result.boxes
            if boxes is None or boxes.id is None:
                if self.vetter:
                    self.vetter.filter([])         # lets tracks that disappeared be forgotten
                return []
            ids = boxes.id.int().cpu().tolist()
            xyxy = boxes.xyxy.cpu().tolist()
            confs = boxes.conf.cpu().tolist()
            classes = boxes.cls.int().cpu().tolist()
            names = result.names
        found = []
        for i, b, c, k in zip(ids, xyxy, confs, classes):
            label = label_for(names.get(k, str(k)))
            if label is not None:          # drop anything the model sees that is not a vehicle type
                found.append(Detection(i, tuple(b), c, k, label))
        self.last_raw = found          # everything the model saw this frame, before the checks (show_raw_boxes)
        return self.vetter.filter(found) if self.vetter else found

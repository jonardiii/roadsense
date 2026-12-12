"""YOLO11 vehicle detection with tracking. Each vehicle keeps one ID across frames."""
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


class TrackVetter:
    """Keeps false detections (a "car" on an empty road, a bush, a shadow) out of the system.

    A detection is shown and used only after its track has proved to be a real vehicle:
      - the box has a sane size and shape (not a sliver, not a thin strip),
      - the track has lasted `min_frames` frames (a false detection flickers for a frame or two),
      - the detector has been at least `min_conf` sure of it on average, and
      - it has moved: within `window_s` seconds its position changed by `min_move` of its own width. A box
        that only wobbles or drifts slowly (wind in the leaves, a changing shadow) never does that. A vehicle
        that has never moved is either parked, which is ignored anyway, or not a vehicle at all.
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
                    xs, ys = [r[1] for r in recent], [r[2] for r in recent]
                    spread = max(max(xs) - min(xs), max(ys) - min(ys))
                    st["ok"] = spread >= self.min_move * (d.box[2] - d.box[0])
                    if st["ok"]:
                        st["recent"] = []
                    else:
                        self.reasons[d.track_id] = "not moving"
            if st["ok"]:
                kept.append(d)
        for k in [k for k, st in self._tracks.items() if now - st["seen"] > self.forget_s]:
            del self._tracks[k]
        return kept


class YoloTracker:
    def __init__(self, weights="yolo11s.pt", device="0", imgsz=1280, conf=0.35, iou=0.5,
                 classes=(2, 3, 5, 7), tracker="bytetrack.yaml", low_light_luma=0.0, vetter=None):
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
                       tracker=tracker, persist=True, verbose=False, agnostic_nms=True)

    def warm(self, shape=(1296, 2304)):
        """One look at a blank picture of the camera's shape, at start-up: the model takes all the graphics memory
        it works with now, before the live feed's video encoder (NVENC) takes its share of the card. Started the
        other way round, both reached for the memory at once and the model ran out (CUDA out of memory). A blank
        picture has no vehicles in it, so the tracker is left as it was."""
        import numpy as np
        self.track(np.zeros((int(shape[0]), int(shape[1]), 3), np.uint8))

    def track(self, frame):
        result = self.model.track(enhance_for_detection(frame, self.low_light_luma), **self.kw)[0]
        boxes = result.boxes
        self.last_raw = []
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

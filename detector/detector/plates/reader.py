"""Plate reader used by the pipeline: for each tracked vehicle, find the plate on some frames,
read it, keep every reading, and vote when the vehicle has been measured."""
import logging
import time

from . import formats
from .ocr import sharpness
from .voting import PlateVote

log = logging.getLogger("roadsense.plates")


class PlateDetector:
    """YOLO model trained to find licence plates (see train_plate_model.py)."""

    def __init__(self, weights, device="0", imgsz=640, conf=0.3, half=True):
        try:
            from ultralytics import YOLO
        except ImportError as exc:
            raise RuntimeError("Install the detector packages first: pip install -r requirements.txt") from exc
        self.model = YOLO(weights)
        from detector.tracker import precision
        self.kw = dict(conf=conf, imgsz=imgsz, device=device, verbose=False, **precision(device, half))

    def warm(self):
        """One look at a blank picture at start-up, so the plate model takes its graphics memory early (see
        YoloTracker.warm)."""
        import numpy as np
        self.model.predict(np.zeros((self.kw["imgsz"], self.kw["imgsz"], 3), np.uint8), **self.kw)

    def detect(self, image):
        """The most confident plate in the image as ((x1, y1, x2, y2), confidence), or None."""
        found = self.candidates(image, max_n=1)
        return found[0] if found else None

    def candidates(self, image, max_n=3):
        """Up to max_n plate-like boxes, most confident first, as [((x1, y1, x2, y2), confidence), ...].

        Boxes whose shape cannot be a plate (a round sticker, a long thin exhaust pipe) are dropped."""
        result = self.model.predict(image, **self.kw)[0]
        if result.boxes is None or len(result.boxes) == 0:
            return []
        order = result.boxes.conf.argsort(descending=True).tolist()
        out = []
        for i in order:
            box = tuple(result.boxes.xyxy[i].tolist())
            if plausible_shape(box):
                out.append((box, float(result.boxes.conf[i])))
            if len(out) >= max_n:
                break
        return out


def plausible_shape(box, lowest=1.1, highest=5.0):
    """True if width / height looks like a licence plate (cars about 2:1, motorcycles about 1.3:1)."""
    x1, y1, x2, y2 = box
    w, h = x2 - x1, y2 - y1
    return h > 0 and w > 0 and lowest <= w / h <= highest


def crop_plate(image, box):
    x1, y1, x2, y2 = box
    pad = int(0.06 * (x2 - x1))
    h, w = image.shape[:2]
    return image[max(0, int(y1) - pad):min(h, int(y2) + pad), max(0, int(x1) - pad):min(w, int(x2) + pad)]


def find_candidates(detector, image, max_n=3):
    """Candidate plate boxes from any detector (older ones only have detect())."""
    if hasattr(detector, "candidates"):
        return detector.candidates(image, max_n)
    hit = detector.detect(image)
    return [hit] if hit else []


def read_best(detector, ocr, image, max_n=3, keep=None):
    """Try the plate candidates in order of confidence; stop at the first whose text is a valid plate.

    A muffler or sticker can score higher than the real plate, but its text is rarely a valid plate,
    so the next candidate gets its turn. If none reads as a valid plate, the most confident
    candidate's reading is returned. keep(crop, box) may reject a candidate before it is read.

    Returns None, or a dict with box, plate_conf, crop, raw, text (format-corrected), ocr_conf, valid."""
    fallback = None
    for box, plate_conf in find_candidates(detector, image, max_n):
        crop = crop_plate(image, box)
        if crop.size == 0 or (keep is not None and not keep(crop, box)):
            continue
        out = ocr.read(crop)
        raw, ocr_conf = out if out else ("", 0.0)
        text = formats.correct(raw)[0] if raw else ""
        item = dict(box=box, plate_conf=plate_conf, crop=crop, raw=raw, text=text,
                    ocr_conf=ocr_conf, valid=bool(text) and formats.is_valid_format(text))
        if item["valid"]:
            return item
        if fallback is None:
            fallback = item
    return fallback



def follow(plate_box, then, now):
    """A plate's box moved with its vehicle: `then` is where the vehicle was when its plate was found at
    `plate_box`, `now` where it is now. The plate keeps its place on the vehicle (as a share of the vehicle's width
    and height, so it also grows as the vehicle comes closer). Unchanged without both vehicle boxes."""
    if plate_box is None or then is None or now is None:
        return plate_box
    tw, th = float(then[2] - then[0]), float(then[3] - then[1])
    if tw <= 0 or th <= 0:
        return plate_box
    sx, sy = (now[2] - now[0]) / tw, (now[3] - now[1]) / th
    return (int(round(now[0] + (plate_box[0] - then[0]) * sx)), int(round(now[1] + (plate_box[1] - then[1]) * sy)),
            int(round(now[0] + (plate_box[2] - then[0]) * sx)), int(round(now[1] + (plate_box[3] - then[1]) * sy)))

class PlateReader:
    def __init__(self, detector, ocr, verified=(), min_confidence=0.6, every_n_frames=2,
                 max_reads=15, max_attempts=45, min_vehicle_width=120, min_plate_width=50,
                 min_sharpness=25.0, max_candidates=3, require_valid_format=False, min_reads=1):
        self.max_candidates = max_candidates
        self.min_reads = max(1, int(min_reads))   # frames that must have read the plate before it is sent
        self.require_valid_format = require_valid_format
        self.detector = detector
        self.ocr = ocr
        self.min_confidence = min_confidence
        self.every_n = max(1, every_n_frames)
        self.max_reads = max_reads
        self.max_attempts = max_attempts            # caps the work spent on one vehicle
        self.min_vehicle_width = min_vehicle_width  # far-away vehicles are too small to read
        self.min_plate_width = min_plate_width
        self.min_sharpness = min_sharpness
        self._verified = set(verified)
        self._votes, self._frames, self._attempts = {}, {}, {}
        self._boxes = {}   # track id -> where the plate was last seen, for the live picture
        self._box_on = {}  # track id -> where the vehicle was then: the plate's box moves with the vehicle after it
        # The plate camera (a second, zoomed-in lens such as the Tapo C246D's telephoto one, see platecam.py) reads
        # the same vehicles closer up. Its readings join the same vote; its own counters and its best close-up are
        # kept apart, because its pictures and boxes are of the other camera.
        self._close_frames, self._close_attempts = {}, {}
        self._close = {}   # track id -> (quality, close-up picture, vehicle box, plate box) of its best reading
        self._close_boxes = {}   # track id -> where the plate camera last saw its plate, for its live picture
        self._close_on = {}      # track id -> where the vehicle was on its picture then
        self.close_every_n = 1                      # the plate camera sees a vehicle only briefly: every frame
        # A plate that is sure (this many frames agree, read with at least this confidence) is not read again: a
        # vehicle waiting at the gate was otherwise read on every other frame for its whole wait, with one camera or
        # two. Its photo, plate box and close-up stay as they were.
        self.settled_reads, self.settled_conf = 6, 0.93
        self._failures, self._failed_at = 0, 0.0

    def set_verified(self, plates):
        self._verified = set(plates or ())

    def observe(self, track_id, image, box):
        """Read the plate of one vehicle on this frame (on some frames). A failure here (an odd crop the reader
        chokes on, a GPU hiccup) only skips this reading: the vehicle's speed is measured on the same frame and
        must never be lost because of the plate."""
        try:
            self._observe(track_id, image, box)
            self._failures = 0
        except Exception:  # noqa: BLE001
            self._failures += 1
            now = time.monotonic()
            if self._failures == 1 or now - self._failed_at >= 60:
                self._failed_at = now
                log.exception("Plate reading failed (%d time(s) in a row). Speeds are still measured.",
                              self._failures)

    def observe_close(self, track_id, image, box):
        """Read the plate of one vehicle (numbered as on the main camera) on a frame of the plate camera."""
        try:
            self._observe(track_id, image, box, close=True)
            self._failures = 0
        except Exception:  # noqa: BLE001
            self._failures += 1
            now = time.monotonic()
            if self._failures == 1 or now - self._failed_at >= 60:
                self._failed_at = now
                log.exception("Plate reading on the plate camera failed (%d time(s) in a row). Speeds are still "
                              "measured.", self._failures)

    def settled(self, track_id):
        """Whether this vehicle's plate is sure enough that reading it again would only cost time."""
        vote = self._votes.get(track_id)
        c = vote.consensus(self._verified) if vote else None
        return (bool(c) and c.n_reads >= self.settled_reads and c.confidence >= self.settled_conf
                and (c.verified or formats.is_valid_format(c.text)))

    def _observe(self, track_id, image, box, close=False):
        frames, attempts = (self._close_frames, self._close_attempts) if close else (self._frames, self._attempts)
        every = self.close_every_n if close else self.every_n
        n = frames.get(track_id, 0)
        frames[track_id] = n + 1
        if n % every or attempts.get(track_id, 0) >= self.max_attempts or self.settled(track_id):
            return
        x1, y1, x2, y2 = (int(v) for v in box)
        width, height = x2 - x1, y2 - y1
        # a motorcycle is narrow but about as tall as a car: its height counts too, so it is not left out as
        # "too far away" at a distance where a car's plate is read
        if max(width, height) < self.min_vehicle_width:
            return
        attempts[track_id] = attempts.get(track_id, 0) + 1

        # Plates sit in the lower part of a vehicle, so search there.
        ih, iw = image.shape[:2]
        top = max(0, y1 + int(0.35 * height))
        region = image[top:min(ih, y2), max(0, x1):min(iw, x2)]
        if region.size == 0:
            return
        def usable(crop, box):
            return box[2] - box[0] >= self.min_plate_width and sharpness(crop) >= self.min_sharpness

        item = read_best(self.detector, self.ocr, region, self.max_candidates, keep=usable)
        if not item or not item["raw"]:
            return
        pb = item["box"]
        plate_box = (max(0, x1) + int(pb[0]), top + int(pb[1]), max(0, x1) + int(pb[2]), top + int(pb[3]))
        if close:
            self._close_boxes[track_id], self._close_on[track_id] = plate_box, tuple(box)
        else:
            self._boxes[track_id], self._box_on[track_id] = plate_box, tuple(box)
        text, conf, plate_w = item["raw"], item["ocr_conf"], item["box"][2] - item["box"][0]
        sharp, plate_conf = sharpness(item["crop"]), item["plate_conf"]
        # How much to trust this frame: a larger, sharper, surely-a-plate view counts for more.
        quality = min(1.0, plate_w / 140.0) * min(1.0, 0.4 + sharp / 150.0) * plate_conf
        added = self._votes.setdefault(track_id, PlateVote(self.max_reads)).add(text, conf, quality)
        if close and added:
            score = quality * conf * (1.2 if item["valid"] else 1.0)
            if track_id not in self._close or score > self._close[track_id][0]:
                # only the part around the vehicle is kept (a whole camera frame is 9 MB), boxes moved to match
                mx, my = int(0.25 * width), int(0.15 * height)
                cx1, cy1 = max(0, x1 - mx), max(0, y1 - my)
                crop = image[cy1:min(ih, y2 + my), cx1:min(iw, x2 + mx)].copy()
                self._close[track_id] = (score, crop, (x1 - cx1, y1 - cy1, x2 - cx1, y2 - cy1),
                                         (plate_box[0] - cx1, plate_box[1] - cy1, plate_box[2] - cx1, plate_box[3] - cy1))

    def guess(self, track_id):
        """Best plate so far and its confidence, even if too low to use."""
        vote = self._votes.get(track_id)
        c = vote.consensus(self._verified) if vote else None
        return (c.text, c.confidence) if c else (None, None)

    def accepted(self, track_id):
        """False when the reading is not in any Philippine plate format and no registered plate backs
        it up. A sticker or a sign on a truck can read as clear text, but it is not a plate."""
        if not self.require_valid_format:
            return True
        vote = self._votes.get(track_id)
        c = vote.consensus(self._verified) if vote else None
        return bool(c) and (c.verified or formats.is_valid_format(c.text))

    def visible(self, track_id, now_box=None):
        """(box, text, confidence) to draw on the live picture, only for readings that would be sent. The box is
        None when only the plate camera has read the plate (its box is on the other camera's picture). With
        `now_box`, where the vehicle is now, the box is where its plate is now: a plate is not read again once it is
        sure, and its box was left behind where it was last read while the vehicle drove on."""
        box = follow(self._boxes.get(track_id), self._box_on.get(track_id), now_box)
        text, conf = self.guess(track_id)
        if not text or not self.accepted(track_id) or conf < self.min_confidence:
            return None   # a doubtful reading is not drawn: it would only mislead
        if not box and track_id not in self._close:
            return None
        return box, text, conf

    def visible_close(self, track_id, now_box=None):
        """(box on the plate camera's picture or None, text, confidence) to draw on the plate camera's live
        picture, only for readings that would be sent (whichever camera read them). `now_box` as in visible()."""
        text, conf = self.guess(track_id)
        if not text or not self.accepted(track_id) or conf < self.min_confidence:
            return None
        return follow(self._close_boxes.get(track_id), self._close_on.get(track_id), now_box), text, conf

    def close_view(self, track_id):
        """The plate camera's best view of this vehicle: (picture, vehicle box, plate box), or None."""
        c = self._close.get(track_id)
        return c[1:] if c else None

    def result(self, track_id):
        """(plate, confidence) if confident enough to send, otherwise (None, confidence)."""
        text, conf = self.guess(track_id)
        if text is None:
            return None, None
        if not self.accepted(track_id):
            log.info("Track %s: %s is not a Philippine plate format. Sending without a plate.", track_id, text)
            return None, conf
        vote = self._votes.get(track_id)
        reads = vote.consensus(self._verified).n_reads if vote else 0
        if reads < self.min_reads:
            # one frame can misread a character and text the wrong driver: the photo shows the guess instead
            log.info("Track %s: plate %s read on only %d frame(s). Sending without a plate.", track_id, text, reads)
            return None, conf
        if conf >= self.min_confidence:
            return text, conf
        log.info("Track %s: plate unclear (best guess %s, %.2f). Sending without a plate.",
                 track_id, text, conf)
        return None, conf

    def reads(self, track_id):
        """On how many frames the plate as sent was read (the website checks a plate read on fewer than two)."""
        vote = self._votes.get(track_id)
        c = vote.consensus(self._verified) if vote else None
        return c.n_reads if c else 0

    def last_box(self, track_id):
        """(x1, y1, x2, y2) of the plate most recently found on this vehicle, in picture pixels."""
        return self._boxes.get(track_id)

    def forget(self, track_id):
        for d in (self._votes, self._frames, self._attempts, self._boxes, self._box_on, self._close_frames,
                  self._close_attempts, self._close, self._close_boxes, self._close_on):
            d.pop(track_id, None)

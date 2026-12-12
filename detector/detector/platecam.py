"""The plate camera: a second, zoomed-in view of the same road, only for reading plates.

The Tapo C246D has two lenses in one body, each with its own RTSP stream: a wide one (stream1, 2.8 mm) that sees the
whole road, and a telephoto one (stream6, 6 mm) that sees about twice as close. The wide lens is the main camera: it
finds, tracks and times every vehicle, as with one camera. The telephoto lens is aimed at the spot where vehicles pass
nearest, inside the wide view, and is used only to read plates: a motorcycle's small plate there has about twice the
pixels each way.

The two have to agree on which vehicle is which. That is done by place and time:
  1. Where the plate camera looks, inside the main camera's picture, is found by matching the two pictures (the
     same kerb, gate and markings seen by both; done again every minute in the background, so a lens that was nudged
     is followed). If that fails, `plate_cam_area` (a rectangle on the main picture, set by hand) is used instead.
  2. Each vehicle the plate camera sees is placed on the main picture with that, at the same moment, and given the
     number of the main camera's vehicle in that place. With no match of the views, a vehicle is linked only when
     the main camera has exactly one vehicle in view.
  3. Its plate readings then join the same vote as the main camera's own (plates/reader.py). The violation, its
     speed and its photo stay the main camera's; the best close-up is added to the photo.

A vehicle that cannot be linked surely is not linked: its plate is then read by the main camera alone, as before.
Both streams can also be two recorded video files (one from each lens, started together) for testing.
"""
import collections
import logging
import threading
import time

import cv2
import numpy as np

from .video import FrameSource

log = logging.getLogger("roadsense.platecam")

CORNERS = lambda w, h: np.float32([[0, 0], [w, 0], [w, h], [0, h]]).reshape(-1, 1, 2)   # noqa: E731


def _gray(image, width):
    scale = min(1.0, float(width) / image.shape[1])
    small = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else image
    return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), scale


def find_view(plate_image, main_image, min_inliers=20):
    """Where the plate camera's picture lies in the main camera's picture.

    Returns (H, inliers): H maps plate-camera pixels to main-camera pixels (a 3x3 homography); or None when the
    pictures could not be matched (a lens covered, night with little detail, or the two not looking at the same place).
    """
    g1, s1 = _gray(plate_image, 960)
    g2, s2 = _gray(main_image, 1600)
    if hasattr(cv2, "SIFT_create"):
        feat, norm = cv2.SIFT_create(nfeatures=4000), cv2.NORM_L2
    else:                                            # (very old OpenCV)
        feat, norm = cv2.ORB_create(nfeatures=5000), cv2.NORM_HAMMING
    k1, d1 = feat.detectAndCompute(g1, None)
    k2, d2 = feat.detectAndCompute(g2, None)
    if d1 is None or d2 is None or len(k1) < min_inliers or len(k2) < min_inliers:
        return None
    pairs = cv2.BFMatcher(norm).knnMatch(d1, d2, k=2)
    good = [p[0] for p in pairs if len(p) == 2 and p[0].distance < 0.75 * p[1].distance]
    if len(good) < min_inliers:
        return None
    src = np.float32([k1[m.queryIdx].pt for m in good]).reshape(-1, 1, 2) / s1
    dst = np.float32([k2[m.trainIdx].pt for m in good]).reshape(-1, 1, 2) / s2
    H, mask = cv2.findHomography(src, dst, cv2.RANSAC, 4.0 / s2)
    if H is None or mask is None or int(mask.sum()) < min_inliers:
        return None
    if not sane(H, plate_image.shape, main_image.shape):
        return None
    return H, int(mask.sum())


def sane(H, plate_shape, main_shape):
    """The plate camera's outline on the main picture is a believable one: a convex four-sided shape, not twisted,
    covering a sensible share of the picture and mostly inside it."""
    h, w = plate_shape[:2]
    mh, mw = main_shape[:2]
    try:
        q = cv2.perspectiveTransform(CORNERS(w, h), H).reshape(-1, 2)
    except cv2.error:
        return False
    if not np.all(np.isfinite(q)) or not cv2.isContourConvex(q.astype(np.float32)):
        return False
    area = cv2.contourArea(q.astype(np.float32))
    # (up to the whole picture and a little more: a test with one camera's stream used as both sees the same view)
    if not 0.01 * mw * mh <= area <= 1.15 * mw * mh:
        return False
    cx, cy = q[:, 0].mean(), q[:, 1].mean()
    return -0.1 * mw <= cx <= 1.1 * mw and -0.1 * mh <= cy <= 1.1 * mh


def view_from_area(area, plate_shape, main_shape):
    """H for a rectangle set by hand: area = [x1, y1, x2, y2] as shares (0 to 1) of the main picture."""
    h, w = plate_shape[:2]
    mh, mw = main_shape[:2]
    x1, y1, x2, y2 = (float(v) for v in area)
    sx, sy = (x2 - x1) * mw / w, (y2 - y1) * mh / h
    return np.array([[sx, 0, x1 * mw], [0, sy, y1 * mh], [0, 0, 1]], dtype=np.float64)


def map_box(H, box):
    """A plate-camera box as a box on the main picture (the box around its four mapped corners)."""
    x1, y1, x2, y2 = box
    pts = cv2.perspectiveTransform(np.float32([[x1, y1], [x2, y1], [x2, y2], [x1, y2]]).reshape(-1, 1, 2), H)
    pts = pts.reshape(-1, 2)
    return float(pts[:, 0].min()), float(pts[:, 1].min()), float(pts[:, 0].max()), float(pts[:, 1].max())


def outline(H, plate_shape):
    """The plate camera's view as four points on the main picture."""
    h, w = plate_shape[:2]
    return cv2.perspectiveTransform(CORNERS(w, h), H).reshape(-1, 2)


def _overlap(a, b):
    """How well two boxes agree: the shared area over the smaller box (a box seen from a little later or earlier
    is shifted, and one of the two may be cut by the edge of the plate camera's view)."""
    iw = min(a[2], b[2]) - max(a[0], b[0])
    ih = min(a[3], b[3]) - max(a[1], b[1])
    if iw <= 0 or ih <= 0:
        return 0.0
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return iw * ih / small if small > 0 else 0.0


class TrackLog:
    """Where each vehicle of the main camera was, frame by frame, for the last few seconds."""

    def __init__(self, keep_s=4.0):
        self.keep_s = keep_s
        self._log = collections.deque()      # (t, [(track id, box), ...])

    def add(self, t, tracks):
        self._log.append((t, [(d.track_id, tuple(d.box)) for d in tracks]))
        while self._log and t - self._log[0][0] > self.keep_s:
            self._log.popleft()

    def latest_t(self):
        return self._log[-1][0] if self._log else None

    def at(self, t, max_gap_s):
        """The vehicles in the main picture nearest in time to t, or None when no frame is that close."""
        best = min(self._log, key=lambda e: abs(e[0] - t), default=None)
        if best is None or abs(best[0] - t) > max_gap_s:
            return None
        return best[1]


def link(mapped, main_tracks, min_overlap=0.35, margin=0.15):
    """The main camera's vehicle at the place of `mapped` (a plate-camera box already placed on the main picture),
    or None when no vehicle, or more than one, could be it."""
    scores = sorted(((_overlap(mapped, box), tid) for tid, box in main_tracks), reverse=True)
    if not scores or scores[0][0] < min_overlap:
        return None
    if len(scores) > 1 and scores[0][0] - scores[1][0] < margin:
        return None                       # two vehicles in about the same place: cannot tell which
    return scores[0][1]


class PlateCamera:
    def __init__(self, source, tracker, reader, area=None, lag_s=0.0, max_gap_s=0.35, refind_s=60.0,
                 camera_audio_off=True, opener=None, every_n=1, only_when_needed=False):
        self.source = FrameSource(source, camera_audio_off=camera_audio_off, opener=opener)
        self.is_file = self.source.is_file
        self.tracker = tracker               # its own YoloTracker (its own track numbers)
        self.reader = reader                 # the main PlateReader: readings go into the same vote
        self.area = list(area) if area else None
        self.lag_s = lag_s                   # added to the plate camera's times to put them on the main camera's
        self.max_gap_s = max_gap_s
        self.refind_s = refind_s
        # Less work, so the main camera keeps its speed: look for vehicles on only every Nth plate-camera picture,
        # and only while the main camera has a vehicle where the plate camera looks (most of the time the road is
        # empty and the second detection would only cost time).
        self.every_n = max(1, int(every_n))
        self.only_when_needed = only_when_needed
        self._n = 0
        self._misses = 0                     # failed matches in a row: wait longer each time (5, 10, 20, 40, 60 s)
        self.H, self.how = None, None        # plate pixels -> main pixels; "matched" or "set by hand"
        self._find_busy, self._next_find, self._found = False, 0.0, None
        self._shape = None
        self._queue = collections.deque(maxlen=45)
        self._pending = None                 # (files) the next frame, read ahead
        self._gen = None
        self._links = {}                     # plate-camera track id -> Counter of main-camera track ids
        self._link_seen = {}
        self._labels = {}                    # plate-camera track id -> main-camera track id, for its picture
        self.picture = None                  # its newest picture with boxes, for the live feed
        self.picture_at = None
        self.stats = {"frames": 0, "linked": 0}
        self._shots = collections.deque()    # (wall-clock time, smaller picture) twice a second, for evidence photos
        self._shot_at = -1e18

    # ---- the stream ----
    def start(self):
        if self.is_file:
            self._gen = self.source.frames()
            return self
        def run():
            for frame in self.source.frames():
                self._queue.append(frame)
        threading.Thread(target=run, name="roadsense-platecam", daemon=True).start()
        return self

    def connected(self):
        return self.is_file or self.source.connected

    def close(self):
        self.source.close()

    def _next_frame(self, main_t):
        """The newest plate-camera frame taken by the time of the main camera's frame (older ones are skipped: the
        plate camera is read at most once per main-camera frame)."""
        until = main_t - self.lag_s + 0.02
        if self.is_file:
            got = None
            while True:
                if self._pending is None:
                    self._pending = next(self._gen, None)
                    if self._pending is None:
                        return got
                if self._pending.t > until:
                    return got
                got, self._pending = self._pending, None
        got = None
        while self._queue and self._queue[0].t <= until:
            got = self._queue.popleft()
        while self._queue and self._queue[0].t < main_t - self.lag_s - 2.0:   # far behind: drop
            self._queue.popleft()
        return got

    # ---- where it looks ----
    def _find(self, plate_image, main_image):
        """Match the two pictures again, in the background (it takes a moment of processor time)."""
        if self._find_busy:
            return
        self._find_busy = True
        a, b = plate_image.copy(), main_image.copy()

        def run():
            try:
                self._found = find_view(a, b)
            except Exception:  # noqa: BLE001 - the last good match, or the hand-set area, stays in use
                log.exception("Could not match the plate camera's view to the main camera's")
                self._found = None
            finally:
                self._find_busy = False
        if self.is_file:
            run()
        else:
            threading.Thread(target=run, name="roadsense-platecam-find", daemon=True).start()

    def _use_found(self, plate_shape, main_shape):
        found, self._found = self._found, None
        if found is not None:
            H, inliers = found
            if self.H is not None and self.how == "matched":
                moved = np.abs(outline(H, plate_shape) - outline(self.H, plate_shape)).max()
                if moved > 0.03 * main_shape[1]:
                    log.warning("The plate camera now looks at a different spot (moved about %.0f px on the main "
                                "picture). Following it.", moved)
            elif self.how != "matched":
                log.info("Found where the plate camera looks in the main picture (%d matching points).", inliers)
            self.H, self.how = H, "matched"
            self._misses = 0
        elif self.H is None and self.area:
            self.H, self.how = view_from_area(self.area, plate_shape, main_shape), "set by hand"
            log.info("Using plate_cam_area for where the plate camera looks (the pictures could not be matched).")

    # ---- each frame ----
    def step(self, track_log, main_t, main_image, wall=None):
        """Read plates on the plate camera's picture taken at about the time of the main camera's frame `main_t`
        (`wall`: that frame's date and time, to keep pictures for the evidence photos)."""
        frame = self._next_frame(main_t)
        if frame is None:
            return False
        image = frame.image
        self._shape = image.shape
        self._last_index = frame.index
        now = time.monotonic()
        if main_image is not None and now >= self._next_find:
            # not matched yet: try again soon (a passing truck may have hidden the road), then less often, as the
            # matching takes processor time; matched: once a minute
            wait = self.refind_s if self.how == "matched" else min(self.refind_s, 5.0 * 2 ** min(self._misses, 4))
            self._next_find = now + wait
            if self.how != "matched":
                self._misses += 1
            self._find(image, main_image)
        if main_image is not None:
            self._use_found(image.shape, main_image.shape)
        main = track_log.at(frame.t + self.lag_s, self.max_gap_s)
        self._n += 1
        worth = self._worth_looking(main, image.shape)
        if not worth or self._n % self.every_n:
            # nothing to read now: the picture is kept for the live feed without a second detection (with a vehicle
            # there, the last picture with its boxes stays up until the next search)
            if not worth:
                self.picture = image
            self.picture_at = now
            self.stats["skipped"] = self.stats.get("skipped", 0) + 1
            self._keep_shot(wall)
            return True
        dets = self.tracker.track(image)
        self.stats["frames"] += 1
        seen = set()
        for d in dets:
            seen.add(d.track_id)
            wid = None
            if main:
                if self.H is not None:
                    wid = link(map_box(self.H, d.box), main)
                elif len(main) == 1:
                    wid = main[0][0]        # not matched yet: only a lone vehicle can be told apart
            wid = self._vote(d.track_id, wid, now)
            if wid is not None:
                self._labels[d.track_id] = wid
                self.reader.observe_close(wid, image, d.box)
                self.stats["linked"] += 1
        for k in [k for k, at in self._link_seen.items() if now - at > 10.0]:
            self._link_seen.pop(k, None)
            self._links.pop(k, None)
            self._labels.pop(k, None)
        self.picture, self.picture_at = self._draw(image, [d for d in dets if d.track_id in seen]), now
        self._keep_shot(wall)
        return True

    def _keep_shot(self, wall, every_s=0.5, keep_s=30.0):
        if wall is None or self.picture is None:
            return
        at = wall.timestamp()
        if self._shots and self._shots[-1][0] > at + 2.0:       # the computer's clock went back: start over
            self._shots.clear()
            self._shot_at = -1e18
        if at - self._shot_at >= every_s:
            self._shots.append((at, _fit(self.picture, 960, 960)))
            self._shot_at = at
        while self._shots and at - self._shots[0][0] > keep_s:
            self._shots.popleft()

    def picture_near(self, at, max_gap_s=1.5):
        """Its picture from about the moment `at` (a wall-clock timestamp), or None when there is none that close."""
        best = min(self._shots, key=lambda s: abs(s[0] - at), default=None)
        if best is None or abs(best[0] - at) > max_gap_s:
            return None
        return best[1]

    def _worth_looking(self, main, plate_shape):
        """Whether the main camera has a vehicle where the plate camera looks (always True when that check is off)."""
        if not self.only_when_needed:
            return True
        if not main:
            return False
        if self.H is None:
            return True                       # where it looks is not known yet: any vehicle may be in its view
        pts = outline(self.H, plate_shape)
        x1, y1 = pts[:, 0].min(), pts[:, 1].min()
        x2, y2 = pts[:, 0].max(), pts[:, 1].max()
        mx, my = 0.1 * (x2 - x1), 0.1 * (y2 - y1)
        view = (x1 - mx, y1 - my, x2 + mx, y2 + my)
        return any(b[0] < view[2] and b[2] > view[0] and b[1] < view[3] and b[3] > view[1] for _, b in main)

    def _vote(self, plate_id, main_id, now):
        """The main-camera vehicle this plate-camera vehicle is, over its frames so far: a link found on one frame
        only, against others, is not trusted."""
        self._link_seen[plate_id] = now
        votes = self._links.setdefault(plate_id, collections.Counter())
        if main_id is None:
            return None
        votes[main_id] += 1
        top, n = votes.most_common(1)[0]
        if top != main_id or n < 0.7 * sum(votes.values()):
            return None
        return main_id

    def _draw(self, image, dets):
        out = image.copy()
        scale = max(1.0, out.shape[1] / 1280.0)
        for d in dets:
            x1, y1, x2, y2 = (int(v) for v in d.box)
            wid = self._labels.get(d.track_id)
            colour = (255, 200, 0) if wid is not None else (150, 150, 150)
            cv2.rectangle(out, (x1, y1), (x2, y2), colour, max(2, int(2 * scale)))
            label = f"#{wid} {d.name}" if wid is not None else d.name
            shown = self.reader.visible(wid) if wid is not None else None
            if shown:
                label += f"  {shown[1]}"
            cv2.putText(out, label, (x1, max(int(28 * scale), y1 - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.9 * scale,
                        colour, max(2, int(2 * scale)), cv2.LINE_AA)
        return out

    def live_picture(self, stale_s=3.0):
        """(picture, note): its newest picture, and "reconnecting" when that picture is old. (None, None) before the
        first picture."""
        if self.picture is None:
            return None, None
        if not self.is_file and time.monotonic() - (self.picture_at or 0) > stale_s:
            return self.picture, "reconnecting"
        return self.picture, None


# ---- pictures with both views ----
def _paste(base, small, label, corner="tr"):
    """Lay `small` in a corner of a copy of `base`, rounded, with a thin light border and its camera's name in a
    capsule (stamp.py). The top right by default: a camera above a road sees the far road, trees and sky there,
    while the near road, where vehicles are measured, is at the bottom."""
    from .stamp import picture_in_picture
    bh, bw = base.shape[:2]
    sh, sw = small.shape[:2]
    pad = max(8, int(0.012 * bw))
    x = pad if corner.endswith("l") else bw - sw - pad
    y = pad if corner.startswith("t") else bh - sh - pad
    return picture_in_picture(base, small, x, y, label)


def _named(picture, label):
    """The big picture with its camera's name in the top left, where the corner picture's name sits on the right."""
    from .stamp import camera_tag
    out = picture.copy()
    camera_tag(out, label)
    return out


def _fit(image, width, max_height):
    h, w = image.shape[:2]
    s = min(width / float(w), max_height / float(h))
    return cv2.resize(image, (max(1, int(w * s)), max(1, int(h * s))), interpolation=cv2.INTER_AREA)


def compose(main, plate, layout="pip", note=None, share=0.34, width=1600):
    from .stamp import MAIN_CAMERA, PLATE_CAMERA
    """The picture for the live feed and the clips: the main (wide) camera's, named in its top left, with the plate
    camera's in its top right ("pip"),
    or the plate camera's large with the main one in the corner ("plate", handy while aiming it),
    or both the same size, the plate camera's above the wide one, nothing covered, as FaceTime shows two people
    ("stack", each `width` wide; while the plate camera has no picture its tile says so, so the size stays).
    "main" or no plate picture: the main camera's alone."""
    if layout == "stack":
        from .stamp import stack
        return stack(plate, main, width, PLATE_CAMERA, MAIN_CAMERA, top_note=note)
    if plate is None or layout == "main":
        return main
    if layout == "plate":
        big = cv2.resize(plate, (main.shape[1], main.shape[0]), interpolation=cv2.INTER_AREA) \
            if plate.shape[:2] != main.shape[:2] else plate
        small = _fit(main, share * big.shape[1], 0.45 * big.shape[0])
        return _paste(_named(big, PLATE_CAMERA), small, MAIN_CAMERA)
    small = _fit(plate, share * main.shape[1], 0.45 * main.shape[0])
    if note:
        from .stamp import tag, tag_size
        small = (small * 0.45).astype(np.uint8)
        px = max(13, int(main.shape[1] / 90))
        w, h = tag_size(note.capitalize(), px)
        tag(small, note.capitalize(), (small.shape[1] - w) // 2, (small.shape[0] - h) // 2, px=px)
    return _paste(_named(main, MAIN_CAMERA), small, PLATE_CAMERA)


def with_plate_view(photo, picture, share=0.30):
    """An evidence photo with the plate camera's whole picture from the same moment in its top right (when it has
    no close-up of the vehicle: a horn with no vehicle, or a vehicle it did not see)."""
    if picture is None or picture.size == 0:
        return photo
    return _paste(photo, _fit(picture, share * photo.shape[1], 0.55 * photo.shape[0]), "PLATE CAMERA")


def with_close_up(photo, view, share=0.30):
    """An evidence photo with the plate camera's best close-up of the vehicle in its top right, its plate boxed.
    `view` is PlateReader.close_view(): (picture around the vehicle, vehicle box, plate box)."""
    if view is None:
        return photo
    shot = close_up_shot(view)
    if shot is None:
        return photo
    small = _fit(shot, share * photo.shape[1], 0.55 * photo.shape[0])
    return _paste(photo, small, "PLATE CAMERA")


def close_up_shot(view):
    """The plate camera's close-up of the vehicle with its plate boxed, or None."""
    if view is None:
        return None
    crop, _vbox, pbox = view
    if crop is None or crop.size == 0:
        return None
    shot = crop.copy()
    x1, y1, x2, y2 = (int(v) for v in pbox)
    cv2.rectangle(shot, (x1, y1), (x2, y2), (255, 200, 0), max(2, shot.shape[1] // 300))
    return shot

"""Frame in, violations out. Ties tracking, speed, evidence photos and the web system together."""
import collections
import logging
import uuid
from datetime import datetime

import cv2
import numpy as np

from . import stamp as ev

log = logging.getLogger("roadsense.pipeline")


# Only these kinds of thing are ever measured or reported. People, animals, bicycles and anything
# else that moves are ignored, whatever the detector model is able to see.
VEHICLE_KINDS = ("car", "motorcycle", "other")   # the labels the tracker gives (see tracker.label_for)


def _iou(a, b):
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


class NullPlateReader:
    """Placeholder until plate reading is added: every vehicle has no plate."""

    def observe(self, track_id, image, box):
        pass

    def result(self, track_id):
        return None, None

    def guess(self, track_id):
        return None, None

    def reads(self, track_id):
        return 0

    def last_box(self, track_id):
        return None

    def visible(self, track_id, now_box=None):
        return None

    def visible_close(self, track_id, now_box=None):
        return None

    def forget(self, track_id):
        pass

    def close_view(self, track_id):
        return None


class Pipeline:
    def __init__(self, tracker, estimator, sender, speed_limit_kmh=10.0, margin_kmh=0.0,
                 plate_reader=None, jpeg_quality=90, edge_px=3, video_lag_s=1.0, horn_min_box_px=80,
                 mic_offset_db=None, clips=None, parked_after_s=15.0,
                 horn_min_level_db=None, horn_min_seconds=0.0, horn_zone=None,
                 horn_lookahead_s=4.0, report_unseen_horns=True):
        self.tracker = tracker
        self.estimator = estimator
        self.sender = sender
        self.clips = clips      # ClipRecorder or None: a short video is sent with each violation
        self._stamp = 0.0
        self.parked_after_s = parked_after_s   # 0 = never treat a vehicle as parked
        self.photo_layout = "pip"              # clip_layout: "all" the speed camera's photo alone (All in One), "stack"
                                               # the plate camera's view above it, otherwise its close-up in a corner
        self.camera_names = False              # two cameras: each picture is named (run_detector sets it)
        self._stills = []   # places where a vehicle has stayed: {box, first seen, last seen}
        self._stills_pruned = 0.0
        self.speed_limit_kmh = speed_limit_kmh
        self.margin_kmh = margin_kmh
        # report speeding only when the measurement is sure of it (see _sure_over)
        self.flag_on_lower_bound = True
        self.speed_tolerance_pct = 0.0
        self.plates = plate_reader or NullPlateReader()
        self.jpeg_quality = jpeg_quality
        self.edge_px = edge_px    # a box touching the frame edge is cut off, so its centre is wrong
        self._plate_frame = {}   # track_id -> (image, vehicle box, all tracks) of the frame its plate box was last found in
        self._plate_seen = {}
        self.photo_drawer = None   # function(image, tracks, focus_track_id) -> picture, set by the program
        self.site_name = ""        # where the camera is, written on the evidence photos ("BukSU Vehicle Entrance")
        self._passes = {}          # vehicle_ref -> its records' photos (without the strip), for "SPEEDING AND HONKING"
        self._best = {}   # track_id -> (box area, image, box): the closest, sharpest view so far
        self._kinds = {}  # track_id -> how often each vehicle kind was seen (car, motorcycle, bus, truck)
        # this run of the detector, so that "<run>-<track>" names one vehicle's one pass: a speeding and a honking
        # record of that pass carry the same vehicle_ref, and the website shows they are the same vehicle
        self.run_ref = uuid.uuid4().hex[:8]
        self._seen = {}   # track_id -> last time seen, to free frames of vehicles that left
        self.stats = {"readings": 0, "valid": 0, "violations": 0, "horns": 0, "held": 0}
        # Set (to a reason) while speeds cannot be trusted, e.g. the camera was moved after calibration: vehicles are
        # still measured and logged, but nobody is reported for speeding until it is cleared.
        self.speed_hold_reason = None
        self.last_tracks = []
        self.measured = {}   # track id -> last measured speed, for the live picture
        # Horn events: the sound arrives right away but the camera picture lags it, so a horn is
        # matched to the frames received `video_lag_s` after it, once those have arrived.
        self.video_lag_s = video_lag_s
        self.horn_min_box_px = horn_min_box_px
        self.mic_offset_db = mic_offset_db
        # A horn counts only if it was loud enough and long enough (the limits the admin sets on the website),
        # and, with horn_zone set, only if the vehicle that could have made it stands in the measured area.
        self.horn_min_level_db = horn_min_level_db
        self.horn_min_seconds = horn_min_seconds
        self.horn_zone = horn_zone      # function(box, (width, height)) -> True when inside the zone
        # A horn with no vehicle in view is still reported, as "source not in view". A vehicle that comes into
        # view within `horn_lookahead_s` seconds after the horn is taken as its source (it honked on the way in:
        # the microphone and the camera point the same way, so what honks just outside the picture is
        # about to appear in it).
        self.horn_lookahead_s = horn_lookahead_s
        self.report_unseen_horns = report_unseen_horns
        # One honking violation per vehicle per pass: a driver who honks, waits and honks again in front of the gate
        # gets one record (and one text), not one per honk. The later honks are logged. (horn_once_per_pass)
        self.horn_once_per_pass = True
        self._honked = {}                      # vehicle_ref -> when its honking was reported
        self._history = collections.deque()   # (frame time, image, detections) of frames with vehicles
        # Full camera frames are big (a 2304 x 1296 Tapo picture is 9 MB). Matching a horn to a vehicle needs only
        # a few frames a second, so at most one frame every `history_step_s` is kept: about 70 frames, not 200.
        self.history_step_s = 0.14
        self._history_at = -1e18
        self._recent = collections.deque()    # (frame time, smaller image) every half second, with or without vehicles
        self._recent_at = -1e9
        self._horns = []
        # where each vehicle was, frame by frame, for the plate camera to tell which vehicle it sees (platecam.py)
        from .platecam import TrackLog
        self.track_log = TrackLog()
        self.plate_view = None               # with a plate camera: its picture at a given time (platecam.picture_near)

    @property
    def flag_above_kmh(self):
        return self.speed_limit_kmh + self.margin_kmh

    def _sure_over(self, reading):
        """True when the vehicle was over the line beyond reasonable doubt: the low end of the speed's 95% range
        (less the calibration tolerance) is still above it. Off (flag_on_lower_bound False): the measured speed
        alone decides, as before."""
        if not self.flag_on_lower_bound:
            return True
        low = getattr(reading, "speed_low_kmh", 0.0) or 0.0
        if low <= 0:
            return True                     # a reading without a range (an older estimator): judged as before
        return low * (1.0 - self.speed_tolerance_pct / 100.0) > self.flag_above_kmh

    def process(self, image, t, wall):
        """Handle one frame. Returns a list of dicts describing violations sent this frame."""
        h, w = image.shape[:2]
        tracks = [d for d in self.tracker.track(image) if d.name in VEHICLE_KINDS]
        tracks = [d for d in tracks if not self._is_parked(d, t)]   # parked vehicles are not tracked at all
        self.last_tracks = tracks
        self.track_log.add(t, tracks)
        events = []
        stamp = wall.timestamp()
        self._stamp = stamp
        # The laptop's clock can be corrected backwards (Windows time sync, waking from sleep). Pictures stamped
        # "in the future" would then never be thrown away: start the short-term memory over instead.
        if (self._history and self._history[-1][0] > stamp + 2.0) or (self._recent and self._recent[-1][0] > stamp + 2.0):
            log.warning("The computer's clock went back %.0f s. Clearing the last seconds of pictures.",
                        max(self._history[-1][0] if self._history else stamp, self._recent[-1][0] if self._recent else stamp) - stamp)
            self._history.clear()
            self._recent.clear()
            self._history_at = self._recent_at = -1e18
        if tracks and (stamp - self._history_at >= self.history_step_s or stamp < self._history_at):
            self._history.append((stamp, image, list(tracks)))
            self._history_at = stamp
        keep_s = self.video_lag_s + self.horn_lookahead_s + 6.0
        while self._history and stamp - self._history[0][0] > keep_s:
            self._history.popleft()
        if stamp - self._recent_at >= 0.5 or stamp < self._recent_at:   # a picture for a horn with no vehicle to show
            self._recent.append((stamp, image if w <= 1280 else cv2.resize(image, (1280, int(h * 1280 / w)))))
            self._recent_at = stamp
        while self._recent and stamp - self._recent[0][0] > keep_s + 2.0:
            self._recent.popleft()
        for d in tracks:
            if self.estimator.is_done(d.track_id):
                continue  # already measured and reported; nothing more to keep
            x1, y1, x2, y2 = d.box
            self._seen[d.track_id] = t
            self._kinds.setdefault(d.track_id, collections.Counter())[d.name] += 1
            area = (x2 - x1) * (y2 - y1)
            if d.track_id not in self._best or area > self._best[d.track_id][0]:
                self._best[d.track_id] = (area, image, d.box, tracks, stamp)
            self.plates.observe(d.track_id, image, d.box)
            lb = getattr(self.plates, "last_box", lambda _t: None)(d.track_id)
            if lb is not None and lb != self._plate_seen.get(d.track_id):
                self._plate_seen[d.track_id] = lb      # a new plate box: keep this frame, the box fits it
                self._plate_frame[d.track_id] = (image, d.box, tracks, stamp)
            if x1 <= self.edge_px or x2 >= w - self.edge_px or y2 >= h - self.edge_px:
                continue  # vehicle partly out of view: its box moves slower than the vehicle does
            reading = self.estimator.update(d.track_id, t, (x1 + x2) / 2.0, y2, (w, h))
            if reading:
                self._handle(reading, wall, events)
        for reading in self.estimator.expire(t):
            self._handle(reading, wall, events)
        for track_id in [k for k, seen in self._seen.items() if t - seen > 10.0]:
            self._seen.pop(track_id)
            self._release(track_id)
        for h in list(self._horns):
            ready_at = h.end + self.video_lag_s + 0.3
            if stamp < ready_at:
                continue
            # No vehicle in view at the moment of the horn: wait a few seconds for one that is about to come in.
            wait = self.horn_lookahead_s if not self._horn_frames(h, 0.0)[1] else 0.0
            if stamp < ready_at + wait:
                continue
            self._horns.remove(h)
            ev = self._report_horn(h, wall, shift=wait)
            if ev:
                events.append(ev)
        return events

    def _is_parked(self, d, t):
        """A vehicle that stays in the same place for a while is parked. It gets no box, no plate reading
        and no speed. If it drives off, it counts again from that moment.

        This is judged by place, not by track number: the tracker often gives a parked vehicle a new
        number every few seconds, which would start the clock over each time."""
        if not self.parked_after_s:
            return False
        box = tuple(float(v) for v in d.box)
        if t - self._stills_pruned >= 1.0:
            self._stills = [st for st in self._stills if t - st["last"] <= 5.0]
            self._stills_pruned = t
        best, best_iou = None, 0.0
        for st in self._stills:
            v = _iou(st["box"], box)
            if v > best_iou:
                best, best_iou = st, v
        if best is None or best_iou < 0.6:
            self._stills.append({"box": box, "first": t, "last": t})
            return False
        best["last"] = t
        parked = t - best["first"] >= self.parked_after_s
        if parked:
            self._seen[d.track_id] = t     # still in view, so it is cleaned up only after it leaves
        return parked

    def add_horn(self, horn):
        """A horn was heard. It is reported once the matching video frames have arrived."""
        self._horns.append(horn)

    def flush(self, wall):
        """End of video: report vehicles that were still being measured."""
        events = []
        for reading in self.estimator.finalize_all():
            self._handle(reading, wall, events)
        for h in self._horns:
            ev = self._report_horn(h, wall)
            if ev:
                events.append(ev)
        self._horns = []
        return events

    def _handle(self, reading, wall, events):
        self.stats["readings"] += 1
        if not reading.valid:
            log.debug("Track %s not measured: %s", reading.track_id, reading.reason)
            return
        self.stats["valid"] += 1
        self.measured[reading.track_id] = reading.speed_kmh   # shown on the live picture
        if len(self.measured) > 200:
            self.measured.pop(next(iter(self.measured)))
        log.info("Track %s: %.1f km/h (%d frames, %.1f m)", reading.track_id, reading.speed_kmh,
                 reading.n_samples, reading.distance_m)
        if reading.speed_kmh > self.flag_above_kmh and not self._sure_over(reading):
            # over the limit, but by less than the measurement can tell apart: a careful officer lets it go
            self.stats["unsure"] = self.stats.get("unsure", 0) + 1
            log.info("Track %s measured %.1f km/h (95%% range %.1f to %.1f): too close to the %.1f km/h line to be "
                     "sure. Not reported.", reading.track_id, reading.speed_kmh, reading.speed_low_kmh,
                     reading.speed_high_kmh, self.flag_above_kmh)
        elif reading.speed_kmh > self.flag_above_kmh:
            if self.speed_hold_reason:
                self.stats["held"] += 1
                log.warning("Track %s measured %.1f km/h, NOT reported: %s.", reading.track_id,
                            reading.speed_kmh, self.speed_hold_reason)
            else:
                events.append(self._report(reading, wall))
        self._release(reading.track_id)

    def vehicle_ref(self, track_id):
        """One vehicle's one pass in front of the camera (this run's tracker number for it)."""
        return f"{self.run_ref}-{track_id}"

    def _report(self, reading, wall):
        plate, confidence = self.plates.result(reading.track_id)
        guess, guess_conf = self.plates.guess(reading.track_id)
        fields = {
            "type": "speeding",
            "speed_kmh": f"{reading.speed_kmh:.1f}",
            "detected_at": wall.isoformat(timespec="seconds"),
        }
        fields["vehicle_ref"] = self.vehicle_ref(reading.track_id)
        kind = self._kind(reading.track_id)
        if kind:
            fields["vehicle_class"] = kind
        # how sure the measurement is, for the website to decide whether an administrator checks it first
        low = getattr(reading, "speed_low_kmh", 0.0) or 0.0
        if low > 0:
            fields["speed_low_kmh"] = f"{low:.1f}"
        if getattr(reading, "n_samples", 0):
            fields["track_frames"] = str(int(reading.n_samples))
        span = getattr(reading, "duration_s", 0.0) or 0.0
        fields["overlapped"] = "1" if self._crossed(reading.track_id, wall.timestamp() - span - 0.5) else "0"
        if plate:
            fields["plate"] = plate
            if confidence is not None:
                fields["plate_confidence"] = f"{confidence:.3f}"
            if self._reads(reading.track_id):                    # (a plate reader that counts its reads)
                fields["plate_reads"] = str(self._reads(reading.track_id))
        if plate:
            note = f"plate {plate}"
        elif guess:
            note = f"plate unclear: {guess}?"   # shown on the photo for the administrator, not sent as a plate
        else:
            note = None
        try:
            jpeg = self._evidence(reading, note, ref=fields["vehicle_ref"])
        except Exception:  # noqa: BLE001 - the violation is sent even if its photo could not be made
            log.exception("Could not make the evidence photo for track %s", reading.track_id)
            jpeg = None
        status = self._deliver(fields, jpeg, self._stamp)
        self.stats["violations"] += 1
        log.warning("Speeding %.1f km/h (limit %g): %s", reading.speed_kmh, self.speed_limit_kmh, status)
        return dict(fields, status=status, track_id=reading.track_id)

    def _reads(self, track_id):
        return int(getattr(self.plates, "reads", lambda _t: 0)(track_id) or 0)

    def _crossed(self, track_id, since):
        """Whether the vehicle's box overlapped another vehicle's while it was measured (since `since`): the tracker
        can swap two vehicles that cross, and the speed would then belong partly to the other one."""
        for stamp, _image, dets in self._history:
            if stamp < since:
                continue
            mine = [d.box for d in dets if d.track_id == track_id]
            if not mine:
                continue
            a = mine[0]
            area_a = max(1.0, (a[2] - a[0]) * (a[3] - a[1]))
            for d in dets:
                if d.track_id == track_id:
                    continue
                b = d.box
                iw, ih = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
                if iw > 0 and ih > 0:
                    area_b = max(1.0, (b[2] - b[0]) * (b[3] - b[1]))
                    if iw * ih / min(area_a, area_b) > 0.2:     # a fifth of the smaller one covered
                        return True
        return False

    @staticmethod
    def _horn_score(horn):
        score = getattr(horn, "classifier_score", None)
        return None if score is None else f"{max(0.0, min(1.0, float(score))):.3f}"

    def _horn_frames(self, horn, extra_s):
        """The frames that show the moment of the horn (and `extra_s` seconds after it) and the vehicles in them
        that could have made it. Returns (frames, track ids)."""
        lo, hi = horn.start + self.video_lag_s - 0.3, horn.end + self.video_lag_s + 0.3 + extra_s
        frames = []
        for stamp, image, dets in self._history:
            if lo <= stamp <= hi:
                # (the larger side: a motorcycle is narrow but tall, and is as near as a car of that height)
                near = [d for d in dets if max(d.box[2] - d.box[0], d.box[3] - d.box[1]) >= self.horn_min_box_px
                        and (self.horn_zone is None or self.horn_zone(d.box, image.shape[1::-1]))]
                if near:
                    frames.append((stamp, image, near))
        return frames, sorted({d.track_id for _, _, near in frames for d in near})

    def _report_unseen_horn(self, horn, wall, shift):
        """A horn was heard and no vehicle was in view: report it for the administrator to review, with the picture
        from that moment and the clip. Nothing is texted and nobody is blamed."""
        at = horn.start + self.video_lag_s
        pic = min(self._recent, key=lambda r: abs(r[0] - at), default=None)
        jpeg = None
        if pic is not None and abs(pic[0] - at) <= 1.5:
            img = pic[1].copy()
            img = self._stamped(img, None, pic[0], "HONKING", ev.ORANGE,
                                self._horn_headline(horn, "No vehicle in view"), horn.start)
            ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality])
            jpeg = buf.tobytes() if ok else None
        fields = {"type": "honking", "horn_source": "none",
                  "detected_at": datetime.fromtimestamp(horn.start, wall.tzinfo).isoformat(timespec="seconds")}
        if self._horn_score(horn) is not None:
            fields["horn_score"] = self._horn_score(horn)
        if self.mic_offset_db is not None:
            fields["db_level"] = f"{min(200.0, max(0.0, horn.level_db + self.mic_offset_db)):.1f}"
        if getattr(horn, "sound_note", None):
            fields["sound_note"] = horn.sound_note
        status = self._deliver(fields, jpeg, horn.start + self.video_lag_s + shift)
        self.stats["horns"] += 1
        log.warning("Horn %.1f s at %.0f Hz, no vehicle in view: reported for review (%s)",
                    horn.duration_s, horn.peak_hz, status)
        return dict(fields, status=status, track_id=None)

    def _report_horn(self, horn, wall, shift=0.0):
        """Match a horn to the vehicle in view. Only one vehicle in view means we can say whose it was.
        With several, the record goes to the administrator without a plate, with all of them marked.
        With none in view, a vehicle that comes into view within a few seconds is taken as the one that honked
        on its way in; if none does, the horn is reported as "source not in view". `shift` is how many seconds
        this report was held back, so the video clip is cut around the right moment."""
        if horn.duration_s < self.horn_min_seconds:
            log.info("Horn lasting %.1f s, shorter than the %.1f s set as the shortest horn that counts "
                     "(web settings). Not reported.", horn.duration_s, self.horn_min_seconds)
            return None
        if self.horn_min_level_db is not None and self.mic_offset_db is not None \
                and horn.level_db + self.mic_offset_db < self.horn_min_level_db:
            log.info("Horn heard at %.0f dB, quieter than the %.0f dB threshold: too far away. Not reported.",
                     horn.level_db + self.mic_offset_db, self.horn_min_level_db)
            return None
        frames, ids = self._horn_frames(horn, 0.0)
        entering = False
        if not ids and self.horn_lookahead_s > 0:
            frames, ids = self._horn_frames(horn, self.horn_lookahead_s)
            entering = bool(ids)
        if not ids:
            if self.report_unseen_horns:
                return self._report_unseen_horn(horn, wall, shift)
            log.info("Horn heard (%.0f Hz, %.1f s) but no vehicle was in view. Not reported.",
                     horn.peak_hz, horn.duration_s)
            return None
        fields = {"type": "honking", "detected_at": datetime.fromtimestamp(horn.start, wall.tzinfo)
                  .isoformat(timespec="seconds")}
        if self.mic_offset_db is not None:
            fields["db_level"] = f"{min(200.0, max(0.0, horn.level_db + self.mic_offset_db)):.1f}"
        if getattr(horn, "sound_note", None):
            fields["sound_note"] = horn.sound_note
        if self._horn_score(horn) is not None:
            fields["horn_score"] = self._horn_score(horn)
        track_id = ids[0] if len(ids) == 1 else None
        if track_id is not None and self.horn_once_per_pass:
            ref = self.vehicle_ref(track_id)
            now = horn.start
            for old in [r for r, at in self._honked.items() if now - at > 900]:
                del self._honked[old]
            if ref in self._honked:
                log.info("%s again (vehicle %s): its honking on this pass is already reported. Not reported twice.",
                         self._horn_text(horn), track_id)
                return None
            self._honked[ref] = now
        if track_id is None:
            fields["horn_source"] = "several"          # the source is one of several: the administrator decides
        elif entering:
            fields["horn_source"] = "entering"         # it honked before it came into view
        note = self._horn_text(horn).upper()
        if track_id is not None:
            fields["vehicle_ref"] = self.vehicle_ref(track_id)
            kinds = collections.Counter(d.name for _, _, near_ in frames for d in near_ if d.track_id == track_id)
            if kinds:
                fields["vehicle_class"] = kinds.most_common(1)[0][0]
            plate, confidence = self.plates.result(track_id)
            guess, _ = self.plates.guess(track_id)
            if plate:
                fields["plate"] = plate
                if confidence is not None:
                    fields["plate_confidence"] = f"{confidence:.3f}"
                if self._reads(track_id):                    # (a plate reader that counts its reads)
                    fields["plate_reads"] = str(self._reads(track_id))
                note += f"  plate {plate}"
            elif guess:
                note += f"  plate unclear: {guess}?"
        else:
            note += f"  {len(ids)} vehicles in view, horn source unknown"
            # the clearly nearest of them (its box at least 1.4 times as wide as the next one's): the loudest horn
            # usually comes from it. Sent as a hint; the website decides whether to take it (Settings).
            widest = {}
            for _, _, near_ in frames:
                for d in near_:
                    widest[d.track_id] = max(widest.get(d.track_id, 0.0), max(d.box[2] - d.box[0], d.box[3] - d.box[1]))
            order = sorted(widest.items(), key=lambda kv: kv[1], reverse=True)
            if len(order) >= 2 and order[0][1] >= 1.4 * order[1][1]:
                near_id = order[0][0]
                near_plate, near_conf = self.plates.result(near_id)
                if near_plate:
                    fields["nearest_plate"] = near_plate
                    if near_conf is not None:
                        fields["nearest_confidence"] = f"{near_conf:.3f}"
                    near_kind = collections.Counter(d.name for _, _, near_ in frames for d in near_ if d.track_id == near_id)
                    if near_kind:
                        fields["nearest_class"] = near_kind.most_common(1)[0][0]
                    note += f", nearest {near_plate}"
        if entering and track_id is not None:
            note += "  (honked before it came into view)"
        jpeg = None
        try:
            # the frame where the vehicles were largest shows them best
            shot, image, near = max(frames, key=lambda f: max((d.box[2] - d.box[0]) for d in f[2]))
            img = image.copy()
            colour = ev.RED if track_id is not None else ev.ORANGE
            thick = max(3, img.shape[1] // 600)
            for d in near:
                x1, y1, x2, y2 = (int(v) for v in d.box)
                cv2.rectangle(img, (x1, y1), (x2, y2), colour, thick, cv2.LINE_AA)
                ev.box_tag(img, d.box, str(getattr(d, "name", "vehicle")).capitalize(), colour,
                              dark_text=colour == ev.ORANGE)
            if track_id is not None:
                detail = "Honked before coming into view" if entering else \
                    str(fields.get("vehicle_class", "vehicle")).capitalize()
            else:
                detail = f"{len(ids)} vehicles in view, source unknown"
                if fields.get("nearest_plate"):
                    detail += f" \u00b7 nearest {fields['nearest_plate']}"
            plate = fields.get("plate")
            guess = None if plate or track_id is None else self.plates.guess(track_id)[0]
            img = self._stamped(img, track_id, shot, "HONKING", ev.ORANGE, self._horn_headline(horn, detail),
                                horn.start, plate or (f"{guess}?" if guess else None),
                                "Plate" if plate else "Plate unclear", ref=fields.get("vehicle_ref"),
                                order_t=horn.start)
            if callable(img):
                jpeg = img
            else:
                ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality])
                jpeg = buf.tobytes() if ok else None
        except Exception:  # noqa: BLE001 - the horn is reported even if its photo could not be made
            log.exception("Could not make the horn photo")
        status = self._deliver(fields, jpeg, horn.start + self.video_lag_s + shift)
        self.stats["horns"] += 1
        log.warning("Horn %.1f s at %.0f Hz, %s: %s", horn.duration_s, horn.peak_hz,
                    f"track {track_id}" if track_id is not None else f"{len(ids)} vehicles in view", status)
        return dict(fields, status=status, track_id=track_id)

    def _send(self, fields, jpeg, **media):
        """Send now. A photo kept with its pass (_pass_photo) is finished at this moment, named with every violation
        of the pass known by now; the other record's photo, if it was sent before, goes along to be replaced."""
        partner = None
        if callable(jpeg):
            try:
                jpeg, partner = jpeg()
            except Exception:  # noqa: BLE001 - the record goes out without its photo rather than not at all
                log.exception("Could not finish the evidence photo")
                jpeg, partner = None, None
        if partner:
            fields = dict(fields, partner_event_id=partner[0])
            media["partner"] = partner[1]
        return self.sender.send_violation(fields, jpeg, **media)

    def _deliver(self, fields, jpeg, event_stamp):
        """Send a violation. With clips on, it goes out once its video is cut (a few seconds later)."""
        if callable(jpeg):
            fields["event_id"] = jpeg.event_id               # (the id the other record of the pass will name)
        if self.clips is None or not (self.clips.ready or self.clips.audio_on):
            return self._send(fields, jpeg)

        def go(video, audio):
            status = self._send(fields, jpeg, video=video, audio=audio)
            parts = ([f"a {len(video) // 1024} KB clip"] if video else []) + \
                    ([f"a {len(audio) // 1024} KB sound clip"] if audio else [])
            log.info("Sent %s violation with %s: %s", fields.get("type"),
                     " and ".join(parts) if parts else "the photo only", status)
        self.clips.request(event_stamp, go, with_audio=True)
        return "recording clip"

    @staticmethod
    def _horn_text(horn):
        """'Horn 2.4 s', or 'Horn 1.3 s · 3 beeps' for "peep peep peep" (from the first beep to the last)."""
        text = f"Horn {horn.duration_s:.1f} s"
        beeps = getattr(horn, "beeps", 1) or 1
        return text + (f" \u00b7 {beeps} beeps" if beeps > 1 else "")

    def _horn_headline(self, horn, detail):
        head = self._horn_text(horn)
        if self.mic_offset_db is not None:
            head += f" \u00b7 {min(200.0, max(0.0, horn.level_db + self.mic_offset_db)):.0f} dB"
        return f"{head} \u00b7 {detail}" if detail else head

    def _stamped(self, img, track_id, at, kind, colour, headline, ts, plate=None, plate_note="Plate",
                 ref=None, order_t=None):
        """The evidence photo as enforcement cameras make it: the camera's name on the picture, the plate camera's
        view in the corner, and the facts in a data strip added under the picture, so nothing in it is covered.

        With `ref` (the vehicle's pass) the photo is not finished here: what is returned makes it when the record is
        sent, so a speeding and a honking of the same pass are both named on it, in the order they happened
        ("SPEEDING AND HONKING"). `order_t` is the record's own time, which decides that order."""
        # the cameras are named only when there are two to tell apart on it (one camera finds, measures and reads
        # plates; All in One is the speed camera's photo alone)
        if getattr(self, "photo_layout", "pip") not in ("stack", "all", "main") and getattr(self, "camera_names", False):
            ev.camera_tag(img, ev.MAIN_CAMERA)
        img = self._close_up(img, track_id, at)
        meta = [ev.when(ts if ts else datetime.now().timestamp())]
        if self.site_name:
            meta.append(self.site_name)
        meta.append("RoadSense")
        kw = dict(colour=colour, headline=headline, meta=" \u00b7 ".join(meta), plate=plate, plate_note=plate_note,
                  dark_kind_text=colour == ev.ORANGE)
        if ref is None:
            return ev.data_strip(img, kind, **kw)
        return self._pass_photo(ref, kind, order_t if order_t is not None else ts, img, kw)

    def _pass_photo(self, ref, kind, t, img, kw):
        """Keep the photo (without its strip) with the vehicle's pass, and return what finishes it when it is sent:
        (its photo, and the other record's photo stamped again with both names, when that one went out already)."""
        now = datetime.now().timestamp()
        for old in [r for r, entries in self._passes.items() if all(now - e["kept"] > 600 for e in entries)]:
            del self._passes[old]                              # passes of vehicles long gone
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 95])
        entry = {"kind": kind, "t": float(t or now), "kept": now, "pre": buf.tobytes() if ok else None, "kw": kw,
                 "event_id": uuid.uuid4().hex, "sent": False}
        self._passes.setdefault(ref, []).append(entry)

        def finish():
            mine = self._render_pass(ref, entry)
            partner = None
            for other in self._passes.get(ref, []):
                if other is not entry and other["kind"] != kind and other["sent"]:
                    again = self._render_pass(ref, other)
                    if again:
                        partner = (other["event_id"], again)
            entry["sent"] = True
            return mine, partner
        finish.event_id = entry["event_id"]
        return finish

    def pass_label(self, ref):
        """The violations of one pass, in the order they happened: "SPEEDING", "HONKING AND SPEEDING"..."""
        kinds = []
        for e in sorted(self._passes.get(ref, []), key=lambda e: e["t"]):
            if e["kind"] not in kinds:
                kinds.append(e["kind"])
        return " AND ".join(kinds)

    def _render_pass(self, ref, entry):
        if not entry["pre"]:
            return None
        img = cv2.imdecode(np.frombuffer(entry["pre"], np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            return None
        out = ev.data_strip(img, self.pass_label(ref) or entry["kind"], **entry["kw"])
        ok, buf = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality])
        return buf.tobytes() if ok else None

    @staticmethod
    def _label(img, x, y, text, colour):
        cv2.rectangle(img, (x, max(0, y - 32)), (x + 12 * len(text), y), colour, -1)
        cv2.putText(img, text, (x + 4, max(18, y - 9)), cv2.FONT_HERSHEY_SIMPLEX, 0.7,
                    (255, 255, 255), 2, cv2.LINE_AA)

    def _evidence(self, reading, note=None, ref=None):
        best = self._best.get(reading.track_id)
        if best is None:
            return None
        _, image, box = best[:3]
        tracks = best[3] if len(best) > 3 else None
        shot_at = best[4] if len(best) > 4 else None
        headline = f"{reading.speed_kmh:.1f} km/h"
        if getattr(reading, "speed_low_kmh", 0.0):
            headline += f" \u00b7 at least {reading.speed_low_kmh:.1f}"
        headline += f" \u00b7 limit {self.speed_limit_kmh:g} km/h"
        kind = self._kind(reading.track_id)
        if kind:
            headline += f" \u00b7 {kind.capitalize()}"
        plate, plate_note = None, "Plate"
        if note and note.startswith("plate unclear: "):
            plate, plate_note = note[len("plate unclear: "):], "Plate unclear"
        elif note and note.startswith("plate "):
            plate = note[len("plate "):]
        drawn = None
        if self.photo_drawer is not None and tracks is not None:
            # Show the vehicle that violated, with its own plate box. The picture comes from the frame where
            # that plate box was found, so the box sits on the plate. Other vehicles are thin boxes only.
            pf = self._plate_frame.get(reading.track_id)
            if pf is not None:
                image, box, tracks = pf[:3]
                shot_at = pf[3] if len(pf) > 3 else shot_at
            try:
                drawn = self.photo_drawer(image, tracks, reading.track_id)
            except Exception:  # noqa: BLE001 - fall back to the plain photo
                log.exception("Could not draw the evidence photo")
        if drawn is not None:
            img = drawn
        else:
            img = image.copy()
            x1, y1, x2, y2 = (int(v) for v in box)
            cv2.rectangle(img, (x1, y1), (x2, y2), ev.RED, max(3, img.shape[1] // 600), cv2.LINE_AA)
            ev.box_tag(img, box, f"{(kind or 'vehicle').capitalize()} \u00b7 {reading.speed_kmh:.0f} km/h", ev.RED)
        img = self._stamped(img, reading.track_id, shot_at, "SPEEDING", ev.RED, headline,
                            shot_at if shot_at is not None else self._stamp or None, plate, plate_note,
                            ref=ref, order_t=self._stamp or None)
        if callable(img):
            return img
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality])
        return buf.tobytes() if ok else None

    def _close_up(self, img, track_id, at=None):
        """With a plate camera: its best close-up of the vehicle in a corner of the photo; without one (a horn with
        no vehicle, or a vehicle it did not see), its whole picture from the same moment `at`."""
        if getattr(self, "photo_layout", "pip") in ("all", "main"):
            return img      # All in One: the speed camera's photo, its plate on it whichever camera read it
        view = getattr(self.plates, "close_view", lambda _t: None)(track_id) if track_id is not None else None
        if getattr(self, "photo_layout", "pip") == "stack":
            return self._stacked_photo(img, view, at)
        try:
            if view is not None:
                from .platecam import with_close_up
                return with_close_up(img, view)
            if self.plate_view is not None and at is not None:
                picture = self.plate_view(at)
                if picture is not None:
                    from .platecam import with_plate_view
                    return with_plate_view(img, picture)
            return img
        except Exception:  # noqa: BLE001 - the photo without the close-up
            log.exception("Could not add the plate camera's close-up to the photo")
            return img

    def _stacked_photo(self, img, view, at):
        """live_layout "stack": the plate camera's close-up of the vehicle (or its whole picture from that moment)
        above the wide camera's photo, the same size, nothing covered, as on the live feed. Kept at the photo's full
        width: it is evidence. With nothing from the plate camera, the wide photo alone, named."""
        try:
            from .platecam import close_up_shot
            top = close_up_shot(view)
            if top is None and self.plate_view is not None and at is not None:
                top = self.plate_view(at)
            if top is not None:
                return ev.stack(top, img, img.shape[1], ev.PLATE_CAMERA, ev.MAIN_CAMERA)
        except Exception:  # noqa: BLE001 - the wide photo alone
            log.exception("Could not put the plate camera's picture above the photo")
        if getattr(self, "camera_names", False):
            ev.camera_tag(img, ev.MAIN_CAMERA)
        return img

    def _kind(self, track_id):
        seen = self._kinds.get(track_id)
        return seen.most_common(1)[0][0] if seen else None

    def _release(self, track_id):
        self._best.pop(track_id, None)
        self._plate_frame.pop(track_id, None)
        self._plate_seen.pop(track_id, None)
        self._kinds.pop(track_id, None)
        self.plates.forget(track_id)

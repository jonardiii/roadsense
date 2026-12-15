"""JSON API used by the detector program. Every call needs the X-API-Key header."""
import os
import re
import secrets
import sqlite3
import uuid

from flask import Blueprint, current_app, jsonify, request

from . import alerts, db, notify, push, utils

bp = Blueprint("api", __name__, url_prefix="/api/v1")


def _fail(message, code):
    return jsonify(error=message), code


@bp.before_request
def _auth():
    key = request.headers.get("X-API-Key", "")
    real = db.get_setting("api_key", "")
    if not key or not real or not secrets.compare_digest(key, real):
        return _fail("Missing or wrong X-API-Key header.", 401)


def _number(value, name, low, high):
    try:
        num = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number")
    if not low <= num <= high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return num


@bp.route("/health")
def health():
    return jsonify(ok=True, time=utils.now_str())


@bp.route("/config")
def config():
    """Thresholds the admin sets in the web settings page."""
    return jsonify(
        speed_limit_kmh=float(db.get_setting("speed_limit", "10")),
        honk_db_threshold=float(db.get_setting("honk_db", "85")),
        honk_min_seconds=float(db.get_setting("honk_min_seconds", "1")),
    )


@bp.route("/plates")
def plates():
    """Verified plates, so the detector can match OCR text that is off by a character."""
    rows = db.get_db().execute("SELECT plate FROM vehicles WHERE verified = 1").fetchall()
    return jsonify(plates=[r["plate"] for r in rows])


@bp.route("/heartbeat", methods=["POST"])
def heartbeat():
    data = request.get_json(silent=True) or {}
    db.set_setting("heartbeat_at", utils.now_str())
    db.set_setting("heartbeat_info", str(data.get("info", ""))[:200])
    # camera: online | offline; mic: online | offline | off (horn detection turned off). An older detector sends
    # neither, and the status falls back to what its text says.
    camera = str(data.get("camera", "")).strip().lower()
    mic = str(data.get("mic", "")).strip().lower()
    db.set_setting("heartbeat_camera", camera if camera in ("online", "offline") else "")
    db.set_setting("heartbeat_mic", mic if mic in ("online", "offline", "off") else "")
    # the sound model's own bar for a horn (0..1), shown in Settings as the Horn Confidence it starts from
    if "horn_min_score" in data:
        try:
            bar = float(data.get("horn_min_score"))
            db.set_setting("detector_horn_min_score", f"{bar:g}" if 0.0 <= bar <= 1.0 else "")
        except (TypeError, ValueError):
            db.set_setting("detector_horn_min_score", "")
    return jsonify(ok=True)


def _partner_photo(conn, vehicle_ref, vtype, data):
    """The vehicle's other record of the same pass, sent earlier, gets its photo again, now stamped with both
    violations in the order they happened ("SPEEDING AND HONKING"). Only that record: the same pass (vehicle_ref),
    the other type, found by the id the detector gave it."""
    upload = request.files.get("partner_image")
    partner = str(data.get("partner_event_id", "")).strip().lower()
    if not (upload and vehicle_ref and re.fullmatch(r"[0-9a-f]{8,64}", partner)):
        return
    row = conn.execute("SELECT id, image_path FROM violations WHERE event_id = ? AND vehicle_ref = ? AND type != ?",
                       (partner, vehicle_ref, vtype)).fetchone()
    raw = upload.read()
    ext = utils.image_extension(raw)
    if not row or not ext:
        return
    name = f"{uuid.uuid4().hex}.{ext}"
    folder = current_app.config["EVIDENCE_DIR"]
    with open(os.path.join(folder, name), "wb") as fh:
        fh.write(raw)
    conn.execute("UPDATE violations SET image_path = ? WHERE id = ?", (name, row["id"]))
    conn.commit()
    if row["image_path"]:
        try:
            os.remove(os.path.join(folder, row["image_path"]))
        except OSError:
            pass


@bp.route("/violations", methods=["POST"])
def create_violation():
    # Accepts multipart form data (with an image) or JSON (without one).
    data = request.form if request.form else (request.get_json(silent=True) or {})

    vtype = str(data.get("type", "")).strip().lower()
    if vtype not in ("speeding", "honking"):
        return _fail("type must be 'speeding' or 'honking'.", 400)

    try:
        speed = _number(data["speed_kmh"], "speed_kmh", 0, 250) if vtype == "speeding" else None
        db_level = _number(data["db_level"], "db_level", 0, 200) if data.get("db_level") not in (None, "") else None
        confidence = _number(data["plate_confidence"], "plate_confidence", 0, 1) \
            if data.get("plate_confidence") not in (None, "") else None
        detected_at = utils.parse_dt(data.get("detected_at"))

        # how sure the detector was (a newer detector sends these; each one is optional)
        def optional(name, low, high, whole=False):
            if data.get(name) in (None, ""):
                return None
            value = _number(data[name], name, low, high)
            return int(value) if whole else value
        horn_score = optional("horn_score", 0, 1) if vtype == "honking" else None
        speed_low = optional("speed_low_kmh", 0, 250) if vtype == "speeding" else None
        track_frames = optional("track_frames", 0, 100000, whole=True)
        overlapped = optional("overlapped", 0, 1, whole=True)
        plate_reads = optional("plate_reads", 0, 100000, whole=True)
        nearest_conf = optional("nearest_confidence", 0, 1)
    except KeyError:
        return _fail("speed_kmh is required for speeding violations.", 400)
    except ValueError as exc:
        return _fail(str(exc), 400)

    plate = utils.normalize_plate(str(data.get("plate", "")))[:12] or None
    vclass = str(data.get("vehicle_class", "")).strip().lower()
    vclass = vclass if vclass in utils.VEHICLE_CLASSES else None
    sound_note = str(data.get("sound_note", "")).strip()[:200] or None   # what the sound model heard
    # the vehicle's one pass in front of the camera: a speeding and a honking record of the same pass share it
    vehicle_ref = str(data.get("vehicle_ref", "")).strip()[:40]
    vehicle_ref = vehicle_ref if re.fullmatch(r"[A-Za-z0-9_-]+", vehicle_ref) else None
    # where a horn came from: none = no vehicle in view, several = one of several, entering = honked before it came into view
    horn_source = str(data.get("horn_source", "")).strip().lower()
    horn_source = horn_source if vtype == "honking" and horn_source in ("none", "several", "entering") else None
    # with several vehicles in view the detector names the clearly nearest one (the loudest horn is usually the
    # nearest): taken as the one that honked only when Settings say so; otherwise it is a hint for the administrator
    nearest = utils.normalize_plate(str(data.get("nearest_plate", "")))[:12] or None if horn_source == "several" else None
    if nearest and db.get_setting("horn_blame_nearest", "0") == "1":
        plate, confidence, horn_source = nearest, nearest_conf, "nearest"
        plate_reads = None
        near_class = str(data.get("nearest_class", "")).strip().lower()
        vclass = near_class if near_class in utils.VEHICLE_CLASSES else vclass
    conn = db.get_db()

    # Guard against the detector reporting the same event repeatedly.
    # Each record from the detector carries its own id, kept with it in the detector's outbox, so a record sent
    # again (the answer was lost on a bad connection) is recognised exactly. Records from an older detector have
    # none, and fall back to the time rule below for unread plates.
    event_id = str(data.get("event_id", "")).strip().lower()
    event_id = event_id if re.fullmatch(r"[0-9a-f]{8,64}", event_id) else None
    dup = None
    if event_id:
        dup = conn.execute("SELECT id, record_id FROM violations WHERE event_id = ?", (event_id,)).fetchone()
    if dup:
        pass
    elif plate:
        dup = conn.execute(
            "SELECT id, record_id FROM violations WHERE type = ? AND plate = ? "
            "AND detected_at >= datetime(?, '-30 seconds') AND detected_at <= datetime(?, '+30 seconds')",
            (vtype, plate, detected_at, detected_at)).fetchone()
    elif not event_id:
        # without an id, an unread plate within 5 s is taken as the same record (two different unread vehicles that
        # close together are rare, and the detector of this version always sends an id)
        dup = conn.execute(
            "SELECT id, record_id FROM violations WHERE type = ? AND plate IS NULL "
            "AND detected_at >= datetime(?, '-5 seconds') AND detected_at <= datetime(?, '+5 seconds')",
            (vtype, detected_at, detected_at)).fetchone()
    if dup:
        return jsonify(duplicate=True, id=dup["id"], record_id=dup["record_id"]), 200

    image_name = None
    upload = request.files.get("image")
    if upload:
        raw = upload.read()
        ext = utils.image_extension(raw)
        if not ext:
            return _fail("image must be a JPEG or PNG file.", 400)
        image_name = f"{uuid.uuid4().hex}.{ext}"
        with open(os.path.join(current_app.config["EVIDENCE_DIR"], image_name), "wb") as fh:
            fh.write(raw)

    video_name = None
    clip = request.files.get("video")
    if clip:
        raw = clip.read()
        if utils.is_mp4(raw):
            video_name = f"{uuid.uuid4().hex}.mp4"
            with open(os.path.join(current_app.config["EVIDENCE_DIR"], video_name), "wb") as fh:
                fh.write(raw)
        # a clip that is not a valid MP4 is dropped; the violation is still recorded with its photo

    audio_name = None
    sound = request.files.get("audio")
    if sound:
        raw = sound.read()
        if utils.is_wav(raw):
            audio_name = f"{uuid.uuid4().hex}.wav"
            with open(os.path.join(current_app.config["EVIDENCE_DIR"], audio_name), "wb") as fh:
                fh.write(raw)

    # Only verified vehicles are linked to a driver.
    vehicle = None
    if plate:
        vehicle = conn.execute(
            "SELECT id, user_id, vehicle_type FROM vehicles WHERE plate = ? AND verified = 1", (plate,)
        ).fetchone()

    now = utils.now_str()
    limit = float(db.get_setting("speed_limit", "10")) if vtype == "speeding" else None
    try:
        cur = conn.execute(
            "INSERT INTO violations(type, plate, plate_confidence, vehicle_class, vehicle_id, user_id, speed_kmh, "
            "speed_limit, db_level, image_path, video_path, audio_path, detected_at, created_at, sound_note, horn_source, "
            "event_id, horn_score, speed_low_kmh, track_frames, overlapped, plate_reads, nearest_plate, vehicle_ref) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (vtype, plate, confidence, vclass, vehicle["id"] if vehicle else None,
             vehicle["user_id"] if vehicle else None, speed, limit,
             db_level, image_name, video_name, audio_name, detected_at, now, sound_note, horn_source, event_id,
             horn_score, speed_low, track_frames, overlapped, plate_reads, nearest, vehicle_ref))
    except sqlite3.IntegrityError:
        # the same record arrived twice at the same moment: keep the first, drop this copy and its files
        conn.rollback()
        for name in (image_name, video_name, audio_name):
            if name:
                try:
                    os.remove(os.path.join(current_app.config["EVIDENCE_DIR"], name))
                except OSError:
                    pass
        dup = conn.execute("SELECT id, record_id FROM violations WHERE event_id = ?", (event_id,)).fetchone()
        return jsonify(duplicate=True, id=dup["id"] if dup else None, record_id=dup["record_id"] if dup else None), 200
    vid = cur.lastrowid
    record_id = f"RS-{detected_at[:10].replace('-', '')}-{vid:05d}"
    conn.execute("UPDATE violations SET record_id = ? WHERE id = ?", (record_id, vid))
    conn.commit()
    _partner_photo(conn, vehicle_ref, vtype, data)

    sms_status = email_status = "not_registered"
    # Sent at once when the detector was sure; held for an administrator when it might be wrong (notify.review_reasons)
    reasons = notify.review_reasons(
        {"type": vtype, "plate": plate, "plate_confidence": confidence, "plate_reads": plate_reads,
         "vehicle_class": vclass, "speed_kmh": speed, "speed_limit": limit, "speed_low_kmh": speed_low,
         "overlapped": overlapped, "horn_source": horn_source, "horn_score": horn_score, "sound_note": sound_note},
        registered_type=vehicle["vehicle_type"] if vehicle else None)
    held = bool(reasons)
    if reasons:
        conn.execute("UPDATE violations SET review_reason = ? WHERE id = ?", (" ".join(reasons), vid))
        conn.commit()
    if vehicle:
        db.recompute_offenses(vehicle["user_id"])
    else:
        db.recompute_plate_offenses(plate)     # unregistered: traced by plate, or counted alone if unread
    offense_no = conn.execute("SELECT offense_no FROM violations WHERE id = ?", (vid,)).fetchone()[0]
    if held:
        # an administrator checks it first: which vehicle honked (one microphone cannot tell), whether the speed
        # is right, whether the plate was read right
        sms_status, email_status = notify.hold(vid)
        push.later(vid)                # a notification on the administrators' laptops and phones, at once
    alerts.announce(vid)          # every open page hears of it now (before the text and email, which can take a while)
    if vehicle and not held:
        sms_status, email_status = notify.driver(vid, vehicle["user_id"])     # a text and an email together
        conn.execute("UPDATE violations SET auto_sent = 1 WHERE id = ?", (vid,))   # nobody had to check it
        conn.commit()

    return jsonify(id=vid, record_id=record_id, registered=bool(vehicle),
                   offense_no=offense_no, sms=sms_status, email=email_status, review=reasons), 201

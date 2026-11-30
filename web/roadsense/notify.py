"""Telling a driver about a violation: a text message to their phone and an email to their address, together.

Both follow their own mode on the Settings page (Off, Test or Live), both are logged per violation, and both are
tried again every minute while the internet is down. Every place that tells a driver (a new violation from the
detector, a horn an administrator confirmed, a plate entered by hand) goes through here, so the two never drift.
"""
from . import db, mailer, push, sms


def driver(vid, user_id):
    """Text and email the driver who owns user_id about violation vid. Stores and returns (sms, email) statuses."""
    conn = db.get_db()
    v = conn.execute("SELECT * FROM violations WHERE id = ?", (vid,)).fetchone()
    owner = conn.execute("SELECT full_name, phone, email FROM users WHERE id = ?", (user_id,)).fetchone()
    if owner and owner["phone"]:
        sms_status = sms.send(vid, owner["phone"], sms.compose(v["type"], v["plate"], v["detected_at"], v["offense_no"]))
    else:
        sms_status = "no_phone"
    if owner and owner["email"]:
        subject, body = mailer.compose_violation(v, owner["full_name"])
        email_status = mailer.send_violation(vid, owner["email"], subject, body)
    else:
        email_status = "no_email"
    conn.execute("UPDATE violations SET sms_status = ?, email_status = ? WHERE id = ?", (sms_status, email_status, vid))
    conn.commit()
    push.tell_driver(vid, user_id)        # and a notification on their own devices, if they turned it on (Profile)
    return sms_status, email_status


def _setting_number(key, default):
    try:
        value = db.get_setting(key, "")
        return float(value) if str(value).strip() != "" else default
    except ValueError:
        return default


SIRENS = ("siren", "emergency vehicle", "ambulance", "police car", "fire engine", "fire truck")


def review_reasons(r, registered_type=None):
    """Why a new record should wait for an administrator before its driver is told, in plain words; none when the
    detector was sure. r: the record's fields (type, plate, plate_confidence, plate_reads, vehicle_class, speed_kmh,
    speed_limit, speed_low_kmh, overlapped, horn_source, horn_score, sound_note). registered_type: the type the plate is
    registered as, when it belongs to a driver.

    The detector already leaves out what it cannot stand behind (a speed too close to the line, a speed measured after
    the camera moved, a plate read on one frame or not in a Philippine format). What it still sends and can be wrong
    about at a school gate is caught here."""
    if db.get_setting("review_mode", "auto") == "all":
        return ["Every record is checked by an administrator (Settings)."]
    why = []
    vtype = r.get("type")
    if vtype == "honking":
        source = r.get("horn_source")
        if source == "none":
            why.append("A horn was heard but no vehicle was in view.")
        elif source == "several":
            why.append("Several vehicles were in view: one microphone cannot tell which one honked "
                       "(the car behind often honks at the one in front).")
        elif source == "entering":
            why.append("It honked before it came into view.")
        score, need = r.get("horn_score"), _setting_number("horn_min_score", None)
        if score is None:
            why.append("The sound model did not score this horn.")
        elif need is not None and score < need:
            why.append(f"The horn score {score:.2f} is below the {need:.2f} set.")
        note = (r.get("sound_note") or "").lower()
        if any(s in note for s in SIRENS):
            why.append("The sound model also heard a siren: it may be an emergency vehicle.")
    elif vtype == "speeding":
        speed, limit = r.get("speed_kmh"), r.get("speed_limit")
        if speed is not None and speed > _setting_number("speed_max_plausible", 60):
            why.append(f"{speed:.0f} km/h is not believable at the gate: the tracking may have slipped.")
        if r.get("overlapped"):
            why.append("It crossed paths with another vehicle while it was measured: the two could have been mixed up.")
        low = r.get("speed_low_kmh")
        if speed is not None and limit is not None:
            if low is not None and low > 0:
                if low <= limit:
                    why.append(f"It may have been within the limit: the speed could be as low as {low:.1f} km/h.")
            elif speed < limit + _setting_number("speed_auto_margin", 5):
                why.append(f"Only {speed - limit:.1f} km/h over the limit: within what the camera can misjudge.")
    plate = r.get("plate")
    if plate and registered_type is not None:      # someone would be texted: the plate must be right
        conf, need = r.get("plate_confidence"), _setting_number("plate_min_conf", 0.90)
        if conf is not None and conf < need:
            why.append(f"The plate was read with {conf:.2f} confidence ({need:.2f} needed).")
        reads = r.get("plate_reads")
        if reads is not None and reads < 2:
            why.append("The plate was read on one frame only.")
        # (only a plain car or motorcycle is compared: "other" covers tricycles, which carry motorcycle plates,
        # as well as trucks and jeepneys)
        seen = r.get("vehicle_class")
        if seen in ("car", "motorcycle") and registered_type in ("car", "motorcycle") and seen != registered_type:
            why.append(f"The camera saw a {seen}, but {plate} is registered as a {registered_type}.")
    return why


def review_digest():
    """Every minute (the retry loop): when records have been waiting for an administrator since the office was last
    told, text and email the administrators once, at most every 10 minutes, with a link. The clear records went out
    to their drivers on their own; these are the doubtful ones, and nobody may be at the desk."""
    import logging
    from datetime import datetime, timedelta
    from . import utils
    if db.get_setting("review_alerts", "1") != "1":
        return 0
    conn = db.get_db()
    last = int(db.get_setting("review_alert_last", "0") or 0)
    rows = conn.execute("SELECT id, record_id, type, plate, review_reason FROM violations WHERE id > ? "
                        "AND sms_status = 'awaiting_review' AND status = 'flagged' ORDER BY id", (last,)).fetchall()
    if not rows:
        return 0
    at = db.get_setting("review_alert_at", "")
    try:
        if at and datetime.fromisoformat(at) > datetime.fromisoformat(utils.now_str()) - timedelta(minutes=10):
            return 0
    except ValueError:
        pass
    waiting = conn.execute("SELECT COUNT(*) FROM violations WHERE sms_status = 'awaiting_review' "
                           "AND status = 'flagged'").fetchone()[0]
    base = (db.get_setting("public_url", "") or "").rstrip("/")
    first = rows[0]
    if len(rows) == 1:
        what = "Horn" if first["type"] == "honking" else "Speeding"
        text = (f"RoadSense: {what} record {first['record_id']}"
                f"{' (' + utils.format_plate(first['plate']) + ')' if first['plate'] else ''} needs your review: "
                f"{(first['review_reason'] or '').split('. ')[0].rstrip('.')}.")
        link = f"{base}/admin/violations/{first['id']}" if base else ""
    else:
        text = f"RoadSense: {len(rows)} new records need your review ({waiting} waiting)."
        link = f"{base}/admin/" if base else ""
    if link:
        text += f" {link}"
    log = logging.getLogger(__name__)
    admins = conn.execute("SELECT phone, email FROM users WHERE role = 'admin' AND active = 1").fetchall()
    for a in admins:
        try:
            if a["phone"] and db.get_setting("sms_mode", "log") == "live":
                sms._deliver(a["phone"], text)
            if a["email"] and db.get_setting("email_mode", "log") == "live":
                mailer._deliver(a["email"], "RoadSense: records waiting for your check", text + "\n")
        except Exception:          # one administrator's address must not stop the others
            log.exception("Could not tell an administrator about the records waiting")
    log.info("Told the administrators: %s", text)
    db.set_setting("review_alert_at", utils.now_str())
    db.set_setting("review_alert_last", str(rows[-1]["id"]))
    return len(rows)


def hold(vid):
    """A record waits for an administrator: nothing is sent yet, by text or by email."""
    conn = db.get_db()
    conn.execute("UPDATE violations SET sms_status = 'awaiting_review', email_status = 'awaiting_review' WHERE id = ?",
                 (vid,))
    conn.commit()
    return "awaiting_review", "awaiting_review"


def cancel(vids, why, waiting=True):
    """Nothing more goes out for these violations (dismissed, or the driver's account was deleted). waiting:
    a horn still waiting for review is cancelled too (it is, when dismissed)."""
    conn = db.get_db()
    vids = list(vids)
    states = ("queued", "failed", "awaiting_review") if waiting else ("queued", "failed")
    for chunk in (vids[i:i + 500] for i in range(0, len(vids), 500)):
        marks = ",".join("?" * len(chunk))
        for table, column in (("sms_log", "sms_status"), ("email_log", "email_status")):
            conn.execute(f"UPDATE {table} SET status = 'cancelled', detail = ? "
                         f"WHERE violation_id IN ({marks}) AND status IN ('queued', 'failed')", (why, *chunk))
            conn.execute(f"UPDATE violations SET {column} = 'cancelled' "
                         f"WHERE id IN ({marks}) AND {column} IN ({','.join('?' * len(states))})", (*chunk, *states))


def summary(sms_status, email_status):
    """One plain sentence for the administrator about what really went out."""
    def say(kind, st):
        return {"sent": f"{kind} sent", "queued": f"{kind} waiting for the internet",
                "failed": f"{kind} not delivered", "logged": f"{kind} in test mode (logged, not sent)",
                "skipped": f"{kind} turned off", "no_phone": "no mobile number", "no_email": "no email address"
                }.get(st, f"{kind} not sent")
    return f"{say('Text', sms_status)}; {say('email', email_status)}."


def already_told(v):
    """Whether this record's driver was (or is about to be) texted or emailed for real."""
    real = ("sent", "queued", "failed")
    return v["sms_status"] in real or v["email_status"] in real


def tell_admins(subject, text, sms_too=True):
    """A message to every active administrator: SMS (when SMS is Live) and email (when violation emails are Live).
    Best effort: one administrator's address never stops the others."""
    import logging
    log = logging.getLogger(__name__)
    for a in db.get_db().execute("SELECT phone, email FROM users WHERE role = 'admin' AND active = 1").fetchall():
        try:
            if sms_too and a["phone"] and db.get_setting("sms_mode", "log") == "live":
                sms._deliver(a["phone"], text)
            if a["email"] and db.get_setting("email_mode", "log") == "live":
                mailer._deliver(a["email"], subject, text + "\n")
        except Exception:  # noqa: BLE001
            log.exception("Could not tell an administrator: %s", subject)
    log.info("Told the administrators: %s", text)


def device_watch():
    """Every minute: when the detector stops, or the camera or the microphone goes offline, for 2 minutes in a row,
    the administrators are told once (a notification, a text, an email); and again, without a text, when it is back.
    Nothing is said before the detector has ever connected."""
    from datetime import datetime, timedelta
    from . import push, utils
    if db.get_setting("device_alerts", "1") != "1" or not db.get_setting("heartbeat_at", ""):
        return None
    from .admin import _device_status
    st = _device_status()
    if not st["running"]:
        problem = "The detector stopped. Speeds and horns aren't being recorded."
    elif not st["camera"]:
        problem = "The gate camera is offline. Speeds and plates aren't being recorded."
    elif st.get("mic_state") == "offline":
        problem = "The microphone is offline. Horns aren't being detected."
    else:
        problem = ""
    now = datetime.strptime(utils.now_str(), utils.FMT)
    seen, since = db.get_setting("watch_problem", ""), db.get_setting("watch_since", "")
    alerted = db.get_setting("watch_alerted", "")
    if problem != seen:
        db.set_setting("watch_problem", problem)
        db.set_setting("watch_since", utils.now_str())
        since = utils.now_str()
    if not problem:
        if alerted:
            db.set_setting("watch_alerted", "")
            msg = "The detector, camera and microphone are working again."
            push.send("RoadSense is back online", msg, url="/admin/live", tag="rs-device")
            tell_admins("RoadSense is back online", msg, sms_too=False)
            return "back"
        return None
    try:
        lasting = now - datetime.strptime(since, utils.FMT) >= timedelta(minutes=2)
    except ValueError:
        lasting = False
    if lasting and alerted != problem:
        db.set_setting("watch_alerted", problem)
        base = (db.get_setting("public_url", "") or "").rstrip("/")
        msg = "RoadSense: " + problem + (f" {base}/admin/live" if base else "")
        push.send("RoadSense needs attention", problem, url="/admin/live", tag="rs-device")
        tell_admins("RoadSense needs attention", msg)
        return "down"
    return None

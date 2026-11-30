"""Web Push: a notification on an administrator's laptop or phone when a record is waiting for their check, and on a
driver's when a violation is recorded for their vehicle, the way an app on a phone shows one. Free (no SMS credit), and nothing to sign up for: the browser's own push service carries it.

Each browser that turns notifications on (My account) is kept in push_subscriptions. The keys that sign the messages
(VAPID) are made once, the first time they are needed, and kept in the settings; the private one never leaves the
server. Needs the pywebpush package (pip install pywebpush) on the computer that runs the website; without it the
rest of RoadSense works as before and My account says what is missing.

Browsers only allow notifications on a secure address: on the website's own computer http://127.0.0.1:5000 (or
localhost) counts as one; a phone needs the website on https://."""
import base64
import json
import logging

from . import db, utils

log = logging.getLogger(__name__)


def available():
    try:
        import pywebpush  # noqa: F401
        return True
    except ImportError:
        return False


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def keys():
    """(private, public) VAPID keys, base64url; made the first time."""
    private, public = db.get_setting("vapid_private", ""), db.get_setting("vapid_public", "")
    if private and public:
        return private, public
    from cryptography.hazmat.primitives import serialization
    from py_vapid import Vapid01
    v = Vapid01()
    v.generate_keys()
    private = _b64(v.private_key.private_numbers().private_value.to_bytes(32, "big"))
    public = _b64(v.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))
    db.set_setting("vapid_private", private)
    db.set_setting("vapid_public", public)
    return private, public


def subscribe(user_id, sub):
    """Keep a browser's subscription (what PushSubscription.toJSON() gives). Returns True when it was usable."""
    try:
        endpoint = str(sub["endpoint"])
        p256dh, auth = str(sub["keys"]["p256dh"]), str(sub["keys"]["auth"])
    except (KeyError, TypeError):
        return False
    if not endpoint.startswith("https://") or len(endpoint) > 1000 or not p256dh or not auth \
            or len(p256dh) > 200 or len(auth) > 100:
        return False
    conn = db.get_db()
    conn.execute("INSERT INTO push_subscriptions(user_id, endpoint, p256dh, auth, created_at) VALUES (?, ?, ?, ?, ?) "
                 "ON CONFLICT(endpoint) DO UPDATE SET user_id = excluded.user_id, p256dh = excluded.p256dh, "
                 "auth = excluded.auth", (user_id, endpoint, p256dh, auth, utils.now_str()))
    conn.commit()
    return True


def unsubscribe(user_id, endpoint):
    conn = db.get_db()
    conn.execute("DELETE FROM push_subscriptions WHERE user_id = ? AND endpoint = ?", (user_id, endpoint))
    conn.commit()


def count(user_id):
    return db.get_db().execute("SELECT COUNT(*) FROM push_subscriptions WHERE user_id = ?", (user_id,)).fetchone()[0]


last_error = [""]          # why the last send did not reach a browser, in plain words (for the test button)


def _why(exc):
    """A push service's refusal, in words an administrator can act on."""
    code = getattr(getattr(exc, "response", None), "status_code", None)
    text = (getattr(getattr(exc, "response", None), "text", "") or str(exc))[:200]
    if code in (401, 403):
        return ("The notification service did not accept this website's signing key. Turn notifications off and on "
                f"again on this device (HTTP {code}: {text}).")
    if code == 413:
        return "The notification was too large for the notification service."
    if code in (404, 410):
        return "This browser's notification registration has expired. Turn notifications on again on this device."
    return f"The notification service answered HTTP {code}: {text}" if code else str(exc)[:200]


def send(title, body, url="/admin/", tag=None, user_id=None):
    """Push one notification to every administrator's browsers (or to one user's). Returns how many got it.
    A browser that has gone (turned off, uninstalled) is forgotten."""
    last_error[0] = ""
    if not available():
        last_error[0] = "The pywebpush package is not installed on the website's computer."
        return 0
    from pywebpush import WebPushException, webpush
    conn = db.get_db()
    if user_id is None:
        rows = conn.execute("SELECT s.* FROM push_subscriptions s JOIN users u ON u.id = s.user_id "
                            "WHERE u.role = 'admin' AND u.active = 1").fetchall()
    else:
        rows = conn.execute("SELECT * FROM push_subscriptions WHERE user_id = ?", (user_id,)).fetchall()
    if not rows:
        last_error[0] = "Notifications are not turned on in any browser yet."
        return 0
    private, _ = keys()
    contact = db.get_setting("smtp_user", "") or (conn.execute(
        "SELECT email FROM users WHERE role = 'admin' ORDER BY id LIMIT 1").fetchone() or [""])[0]
    data = json.dumps({"title": title, "body": body, "url": url, "tag": tag})
    sent = 0
    for r in rows:
        try:
            webpush({"endpoint": r["endpoint"], "keys": {"p256dh": r["p256dh"], "auth": r["auth"]}}, data,
                    vapid_private_key=private, vapid_claims={"sub": f"mailto:{contact or 'roadsense@localhost'}"},
                    ttl=3600, timeout=10)
            sent += 1
        except WebPushException as exc:
            code = getattr(getattr(exc, "response", None), "status_code", None)
            last_error[0] = _why(exc)
            if code in (404, 410):            # the browser unsubscribed or the subscription expired
                conn.execute("DELETE FROM push_subscriptions WHERE id = ?", (r["id"],))
                conn.commit()
            log.warning("Push notification not delivered: %s", last_error[0])
        except Exception as exc:              # no internet, a timeout: the next one may get through
            last_error[0] = ("This computer could not reach the notification service: check its internet connection "
                             f"({type(exc).__name__}).")
            log.exception("Push notification not delivered")
    return sent


def _describe(v):
    what = "Horn" if v["type"] == "honking" else "Speeding"
    plate = f" {utils.format_plate(v['plate'])}" if v["plate"] else ""
    reason = (v["review_reason"] or "").split(". ")[0].rstrip(".")
    return f"Review {what}{plate}", reason or "Tap to confirm or dismiss."


def _background(job, *args):
    """Run a push from a background thread, so the page or the detector's upload is answered at once."""
    import threading
    from flask import current_app
    if current_app.config.get("TESTING") and not current_app.config.get("PUSH_IN_TESTS"):
        return
    app = current_app._get_current_object()

    def run():
        with app.app_context():
            try:
                job(*args)
            except Exception:  # noqa: BLE001
                log.exception("Push notification failed")
    threading.Thread(target=run, name="roadsense-push", daemon=True).start()


def later(vid):
    """Push one held record to the administrators."""
    _background(waiting, vid)


def tell_driver(vid, user_id):
    """A notification on the driver's own laptops and phones about a violation recorded for their vehicle, sent
    together with the text message and the email (notify.driver)."""
    _background(driver_now, vid, user_id)


def driver_now(vid, user_id):
    if not available():
        return 0
    conn = db.get_db()
    if not conn.execute("SELECT 1 FROM push_subscriptions WHERE user_id = ?", (user_id,)).fetchone():
        return 0
    v = conn.execute("SELECT * FROM violations WHERE id = ?", (vid,)).fetchone()
    if v is None:
        return 0
    plate = utils.format_plate(v["plate"]) if v["plate"] else "your vehicle"
    if v["type"] == "honking":
        title, what = "Honking Violation", f"{plate[0].upper() + plate[1:]} honked at the campus gate"
    else:
        speed = f" at {v['speed_kmh']:.0f} km/h" if v["speed_kmh"] else ""
        title, what = "Speeding Violation", f"{plate[0].upper() + plate[1:]} went{speed} at the campus gate"
    body = f"{what} on {utils.fmt_dt(v['detected_at'])}. Tap to see the evidence or send an appeal."
    return send(title, body, url=f"/me/violations/{vid}", tag=f"rs-v{vid}", user_id=user_id)


def waiting(vid=None):
    """Push the records waiting for an administrator that have not been pushed yet: the one just held (vid), or every
    such record from the last 30 minutes (the minute loop, a safety net). Each is claimed first, so none is pushed
    twice by the two."""
    if not available():
        return 0
    conn = db.get_db()
    if vid is not None:
        ids = [vid]
    else:
        ids = [r[0] for r in conn.execute(
            "SELECT id FROM violations WHERE sms_status = 'awaiting_review' AND status = 'flagged' AND pushed IS NULL "
            "AND created_at >= datetime(?, '-30 minutes') ORDER BY id", (utils.now_str(),))]
    if not conn.execute("SELECT 1 FROM push_subscriptions LIMIT 1").fetchone():
        return 0
    done = 0
    for i in ids:
        claimed = conn.execute("UPDATE violations SET pushed = 1 WHERE id = ? AND pushed IS NULL "
                               "AND sms_status = 'awaiting_review'", (i,)).rowcount
        conn.commit()
        if not claimed:
            continue
        v = conn.execute("SELECT * FROM violations WHERE id = ?", (i,)).fetchone()
        title, body = _describe(v)
        send(title, body, url=f"/admin/violations/{i}", tag=f"rs-{i}")
        done += 1
    return done

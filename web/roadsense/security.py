"""Two-step sign-in and notifications on this device, for everyone with an account: administrators on My account,
drivers on Profile. One copy of the steps, so the two pages never drift apart; each page's routes (admin.py,
user.py) only say where to come back to."""
import json

from flask import g, jsonify, redirect, request, session
from werkzeug.security import check_password_hash

from . import db, faceid, push, totp, utils


def page_context():
    """What the account page needs to show both panels."""
    setup = None
    if session.get("totp_new") and not g.user["totp_secret"]:
        secret = session["totp_new"]
        link = totp.uri(secret, g.user["email"])
        setup = {"secret": " ".join(secret[i:i + 4] for i in range(0, len(secret), 4)), "qr": totp.qr_svg(link)}
    codes = session.pop("totp_codes_once", None)            # backup codes are shown once, right after they are made
    left = len(json.loads(g.user["totp_backup"] or "[]")) if g.user["totp_secret"] else 0
    return dict(push_ready=push.available(), push_count=push.count(g.user["id"]),
                totp_setup=setup, totp_codes=codes, totp_left=left,
                face=faceid.mine(g.user["id"]))


# ---------- two-step sign-in (totp.py) ----------
def _password_ok():
    return check_password_hash(g.user["password_hash"], request.form.get("password", ""))


def _back(page):
    return redirect(page + "#two-step")


def two_step_start(page):
    session["totp_new"] = totp.new_secret()
    return _back(page)


def two_step_cancel(page):
    session.pop("totp_new", None)
    return _back(page)


def two_step_confirm(page, flash):
    secret = session.get("totp_new")
    step = totp.check(secret, request.form.get("code", "")) if secret else None
    if not step:
        flash("Incorrect code. Scan the QR code again, then enter the latest code.", "error")
        return _back(page)
    codes, hashes = totp.new_backup_codes()
    conn = db.get_db()
    conn.execute("UPDATE users SET totp_secret = ?, totp_last = ?, totp_backup = ?, totp_since = ? WHERE id = ?",
                 (secret, step, hashes, utils.now_str(), g.user["id"]))
    conn.commit()
    session.pop("totp_new", None)
    session["totp_codes_once"] = codes
    flash("Two-step sign-in is on. Keep your backup codes somewhere safe.", "ok")
    return _back(page)


def two_step_codes(page, flash):
    if not g.user["totp_secret"] or not _password_ok():
        flash("Incorrect password. No new backup codes were made.", "error")
        return _back(page)
    codes, hashes = totp.new_backup_codes()
    db.get_db().execute("UPDATE users SET totp_backup = ? WHERE id = ?", (hashes, g.user["id"]))
    db.get_db().commit()
    session["totp_codes_once"] = codes
    flash("New backup codes are ready. The old ones no longer work.", "ok")
    return _back(page)


def two_step_off(page, flash):
    u = g.user
    if not u["totp_secret"] or not _password_ok() or not totp.check(u["totp_secret"], request.form.get("code", ""),
                                                                     u["totp_last"] or 0):
        flash("Incorrect password or code. Two-step sign-in is still on.", "error")
        return _back(page)
    db.get_db().execute("UPDATE users SET totp_secret = NULL, totp_backup = NULL, totp_last = NULL, totp_since = NULL "
                        "WHERE id = ?", (u["id"],))
    db.get_db().commit()
    flash("Two-step sign-in is off.", "ok")
    return _back(page)


# ---------- notifications on this device (Web Push) ----------
def push_key():
    if not push.available():
        return jsonify(ok=False, error="Notifications need the pywebpush package on the website's computer."), 503
    return jsonify(ok=True, key=push.keys()[1])


def push_subscribe():
    try:
        sub = json.loads(request.form.get("subscription", ""))
    except ValueError:
        sub = None
    if not push.subscribe(g.user["id"], sub):
        return jsonify(ok=False, error="This browser's notification details could not be used."), 400
    return jsonify(ok=True)


def push_unsubscribe():
    push.unsubscribe(g.user["id"], request.form.get("endpoint", ""))
    return jsonify(ok=True)


def push_test(body, url):
    n = push.send("RoadSense notifications are on", body, url=url, tag="rs-test", user_id=g.user["id"])
    return jsonify(ok=bool(n), sent=n, error=None if n else (push.last_error[0] or "Not delivered."))


# ---------- Face ID: the laptop camera (faceid.py) ----------
def face_add():
    ok, message = faceid.enrol(g.user["id"], faceid.parse(request.form.get("prints", "")))
    return jsonify(ok=ok, message=message), (200 if ok else 400)


def face_remove(page, flash):
    if not _password_ok():
        flash("Incorrect password. Face ID is still on.", "error")
    elif faceid.remove(g.user["id"]):
        flash("Face ID is off. Your face prints were deleted.", "ok")
    return redirect(page + "#face-id")

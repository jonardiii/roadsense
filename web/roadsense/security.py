"""Two-step sign-in and notifications on this device, for everyone with an account: administrators on My account,
drivers on Profile. One copy of the steps, so the two pages never drift apart; each page's routes (admin.py,
user.py) only say where to come back to."""
import json
import time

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
        flash("Incorrect code. Try the latest one.", "error")
        return _back(page)
    codes, hashes = totp.new_backup_codes()
    conn = db.get_db()
    conn.execute("UPDATE users SET totp_secret = ?, totp_last = ?, totp_backup = ?, totp_since = ? WHERE id = ?",
                 (secret, step, hashes, utils.now_str(), g.user["id"]))
    conn.commit()
    session.pop("totp_new", None)
    session["totp_codes_once"] = codes
    flash("Two-factor authentication is on. Keep your backup codes safe.", "ok")
    return _back(page)


def two_step_codes(page, flash):
    if not g.user["totp_secret"] or not _password_ok():
        flash("Incorrect password.", "error")
        return _back(page)
    codes, hashes = totp.new_backup_codes()
    db.get_db().execute("UPDATE users SET totp_backup = ? WHERE id = ?", (hashes, g.user["id"]))
    db.get_db().commit()
    session["totp_codes_once"] = codes
    flash("New backup codes ready. Old ones no longer work.", "ok")
    return _back(page)


def two_step_off(page, flash):
    u = g.user
    if not u["totp_secret"] or not _password_ok() or not totp.check(u["totp_secret"], request.form.get("code", ""),
                                                                     u["totp_last"] or 0):
        flash("Incorrect password or code.", "error")
        return _back(page)
    db.get_db().execute("UPDATE users SET totp_secret = NULL, totp_backup = NULL, totp_last = NULL, totp_since = NULL "
                        "WHERE id = ?", (u["id"],))
    db.get_db().commit()
    flash("Two-factor authentication is off.", "ok")
    return _back(page)


# ---------- notifications on this device (Web Push) ----------
def push_key():
    if not push.available():
        return jsonify(ok=False, error="Notifications need pywebpush installed on the server."), 503
    return jsonify(ok=True, key=push.keys()[1])


def push_subscribe():
    try:
        sub = json.loads(request.form.get("subscription", ""))
    except ValueError:
        sub = None
    if not push.subscribe(g.user["id"], sub):
        return jsonify(ok=False, error="This browser’s notification setup didn’t work."), 400
    return jsonify(ok=True)


def push_unsubscribe():
    push.unsubscribe(g.user["id"], request.form.get("endpoint", ""))
    return jsonify(ok=True)


def push_test(body, url):
    n = push.send("RoadSense notifications are on", body, url=url, tag="rs-test", user_id=g.user["id"])
    return jsonify(ok=bool(n), sent=n, error=None if n else (push.last_error[0] or "Not delivered."))


# ---------- Face ID: the laptop camera (faceid.py) ----------
ALT_WINDOW = 300     # seconds the password stays good for setting up the alternate appearance


def face_add():
    prints = faceid.parse(request.form.get("prints", ""))
    if request.form.get("alt") == "1":
        # the alternate appearance: only right after the account's password was given (face_alt_start)
        if session.get("face_alt_user") != g.user["id"] or session.get("face_alt_until", 0) < time.time():
            return jsonify(ok=False, message="Enter your password first."), 403
        ok, message = faceid.enrol_alternate(g.user["id"], prints)
        if ok:
            session.pop("face_alt_until", None)
            session.pop("face_alt_user", None)
    else:
        ok, message = faceid.enrol(g.user["id"], prints)
    return jsonify(ok=ok, message=message), (200 if ok else 400)


def face_alt_start():
    """The password, before an alternate appearance is set up (so nobody adds a second face at an unlocked laptop)."""
    if not faceid.is_set_up(g.user["id"]):
        return jsonify(ok=False, message="Set up Face ID first."), 400
    if not _password_ok():
        return jsonify(ok=False, message="Incorrect password."), 403
    session["face_alt_user"] = g.user["id"]
    session["face_alt_until"] = time.time() + ALT_WINDOW
    return jsonify(ok=True)


def face_remove(page, flash):
    """Reset Face ID: both appearances go."""
    if not _password_ok():
        flash("Incorrect password.", "error")
    elif faceid.remove(g.user["id"]):
        flash("Face ID has been reset.", "ok")
    return redirect(page + "#face-id")

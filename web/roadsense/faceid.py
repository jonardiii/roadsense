"""Face ID: signing in with the laptop's own camera.

Setting it up (My account or Profile): the camera looks at you for a few seconds while you turn your head a little,
and the browser turns each look into a face print: 128 numbers that describe the shape of a face (face.js, with
the face model in static/faceid). Only those numbers are kept, never a picture. Signing in, the camera looks again,
asks for a blink (so a printed photo held up to it does not pass), and the website compares the new print with the
saved ones. Close enough to one person's, and clearly closer than to anyone else's: that person is signed in. Not
recognised within a few seconds: the password, as an iPhone falls back to the passcode.

A face print is not a password: a good photo of someone can be turned into a similar print. So Face ID does not
replace two-step sign-in: with two-step sign-in on, the 6-digit code is still asked after the face.

An alternate appearance, as on an iPhone: a second set of looks for the same account (glasses on or off, a cap, a
beard), set up once Face ID is on; signing in takes either. Two looks at most. Unlike an iPhone, the account's password
is asked before the alternate appearance is set up (security.py), so that nobody can add a second person's face to
an administrator's account at an unlocked laptop.

Face prints are personal data (the Data Privacy Act): they are only kept while Face ID is set up, removed (both
appearances) with "Reset Face ID", and deleted with the account."""
import json
import math
import time

from flask import session

from . import db, utils

SIZE = 128              # numbers in one face print
MATCH = 0.45            # closer than this (Euclidean distance) is the same face; the model's own default is 0.6
MARGIN = 0.06           # and this much closer than to anyone else, so two look-alikes are never confused
SAMPLES = (3, 24)       # how many looks a set-up sends (two circles: straight, and turned each way)
SAME_PERSON = 0.68      # every look of a set-up must be this close to the others (one person, not two; turned looks differ more)
TRIES, WINDOW = 40, 120  # a browser may ask this many times in this many seconds


def _print(value):
    """A face print from the browser, as a list of 128 numbers, or None."""
    try:
        v = [float(x) for x in value]
    except (TypeError, ValueError):
        return None
    if len(v) != SIZE or not all(math.isfinite(x) and abs(x) < 10 for x in v):
        return None
    return v


def _distance(a, b):
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def parse(text):
    """The prints a request sent (a JSON list of prints, or one print), or []."""
    try:
        data = json.loads(text or "")
    except ValueError:
        return []
    if data and isinstance(data, list) and not isinstance(data[0], list):
        data = [data]
    out = [p for p in (_print(d) for d in (data if isinstance(data, list) else [])) if p]
    return out[:SAMPLES[1]]


def is_set_up(user_id):
    return db.get_db().execute("SELECT 1 FROM face_ids WHERE user_id = ?", (user_id,)).fetchone() is not None


def mine(user_id):
    return db.get_db().execute("SELECT id, created_at, last_used_at, alt_created_at FROM face_ids WHERE user_id = ?",
                               (user_id,)).fetchone()


def _one_face(prints):
    """Why these looks can't be kept (too few, or not all the same face), or None."""
    if len(prints) < SAMPLES[0]:
        return "Face not clear. Try again in better light."
    for i, a in enumerate(prints):
        for b in prints[i + 1:]:
            if _distance(a, b) > SAME_PERSON:
                return "Only one face, please. Try again."
    return None


def enrol_alternate(user_id, prints):
    """Keep this person's alternate appearance (Face ID must be on; the password was checked first). (ok, message)"""
    if not is_set_up(user_id):
        return False, "Set up Face ID first."
    why = _one_face(prints)
    if why:
        return False, why
    conn = db.get_db()
    conn.execute("UPDATE face_ids SET alt_prints = ?, alt_created_at = ? WHERE user_id = ?",
                 (json.dumps([[round(x, 6) for x in p] for p in prints]), utils.now_str(), user_id))
    conn.commit()
    return True, "Alternate appearance is set up. Face ID now knows both looks."


def enrol(user_id, prints):
    """Keep this person's face prints (replacing any older ones, the alternate appearance with them). (ok, message)"""
    why = _one_face(prints)
    if why:
        return False, why
    conn = db.get_db()
    conn.execute("DELETE FROM face_ids WHERE user_id = ?", (user_id,))
    conn.execute("INSERT INTO face_ids(user_id, prints, created_at) VALUES (?, ?, ?)",
                 (user_id, json.dumps([[round(x, 6) for x in p] for p in prints]), utils.now_str()))
    conn.commit()
    return True, "Face ID is on. Next time, just look at the camera to sign in."


def remove(user_id):
    conn = db.get_db()
    n = conn.execute("DELETE FROM face_ids WHERE user_id = ?", (user_id,)).rowcount
    conn.commit()
    return bool(n)


def _allowed():
    """A browser may not try faces endlessly: TRIES in WINDOW seconds."""
    now = time.time()
    tries = [t for t in session.get("face_tries", []) if now - t < WINDOW]
    if len(tries) >= TRIES:
        session["face_tries"] = tries
        return False
    tries.append(now)
    session["face_tries"] = tries
    return True


def match(prints):
    """The active user whose saved face is clearly the one in front of the camera: (user, None) or (None, why)."""
    if not prints:
        return None, "We couldn't see a face."
    if not _allowed():
        return None, "Too many tries. Please sign in with your email and password, or with Google."
    best = {}
    for row in db.get_db().execute("SELECT f.user_id, f.prints, f.alt_prints FROM face_ids f JOIN users u ON u.id = f.user_id"):
        try:
            saved = json.loads(row["prints"]) + (json.loads(row["alt_prints"]) if row["alt_prints"] else [])
        except ValueError:
            continue
        d = min((_distance(p, s) for p in prints for s in saved), default=9)
        best[row["user_id"]] = min(d, best.get(row["user_id"], 9))
    if not best:
        return None, "Face ID isn't set up for any account yet."
    ranked = sorted(best.items(), key=lambda kv: kv[1])
    uid, d = ranked[0]
    if d > MATCH or (len(ranked) > 1 and ranked[1][1] - d < MARGIN):
        return None, None                   # not recognised (yet): the browser keeps looking
    conn = db.get_db()
    user = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    if user is None or not user["active"]:
        return None, "This account can't sign in. Contact the Security Services office."
    conn.execute("UPDATE face_ids SET last_used_at = ? WHERE user_id = ?", (utils.now_str(), uid))
    conn.commit()
    session.pop("face_tries", None)
    return user, None

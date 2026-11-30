"""Live alerts: when the detector records a violation, a notification drops in at the top of whatever page is open,
the way an iPhone shows a banner over the app you are in.

It arrives at once: each open page keeps a stream open (/alerts/stream, server-sent events), and the moment the detector's
record is saved, api.py calls announce(), which wakes every stream. A page that cannot keep a stream open (an old
browser, or a server that is busy) asks every few seconds instead (/alerts/poll); both give the same answer.

The office sees every new violation. A driver sees the ones recorded against their own verified plate, except a horn
still waiting for the office's review and anything dismissed."""
import json
import threading
import time
from datetime import datetime

from flask import Blueprint, Response, current_app, g, jsonify, request, stream_with_context, url_for

from . import db, utils

bp = Blueprint("alerts", __name__, url_prefix="/alerts")

MOST = 5         # at most this many come back at once; more than that are summed up in one banner
PING = 20        # seconds between keep-alive comments on a quiet stream
LIFE = 120       # a stream ends after this long and the browser opens a new one (and is asked to sign in again)

# announce() wakes the streams: a counter that only goes up, and a condition the streams wait on
_wake = threading.Condition()
_ticks = [0]
_open = [0]      # streams open now


def announce(_vid=None):
    """A violation was just saved: every open stream looks again at once."""
    with _wake:
        _ticks[0] += 1
        _wake.notify_all()


def _scope(t="v"):
    """The part of the query that keeps to what this person may be told about (t: the violations table's alias)."""
    if g.user["role"] == "admin":
        return "", ()
    return (f"AND {t}.user_id = ? AND {t}.status != 'dismissed' AND COALESCE({t}.sms_status, '') != 'awaiting_review'",
            (g.user["id"],))


def last_id():
    """Where things stand now (the newest record of all): the alerts a page will show are the ones after it."""
    if g.get("user") is None:
        return 0
    return db.get_db().execute("SELECT COALESCE(MAX(id), 0) FROM violations").fetchone()[0]


def _seconds_ago(created):
    try:
        then = datetime.strptime(created, utils.FMT).replace(tzinfo=utils.PH_TZ)
        return max(0, int((datetime.now(utils.PH_TZ) - then).total_seconds()))
    except (TypeError, ValueError):
        return None


def _item(v, admin):
    plate = utils.format_plate(v["plate"]) if v["plate"] else "Plate not read"
    if v["type"] == "speeding":
        title = "Speeding detected" if admin else "Speeding recorded"
        reading = f"{v['speed_kmh']:.1f} km/h" if v["speed_kmh"] is not None else ""
        if reading and v["speed_limit"] is not None:
            reading += f" (limit {v['speed_limit']:g})"
    else:
        title = "Horn detected" if admin else "Horn use recorded"
        reading = f"{v['db_level']:.0f} dB" if v["db_level"] is not None else ""
    parts = [plate, reading]
    if admin:
        parts.append(v["full_name"] or "")
        if v["sms_status"] == "awaiting_review":
            parts.append("needs your review")
    endpoint = "admin.violation_detail" if admin else "user.violation_detail"
    return {"id": v["id"], "title": title, "text": " · ".join(p for p in parts if p),
            "url": url_for(endpoint, vid=v["id"]), "kind": v["type"], "ago": _seconds_ago(v["created_at"])}


def _after(*values):
    for v in values:
        try:
            if v is not None and str(v).strip() != "":
                return max(0, int(v))
        except ValueError:
            pass
    return 0


@bp.route("/poll")
def poll():
    if g.get("user") is None:
        return jsonify(error="signed out"), 401
    return jsonify(_collect(_after(request.args.get("after"))))


def _collect(after):
    """What is new after this record, for the person signed in: at most MOST, oldest first, and how many more."""
    admin = g.user["role"] == "admin"
    where, args = _scope()
    conn = db.get_db()
    rows = conn.execute(
        "SELECT v.id, v.type, v.plate, v.speed_kmh, v.speed_limit, v.db_level, v.sms_status, v.created_at, "
        "u.full_name FROM violations v LEFT JOIN users u ON u.id = v.user_id "
        f"WHERE v.id > ? {where} "
        "ORDER BY v.id DESC LIMIT ?", (after, *args, MOST + 1)).fetchall()
    more = len(rows) > MOST
    count = conn.execute(f"SELECT COUNT(*) FROM violations v WHERE v.id > ? {where}",
                         (after, *args)).fetchone()[0] if more else len(rows)
    items = [_item(r, admin) for r in rows[:MOST]]
    items.reverse()                      # oldest first: the newest drops in last, on top
    return dict(last=max(last_id(), after), items=items, more=count - len(items),
                list_url=url_for("admin.violations" if admin else "user.violations"))


def _room():
    """How many streams this server can keep open without starving its other pages. Flask's own server starts a thread
    per visitor; a server with a fixed number of threads (waitress) must keep most of them for pages."""
    soft = request.environ.get("SERVER_SOFTWARE", "")
    if not request.environ.get("wsgi.multithread", False):
        return 0
    if current_app.config.get("STREAM_ROOM"):             # serve.py says how many its threads can spare
        return int(current_app.config["STREAM_ROOM"])
    return 40 if "Werkzeug" in soft else 2


@bp.route("/stream")
def stream():
    if g.get("user") is None:
        return jsonify(error="signed out"), 401
    with _wake:
        if _open[0] >= _room():
            return jsonify(error="busy"), 503            # the page asks every few seconds instead
        _open[0] += 1
    after = _after(request.headers.get("Last-Event-ID"), request.args.get("after"))
    done = []

    def release():                                       # once, however the stream ends (even before it starts)
        if not done:
            done.append(1)
            with _wake:
                _open[0] -= 1

    def events():
        nonlocal after
        yield "retry: 2000\n\n"
        end = time.monotonic() + LIFE
        uid = g.user["id"]
        while time.monotonic() < end:
            with _wake:
                seen = _ticks[0]
            if not db.get_db().execute("SELECT 1 FROM users WHERE id = ? AND active = 1", (uid,)).fetchone():
                return                                       # the account was turned off or deleted meanwhile
            found = _collect(after)
            if found["last"] != after or found["items"]:
                after = found["last"]
                yield f"id: {after}\ndata: {json.dumps(found)}\n\n"
            with _wake:
                if _ticks[0] == seen:                        # nothing new since that look: wait to be woken
                    _wake.wait(timeout=PING)
                woke = _ticks[0] != seen
            if not woke:
                yield ": still here\n\n"                    # keeps the line open, and finds a closed tab

    resp = Response(stream_with_context(events()), mimetype="text/event-stream")
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Accel-Buffering"] = "no"
    resp.call_on_close(release)
    return resp

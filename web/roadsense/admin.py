"""Administrator pages: dashboard, violations, reports, drivers, vehicles, settings."""
import csv
import io
import json
import os
import secrets
import re
from datetime import datetime, timedelta

import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from flask import (Blueprint, Response, abort, current_app, flash, g, jsonify, redirect,
                   render_template, request, send_from_directory, session, url_for)
from werkzeug.security import check_password_hash

from . import db, google, mailer, notify, push, security, sms, undo, utils

bp = Blueprint("admin", __name__, url_prefix="/admin")

PER_PAGE = 20
PER_LIST = 50          # Drivers, Vehicles and Repeat plates: one page of a long list (a whole year of them was slow)


def _page():
    try:
        return max(1, int(request.args.get("page", 1)))
    except ValueError:
        return 1


def _back_to(endpoint):
    """After an action on a list (deactivate, verify, remove...), back to the same page of it, with its search."""
    ref = request.referrer or ""
    base = url_for(endpoint)
    try:
        from urllib.parse import urlsplit
        u = urlsplit(ref)
        if u.netloc == request.host and u.path == base and "\\" not in ref:
            return base + ("?" + u.query if u.query else "")
    except ValueError:
        pass
    return base


@bp.before_request
def _guard():
    if g.user is None:
        return redirect(url_for("auth.login"))
    if g.user["role"] != "admin":
        abort(403)


def _device_status():
    """Where the camera and the microphone stand, as the detector last reported (it reports every 30 s, and at once
    when either changes). Returns the sentence shown on the live page, a level for its colour (ok, warn, bad) and
    the detector's own details (frame rate, records sent)."""
    beat = db.get_setting("heartbeat_at")
    info = db.get_setting("heartbeat_info") or ""
    running = False
    if beat:
        try:
            age = datetime.strptime(utils.now_str(), utils.FMT) - datetime.strptime(beat, utils.FMT)
            running = age < timedelta(seconds=90)
        except ValueError:
            pass
    cam = db.get_setting("heartbeat_camera", "") or ("online" if running else "")
    mic = db.get_setting("heartbeat_mic", "")
    if not mic:
        # an older detector puts "mic on" or "mic off" in its text instead
        m = re.search(r"\bmic (on|off)\b", info)
        mic = {"on": "online", "off": "offline"}.get(m.group(1), "") if m else ""
    if not running:
        sentence = ("Detector not running" if beat else "Detector not connected yet")
        return {"running": False, "camera": False, "mic": False, "mic_state": "", "mic_known": bool(mic),
                "sentence": sentence, "level": "bad", "details": "", "beat": beat}
    cam_on, mic_on = cam == "online", mic == "online"
    if cam_on and mic_on:
        sentence = "Camera and microphone connected"
    elif mic == "off":
        sentence = ("Camera connected" if cam_on else "Camera reconnecting") + \
            ", microphone off"
    elif not mic:
        sentence = ("Camera connected" if cam_on else "Camera reconnecting") + \
            ", microphone unknown (update the detector)"
    elif cam_on:
        sentence = "Camera connected, microphone reconnecting"
    elif mic_on:
        sentence = "Camera reconnecting, microphone connected"
    else:
        sentence = "Camera and microphone reconnecting"
    level = "ok" if cam_on and (mic_on or mic == "off") else ("warn" if cam_on or mic_on else "bad")
    # the second camera, the telephoto one that reads plates (the detector's plate_source; it still reports itself
    # as "plate camera"): the wide camera carries on without it
    if cam_on and re.search(r"\bplate camera offline\b", info):
        sentence += "; telephoto camera reconnecting"
        level = "warn" if level == "ok" else level
    details = friendly_details(info) if cam_on else ""
    return {"running": True, "camera": cam_on, "mic": mic_on, "mic_state": mic, "mic_known": bool(mic),
            "sentence": sentence, "level": level, "details": details, "beat": beat}


def friendly_details(info):
    """The detector's short report ("15 fps, 0 sent, plate camera view not found") in plain words, the way an Apple
    status line reads: short phrases in sentence case, set apart by a middle dot, saying what it means for you."""
    out = []
    for part in (p.strip() for p in (info or "").split(",")):
        if not part or re.fullmatch(r"mic (on|off)|plate camera offline", part):   # (said in the sentence already)
            continue
        m = re.fullmatch(r"(\d+) sent", part)
        if m:
            n = int(m.group(1))
            out.append("No violations sent yet" if n == 0 else f"{n} violation{'s' if n != 1 else ''} sent")
            continue
        m = re.fullmatch(r"(\d+) uploads waiting", part)
        if m:
            out.append(f"{m.group(1)} records waiting to upload")
            continue
        m = re.fullmatch(r"picture ([\d.]+) s behind the camera", part)
        if m:
            out.append(f"Catching up, {m.group(1)} s behind")
            continue
        words = {
            "plate camera view not found": "Telephoto camera can\u2019t find its view",
            "camera moved": "Camera moved since it was set up",
            "disk low": "Storage almost full",
            "NO GPU (slow)": "Running without the graphics card",
        }
        out.append(words.get(part, part[:1].upper() + part[1:]))
    return " \u00b7 ".join(out)


def _system_status():
    """Online or Offline, for the pill at the top of the dashboard and the live page.

    The camera is "in use" while the detector reports it online (it reports every 30 s).
    The microphone is "active" when that report says the microphone is open and hearing sound.
    Text messages are "active" when the SMS mode is Live and an API key is saved.
    The system is Online only when the camera, the microphone and the text messages are all active at
    the same time. If one is missing it is Offline.
    """
    dev = _device_status()
    mode = db.get_setting("sms_mode", "log")
    sms_on = mode == "live" and bool(db.get_setting("semaphore_api_key"))
    email_mode = db.get_setting("email_mode", "log")
    st = {"online": dev["camera"] and dev["mic"] and sms_on, "camera": dev["camera"], "mic": dev["mic"],
          "mic_known": dev["mic_known"], "mic_state": dev["mic_state"], "sms": sms_on, "sms_mode": mode, "beat": dev["beat"],
          "running": dev["running"], "email_mode": email_mode,
          "email": email_mode == "live" and mailer.enabled()}
    st["detail"] = _status_detail(st)
    return st


def _status_detail(st):
    """The tooltip of the Online/Offline pill: what each part is doing, and what is missing. Written here (not in the
    template) so the page and the live check every few seconds (live_status) say exactly the same thing."""
    if st["camera"]:
        cam = "Camera connected"
    elif st["running"]:
        cam = "Camera reconnecting"
    else:
        cam = ("Camera last seen " + utils.fmt_dt(st["beat"])) if st["beat"] else "Camera not connected yet"
    if st["mic"]:
        mic = "Microphone connected"
    elif st["mic_state"] == "off":
        mic = "Microphone off"
    elif st["mic_known"] or not st["running"]:
        mic = "Microphone offline"
    else:
        mic = "Microphone unknown (update the detector)"
    if st["sms"]:
        txt = "Texts on"
    else:
        txt = {"log": "Texts in test mode", "live": "Texts need an API key"}.get(st["sms_mode"], "Texts off")
    if st["email"]:
        mail = "Email on"
    else:
        mail = {"log": "Email in test mode", "live": "Email needs Gmail"}.get(st["email_mode"], "Email off")
    missing = [name for name, ok in (("camera", st["camera"]), ("microphone", st["mic"]), ("texts", st["sms"])) if not ok]
    why = "" if st["online"] else " Not ready: " + ", ".join(missing) + "."
    return f"{cam}. {mic}. {txt}. {mail}.{why}"


def _stream_base(stream_url):
    u = (stream_url or "").strip().rstrip("/")
    if not u:
        return None
    return u[:-len("/video_feed")] if u.endswith("/video_feed") else u


def _direct(url):
    """The address with "localhost" written as 127.0.0.1. Python asks for localhost's IPv6 address first, where the
    detector does not listen, and Windows tries a refused connection again before giving up: about a second lost
    on every piece of the live feed, which kept it stopping to load. (A browser tries both at once.)"""
    p = urllib.parse.urlsplit(url)
    if (p.hostname or "").lower() == "localhost":
        p = p._replace(netloc=p.netloc.lower().replace("localhost", "127.0.0.1", 1))
    return urllib.parse.urlunsplit(p)


def _stream_urls(stream_url):
    """The live feed with sound (HLS playlist) and the picture-only feed (motion-JPEG), both through this website
    (live_stream below). The feed address in Settings (http://localhost:5001) is the detector's, on this laptop:
    a browser elsewhere (the website online through Tailscale Funnel, a phone) cannot reach it, and an https page
    may not load from an http one, so the live feed stayed black online. Through the website it works anywhere the
    website does, and only for someone signed in."""
    if not _stream_base(stream_url):
        return None, None
    return (url_for("admin.live_stream", name="live/live.m3u8"), url_for("admin.live_stream", name="video_feed"))


_LIVE_FILE = re.compile(r"[A-Za-z0-9_.-]{1,80}\.(m3u8|ts|m4s|mp4|aac)")
_MJPEG_ROOM = threading.BoundedSemaphore(4)     # picture-only feeds open at once (each holds a server thread)


@bp.route("/live/stream/<path:name>")
def live_stream(name):
    """The detector's live feed, passed through: its playlist and pieces, or its picture-only feed."""
    base = _stream_base(db.get_setting("stream_url"))
    if not base:
        abort(404)
    if name == "video_feed":
        upstream = base + "/video_feed"
    elif name.startswith("live/") and (_LIVE_FILE.fullmatch(name[5:]) or
                                       (name.startswith("live/online/") and _LIVE_FILE.fullmatch(name[12:]))):
        upstream = base + "/" + name
    else:
        abort(404)
    mjpeg = name == "video_feed"
    if mjpeg and not _MJPEG_ROOM.acquire(blocking=False):
        abort(503)
    try:
        r = urllib.request.urlopen(_direct(upstream), timeout=6)
    except urllib.error.HTTPError as exc:
        if mjpeg:
            _MJPEG_ROOM.release()
        abort(exc.code if exc.code in (404, 503) else 502)
    except (urllib.error.URLError, OSError, ValueError):
        if mjpeg:
            _MJPEG_ROOM.release()
        abort(502)                                   # the detector is not running

    def gen():
        try:
            while True:
                chunk = r.read(64 * 1024) if not mjpeg else r.read1(64 * 1024)
                if not chunk:
                    break
                yield chunk
        finally:
            r.close()
            if mjpeg:
                _MJPEG_ROOM.release()

    headers = {"Cache-Control": "no-cache, no-store" if name.endswith(".m3u8") or mjpeg else "private, max-age=60",
               "X-Accel-Buffering": "no"}
    if not mjpeg and r.headers.get("Content-Length"):
        headers["Content-Length"] = r.headers["Content-Length"]   # (the player knows each piece's size at once)
    return Response(gen(), status=200, headers=headers,
                    content_type=r.headers.get("Content-Type", "application/octet-stream"), direct_passthrough=True)


# ---------- dashboard ----------
@bp.route("/")
def dashboard():
    conn = db.get_db()
    today = utils.today_str()
    # a horn heard with no vehicle in view is a lead to review, not a violation, until it is identified
    valid = "status != 'dismissed' AND COALESCE(horn_source, '') != 'none'"
    counts = conn.execute(f"SELECT COUNT(*), SUM(user_id IS NULL) FROM violations WHERE {valid}").fetchone()   # one pass
    stats = {
        "today": conn.execute(
            f"SELECT COUNT(*) FROM violations WHERE detected_at >= ? AND detected_at < ? AND {valid}",
            utils.day_span(today, today)).fetchone()[0],
        "drivers": conn.execute("SELECT COUNT(*) FROM users WHERE role = 'user'").fetchone()[0],
        "total": counts[0],
        "appeals": conn.execute("SELECT COUNT(*) FROM appeals WHERE status = 'pending'").fetchone()[0],
        "unmatched": counts[1] or 0,
        "unverified": conn.execute("SELECT COUNT(*) FROM vehicles WHERE verified = 0").fetchone()[0],
    }
    days = utils.last_days(7)
    rows = conn.execute(
        f"SELECT substr(detected_at,1,10) AS day, type, COUNT(*) AS c FROM violations "
        f"WHERE detected_at >= ? AND {valid} GROUP BY day, type", (days[0],)).fetchall()
    series = {d: {"speeding": 0, "honking": 0} for d in days}
    for r in rows:
        if r["day"] in series:
            series[r["day"]][r["type"]] = r["c"]
    peak = max([sum(v.values()) for v in series.values()] + [1])
    chart = [{
        "day": datetime.strptime(d, "%Y-%m-%d").strftime("%a"),
        "date": d,
        "speeding": v["speeding"], "honking": v["honking"],
        "total": v["speeding"] + v["honking"],
        "height": round(100 * (v["speeding"] + v["honking"]) / peak),
        "speeding_h": round(100 * v["speeding"] / max(v["speeding"] + v["honking"], 1)),
    } for d, v in series.items()]
    recent = conn.execute(
        "SELECT v.*, u.full_name FROM violations v LEFT JOIN users u ON u.id = v.user_id "
        "ORDER BY v.detected_at DESC, v.id DESC LIMIT 8").fetchall()
    return render_template("admin/dashboard.html", stats=stats, chart=chart, recent=recent,
                           status=_system_status(), attention=_attention(conn), hours=_busy_hours(conn, valid),
                           speed=_speed_week(conn, days[0]), horn=_horn_week(conn, days[0]), repeaters=_repeaters_week(conn, days[0]),
                           alerts=_alerts_today(conn, today), device=_device_status(),
                           received_today=conn.execute("SELECT COUNT(*) FROM violations WHERE detected_at >= ? AND detected_at < ?",
                                                       utils.day_span(today, today)).fetchone()[0])


# The dashboard's other panels. Each is one or two small queries over an index (a date range, or a short list such
# as the appeals waiting), so the dashboard stays quick with years of records.
def _attention(conn):
    """What is waiting for an administrator, the next one of each kind first (the oldest waiting)."""
    items = []
    n = conn.execute("SELECT COUNT(*) FROM appeals WHERE status = 'pending'").fetchone()[0]
    if n:
        a = conn.execute(
            "SELECT a.violation_id, a.kind, v.record_id, u.full_name FROM appeals a JOIN violations v ON v.id = a.violation_id "
            "LEFT JOIN users u ON u.id = a.user_id WHERE a.status = 'pending' ORDER BY a.created_at, a.id LIMIT 1").fetchone()
        items.append({"kind": "appeal", "n": n, "title": "appeal waiting" if n == 1 else "appeals waiting",
                      "detail": f"Next: {a['full_name'] or 'a driver'}, {a['record_id']}",
                      "href": url_for("admin.violation_detail", vid=a["violation_id"]), "go": "Review"})
    for vtype, kind, one, many, go in (("honking", "horn", "horn to confirm", "horns to confirm", "Listen"),
                                       ("speeding", "speed", "speeding record to confirm", "speeding records to confirm", "Check")):
        n = conn.execute("SELECT COUNT(*) FROM violations WHERE sms_status = 'awaiting_review' AND type = ? "
                         "AND status = 'flagged'", (vtype,)).fetchone()[0]
        if n:
            h = conn.execute("SELECT id, record_id FROM violations WHERE sms_status = 'awaiting_review' AND type = ? "
                             "AND status = 'flagged' ORDER BY detected_at, id LIMIT 1", (vtype,)).fetchone()
            items.append({"kind": kind, "n": n, "title": one if n == 1 else many,
                          "detail": f"Next: {h['record_id']}", "href": url_for("admin.violation_detail", vid=h["id"]),
                          "go": go})
    n = conn.execute("SELECT COUNT(*) FROM vehicles WHERE verified = 0").fetchone()[0]
    if n:
        p = conn.execute("SELECT v.plate, u.full_name FROM vehicles v JOIN users u ON u.id = v.user_id "
                         "WHERE v.verified = 0 ORDER BY v.created_at, v.id LIMIT 1").fetchone()
        items.append({"kind": "plate", "n": n, "title": "plate to verify" if n == 1 else "plates to verify",
                      "detail": f"Next: {utils.format_plate(p['plate'])}, {p['full_name']}" if p else "",
                      "href": url_for("admin.vehicles"), "go": "Verify"})
    n = conn.execute("SELECT COUNT(*) FROM violations WHERE plate IS NULL AND user_id IS NULL AND status != 'dismissed' "
                     "AND COALESCE(horn_source, '') != 'none'").fetchone()[0]
    if n:
        items.append({"kind": "unknown", "n": n, "title": "vehicle not identified" if n == 1 else "vehicles not identified",
                      "detail": "The plate was not read: check the photo", "href": url_for("admin.repeat") + "#unidentified",
                      "go": "Identify"})
    return items


def _hour_label(h):
    return f"{(h % 12) or 12} {'AM' if h < 12 else 'PM'}"


def _busy_hours(conn, valid):
    """Violations by hour of the day over the last 30 days, for when to post the guards."""
    since = utils.last_days(30)[0]
    rows = conn.execute(
        f"SELECT CAST(substr(detected_at, 12, 2) AS INTEGER) AS h, type, COUNT(*) AS c FROM violations "
        f"WHERE detected_at >= ? AND {valid} GROUP BY h, type", (since,)).fetchall()
    by = {h: {"speeding": 0, "honking": 0} for h in range(24)}
    for r in rows:
        if r["h"] in by:
            by[r["h"]][r["type"]] = r["c"]
    totals = {h: v["speeding"] + v["honking"] for h, v in by.items()}
    peak = max(list(totals.values()) + [1])
    top = max(range(24), key=lambda h: (totals[h], -h))
    return {"bars": [{"h": h, "label": _hour_label(h), "speeding": v["speeding"], "honking": v["honking"],
                      "total": totals[h], "height": round(100 * totals[h] / peak),
                      "speeding_h": round(100 * v["speeding"] / max(totals[h], 1))} for h, v in by.items()],
            "total": sum(totals.values()), "top": top if totals[top] else None,
            "top_label": f"{_hour_label(top)} to {_hour_label((top + 1) % 24)}", "top_n": totals[top]}


def _speed_week(conn, since):
    """Speeding over the last 7 days: how many, how fast on average, the fastest, and how far over the limit."""
    r = conn.execute(
        "SELECT COUNT(*) AS n, AVG(speed_kmh) AS avg, AVG(speed_kmh - speed_limit) AS over FROM violations "
        "WHERE detected_at >= ? AND type = 'speeding' AND status != 'dismissed' AND speed_kmh IS NOT NULL", (since,)).fetchone()
    top = conn.execute(
        "SELECT id, plate, speed_kmh, record_id FROM violations WHERE detected_at >= ? AND type = 'speeding' "
        "AND status != 'dismissed' AND speed_kmh IS NOT NULL ORDER BY speed_kmh DESC, detected_at DESC LIMIT 1",
        (since,)).fetchone()
    return {"n": r["n"], "avg": r["avg"], "over": r["over"], "top": top}


def _horn_week(conn, since):
    """Honking over the last 7 days, as _speed_week has speeding: how many, how loud on average, the loudest, and how
    far over the horn level set on the Settings page (the level now: it is not kept with each record)."""
    try:
        limit = float(db.get_setting("honk_db", "85"))
    except ValueError:
        limit = None
    r = conn.execute(
        "SELECT COUNT(*) AS n, AVG(db_level) AS avg FROM violations "
        "WHERE detected_at >= ? AND type = 'honking' AND status != 'dismissed' AND db_level IS NOT NULL", (since,)).fetchone()
    top = conn.execute(
        "SELECT id, plate, db_level, record_id FROM violations WHERE detected_at >= ? AND type = 'honking' "
        "AND status != 'dismissed' AND db_level IS NOT NULL ORDER BY db_level DESC, detected_at DESC LIMIT 1",
        (since,)).fetchone()
    over = r["avg"] - limit if r["n"] and limit is not None else None
    return {"n": r["n"], "avg": r["avg"], "over": over, "top": top}


def _repeaters_week(conn, since):
    """Vehicles with two or more violations in the last 7 days: a registered driver by name, any other by plate."""
    return conn.execute(
        "SELECT COALESCE('u' || v.user_id, 'p' || v.plate) AS who, MAX(v.user_id) AS user_id, MAX(u.full_name) AS full_name, "
        "MAX(v.plate) AS plate, COUNT(*) AS n, SUM(v.type = 'speeding') AS speeding, SUM(v.type = 'honking') AS honking, "
        "MAX(v.detected_at) AS last_at FROM violations v LEFT JOIN users u ON u.id = v.user_id "
        "WHERE v.detected_at >= ? AND (v.user_id IS NOT NULL OR v.plate IS NOT NULL) AND v.status != 'dismissed' "
        "AND COALESCE(v.horn_source, '') != 'none' "
        "GROUP BY who HAVING n >= 2 ORDER BY n DESC, last_at DESC LIMIT 5", (since,)).fetchall()


def _alerts_today(conn, today):
    """The texts and emails to drivers today, by how they went; the newest one that failed, to send again."""
    span = utils.day_span(today, today)
    out = {}
    for kind, table in (("sms", "sms_log"), ("email", "email_log")):
        counts = {r["status"]: r["c"] for r in conn.execute(
            f"SELECT status, COUNT(*) AS c FROM {table} WHERE created_at >= ? AND created_at < ? GROUP BY status", span)}
        out[kind] = {"sent": counts.get("sent", 0), "waiting": counts.get("queued", 0), "failed": counts.get("failed", 0),
                     "test": counts.get("logged", 0),
                     "off": counts.get("skipped", 0) + counts.get("cancelled", 0)}
    failed = conn.execute(
        "SELECT violation_id FROM (SELECT violation_id, created_at FROM sms_log WHERE status = 'failed' AND created_at >= ? AND created_at < ? "
        "UNION ALL SELECT violation_id, created_at FROM email_log WHERE status = 'failed' AND created_at >= ? AND created_at < ?) "
        "WHERE violation_id IS NOT NULL ORDER BY created_at DESC LIMIT 1", span + span).fetchone()
    out["failed_href"] = url_for("admin.violation_detail", vid=failed[0]) if failed else None
    out["any"] = any(sum(out[k].values()) for k in ("sms", "email"))
    return out


# ---------- violations ----------
def _violation_filters(args):
    where, params = utils.violation_filters(args)
    return ("WHERE " + " AND ".join(where)) if where else "", params


@bp.route("/violations")
def violations():
    conn = db.get_db()
    clause, params = _violation_filters(request.args)
    counts = conn.execute("SELECT COALESCE(SUM(v.type = 'speeding'), 0) AS s, COALESCE(SUM(v.type = 'honking'), 0) AS h, "
                          f"COUNT(*) AS n FROM violations v {clause}", params).fetchone()
    total = counts["n"]
    try:
        page = max(1, int(request.args.get("page", 1)))
    except ValueError:
        page = 1
    rows = conn.execute(
        f"SELECT v.*, u.full_name FROM violations v LEFT JOIN users u ON u.id = v.user_id {clause} "
        "ORDER BY v.detected_at DESC, v.id DESC LIMIT ? OFFSET ?",
        params + [PER_PAGE, (page - 1) * PER_PAGE]).fetchall()
    pages = max(1, -(-total // PER_PAGE))
    args = {k: v for k, v in request.args.items() if k != "page" and v}
    return render_template("admin/violations.html", rows=rows, total=total, page=page, pages=pages, args=args,
                           n_speeding=counts["s"], n_honking=counts["h"])


@bp.route("/violations/<int:vid>")
def violation_detail(vid):
    conn = db.get_db()
    v = conn.execute(
        "SELECT v.*, u.full_name, u.email, u.phone FROM violations v "
        "LEFT JOIN users u ON u.id = v.user_id WHERE v.id = ?", (vid,)).fetchone()
    if v is None:
        abort(404)
    appeals = conn.execute("SELECT * FROM appeals WHERE violation_id = ? ORDER BY id", (vid,)).fetchall()
    sms_rows = conn.execute("SELECT * FROM sms_log WHERE violation_id = ? ORDER BY id", (vid,)).fetchall()
    email_rows = conn.execute("SELECT * FROM email_log WHERE violation_id = ? ORDER BY id", (vid,)).fetchall()
    pending = any(a["status"] == "pending" for a in appeals)
    awaiting = v["sms_status"] == "awaiting_review" and v["status"] == "flagged"
    can_review = v["status"] in ("flagged", "under_review") and (
        pending or awaiting or db.get_setting("allow_direct_review") == "1")
    return render_template("admin/violation.html", v=v, appeals=appeals, sms_rows=sms_rows, email_rows=email_rows,
                           can_review=can_review, pending=pending, awaiting=awaiting,
                           can_dismiss=v["status"] != "dismissed")


def _remove_violations(ids, keep=None):
    """Delete violations with their appeals, text-message and email logs and photo files. Returns how many.
    keep: an undo.Undo that copies the rows first and sets the files aside, so the delete can be undone."""
    conn = db.get_db()
    ids = list(ids)
    if keep is not None:
        keep.take("violations", "id", ids).take("appeals", "violation_id", ids)
        keep.take("sms_log", "violation_id", ids).take("email_log", "violation_id", ids)
    users, plates, photos = set(), set(), []
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        marks = ",".join("?" * len(part))
        for row in conn.execute(f"SELECT user_id, plate, image_path, video_path, audio_path FROM violations WHERE id IN ({marks})", part):
            if row["user_id"] is not None:
                users.add(row["user_id"])
            else:
                plates.add(row["plate"])
            if row["image_path"]:
                photos.append(row["image_path"])
            if row["video_path"]:
                photos.append(row["video_path"])
            if row["audio_path"]:
                photos.append(row["audio_path"])
        conn.execute(f"DELETE FROM sms_log WHERE violation_id IN ({marks})", part)
        conn.execute(f"DELETE FROM email_log WHERE violation_id IN ({marks})", part)
        conn.execute(f"DELETE FROM appeals WHERE violation_id IN ({marks})", part)
        conn.execute(f"DELETE FROM violations WHERE id IN ({marks})", part)
    conn.commit()
    folder = current_app.config["EVIDENCE_DIR"]
    for name in photos:
        if keep is not None:
            keep.keep_file(name)                               # set aside until the undo time is over
            continue
        path = os.path.join(folder, os.path.basename(name))   # never leave the evidence folder
        try:
            os.remove(path)
        except OSError:
            pass
    for uid in users:
        db.recompute_offenses(uid)   # offense numbers close up after a delete
    for plate in plates:
        db.recompute_plate_offenses(plate)   # a None plate renumbers the unidentified ones
    return len(ids)


@bp.route("/violations/<int:vid>/delete", methods=["POST"])
def delete_violation(vid):
    row = db.get_db().execute("SELECT record_id FROM violations WHERE id = ?", (vid,)).fetchone()
    if row is None:
        abort(404)
    name = row["record_id"] or vid
    keep = undo.Undo(f"Violation {name} deleted.", f"Violation {name} is back.")
    _remove_violations([vid], keep)
    keep.save()
    back = request.form.get("back", "")           # the list page it was deleted from, with its filters and page
    if back.startswith("/admin/violations") and not back.startswith("//") and "\\" not in back and "\n" not in back:
        return redirect(back)
    return redirect(url_for("admin.violations"))


@bp.route("/violations/delete-matching", methods=["POST"])
def delete_matching_violations():
    """Delete every violation that matches the filters on the list page (all of them with no filter)."""
    if request.form.get("confirm", "").strip() != "DELETE":
        flash("Nothing deleted. Type DELETE to confirm.", "error")
        return redirect(url_for("admin.violations"))
    clause, params = _violation_filters(request.form)
    found = db.get_db().execute(f"SELECT v.id, v.type FROM violations v {clause}", params).fetchall()
    phrase = utils.count_phrase(sum(r["type"] == "speeding" for r in found), sum(r["type"] == "honking" for r in found))
    if not found:
        flash(f"Deleted {phrase}.", "ok")
        return redirect(url_for("admin.violations"))
    keep = undo.Undo(f"Deleted {phrase}.", f"Brought back {phrase}.")
    _remove_violations([r["id"] for r in found], keep)
    keep.save()
    return redirect(url_for("admin.violations"))


@bp.route("/violations/<int:vid>/resend-sms", methods=["POST"])
def resend_sms(vid):
    conn = db.get_db()
    row = conn.execute("SELECT * FROM sms_log WHERE violation_id = ? AND status IN ('queued', 'failed') "
                       "ORDER BY id DESC LIMIT 1", (vid,)).fetchone()
    if row is None:
        flash("No unsent text.", "error")
    elif db.get_setting("sms_mode", "log") != "live":
        flash("Texts are off. Turn them on in Settings.", "error")
    else:
        status = sms.retry_one({**dict(row), "attempts": 0})   # an admin's try starts the count again
        flash({"sent": "Text sent.",
               "queued": "Couldn’t reach the text service. Retrying automatically.",
               }.get(status, "Text not sent. See the log below."),
              "ok" if status == "sent" else "error")
    return redirect(url_for("admin.violation_detail", vid=vid))


@bp.route("/violations/<int:vid>/resend-email", methods=["POST"])
def resend_email(vid):
    conn = db.get_db()
    row = conn.execute("SELECT * FROM email_log WHERE violation_id = ? AND status IN ('queued', 'failed') "
                       "ORDER BY id DESC LIMIT 1", (vid,)).fetchone()
    if row is None:
        flash("No unsent email.", "error")
    elif db.get_setting("email_mode", "log") != "live":
        flash("Emails are off. Turn them on in Settings.", "error")
    else:
        status = mailer.retry_one({**dict(row), "attempts": 0})   # an admin's try starts the count again
        flash({"sent": "Email sent.",
               "queued": "Couldn’t reach Gmail. Retrying automatically.",
               }.get(status, "Email not sent. See the log below."),
              "ok" if status == "sent" else "error")
    return redirect(url_for("admin.violation_detail", vid=vid))


@bp.route("/violations/<int:vid>/decision", methods=["POST"])
def decide(vid):
    conn = db.get_db()
    v = conn.execute("SELECT * FROM violations WHERE id = ?", (vid,)).fetchone()
    if v is None:
        abort(404)
    decision = request.form.get("decision")
    note = request.form.get("note", "").strip()[:500]
    if decision not in ("resolved", "dismissed", "restored"):
        abort(400)
    if decision == "restored":
        if v["status"] != "dismissed":
            flash("Only a dismissed violation can be restored.", "error")
            return redirect(url_for("admin.violation_detail", vid=vid))
        conn.execute("UPDATE violations SET status = 'flagged' WHERE id = ?", (vid,))
        conn.commit()
        db.recompute_offenses(v["user_id"])
        if v["user_id"] is None:
            db.recompute_plate_offenses(v["plate"])
        flash("Restored.", "ok")
        return redirect(url_for("admin.violation_detail", vid=vid))
    pending = conn.execute(
        "SELECT 1 FROM appeals WHERE violation_id = ? AND status = 'pending'", (vid,)).fetchone()
    awaiting = v["sms_status"] == "awaiting_review"
    if v["status"] == "dismissed" or (decision == "resolved" and (
            v["status"] not in ("flagged", "under_review") or not (
                pending or awaiting or db.get_setting("allow_direct_review") == "1"))):
        flash("You can close this after the driver appeals.", "error")
        return redirect(url_for("admin.violation_detail", vid=vid))
    conn.execute("UPDATE violations SET status = ? WHERE id = ?", (decision, vid))
    conn.execute(
        "UPDATE appeals SET status = 'reviewed', admin_note = ?, reviewed_at = ? "
        "WHERE violation_id = ? AND status = 'pending'", (note or None, utils.now_str(), vid))
    if decision == "dismissed":
        # A false detection must not text or email anyone: cancel messages still waiting to be sent.
        notify.cancel([vid], "Violation dismissed")
    conn.commit()
    db.recompute_offenses(v["user_id"])
    if v["user_id"] is None:
        db.recompute_plate_offenses(v["plate"])
    flash("Marked as " + utils.label(decision).lower() + ".", "ok")
    return redirect(url_for("admin.violation_detail", vid=vid))


@bp.route("/violations/<int:vid>/confirm-horn", methods=["POST"])
def confirm_horn(vid):
    """The administrator watched the clip and agrees: the vehicle in it honked, or (speeding) the speed and the vehicle
    are right, and the plate is the one shown. Now the driver is texted and emailed."""
    conn = db.get_db()
    v = conn.execute("SELECT * FROM violations WHERE id = ?", (vid,)).fetchone()
    if v is None:
        abort(404)
    if v["sms_status"] != "awaiting_review":
        flash("This record doesn’t need review.", "error")
        return redirect(url_for("admin.violation_detail", vid=vid))
    what = "Horn confirmed." if v["type"] == "honking" else "Record confirmed."
    if v["user_id"] is None:
        conn.execute("UPDATE violations SET sms_status = 'not_registered', email_status = 'not_registered' "
                     "WHERE id = ?", (vid,))
        conn.commit()
        flash(what + " Plate not registered, so no one was notified.", "ok")
    else:
        flash(what + " " + notify.summary(*notify.driver(vid, v["user_id"])), "ok")
    return redirect(url_for("admin.violation_detail", vid=vid))


@bp.route("/violations/<int:vid>/set-plate", methods=["POST"])
def set_plate(vid):
    """The plate was not read, or was read wrongly, but the photo or video shows it. Enter it by hand."""
    conn = db.get_db()
    v = conn.execute("SELECT * FROM violations WHERE id = ?", (vid,)).fetchone()
    if v is None:
        abort(404)
    plate = utils.normalize_plate(request.form.get("plate", ""))
    old_plate, old_user = v["plate"], v["user_id"]
    if plate and plate == old_plate:
        flash("The record already has this plate.", "error")
    elif not utils.valid_plate(plate):
        flash("Enter a valid plate number, like ABC 1234.", "error")
    else:
        vehicle = conn.execute("SELECT id, user_id FROM vehicles WHERE plate = ? AND verified = 1",
                               (plate,)).fetchone()
        conn.execute("UPDATE violations SET plate = ?, plate_confidence = NULL, vehicle_id = ?, user_id = ?, "
                     "horn_source = CASE WHEN horn_source IS NOT NULL THEN 'identified' END "
                     "WHERE id = ?", (plate, vehicle["id"] if vehicle else None,
                                      vehicle["user_id"] if vehicle else None, vid))
        conn.commit()
        if old_user is not None:
            db.recompute_offenses(old_user)            # a corrected plate leaves its old owner's count
        elif old_plate:
            db.recompute_plate_offenses(old_plate)
        if vehicle:
            db.recompute_offenses(vehicle["user_id"])
        else:
            db.recompute_plate_offenses(plate)
        db.recompute_plate_offenses(None)        # the unidentified ones close up
        if notify.already_told(v) or v["status"] == "dismissed":
            pass                                   # never text or email a second driver for the same record
        elif vehicle and (v["type"] == "honking" or v["sms_status"] == "awaiting_review"
                          or notify.review_reasons(dict(v))):
            notify.hold(vid)       # the rest of the record is still to be checked (a typed plate is not checked again)
        elif vehicle:
            notify.driver(vid, vehicle["user_id"])
        flash(f"Plate {'corrected to' if old_plate else 'set to'} {plate}.", "ok")
    return redirect(url_for("admin.violation_detail", vid=vid))


@bp.route("/repeat")
def repeat():
    """Plates that are not registered to a driver and keep violating, for the guards at the exit."""
    conn = db.get_db()
    total = conn.execute(
        "SELECT COUNT(*) FROM (SELECT 1 FROM violations WHERE user_id IS NULL AND plate IS NOT NULL "
        "AND status != 'dismissed' GROUP BY plate HAVING COUNT(*) >= 2)").fetchone()[0]
    pages = max(1, -(-total // PER_LIST))
    page = min(_page(), pages)
    rows = conn.execute(
        "SELECT plate, COUNT(*) AS n, MIN(detected_at) AS first_at, MAX(detected_at) AS last_at, "
        "SUM(type = 'speeding') AS speeding, SUM(type = 'honking') AS honking, MAX(vehicle_class) AS kind "
        "FROM violations WHERE user_id IS NULL AND plate IS NOT NULL AND status != 'dismissed' "
        "GROUP BY plate HAVING n >= 2 ORDER BY n DESC, last_at DESC LIMIT ? OFFSET ?",
        (PER_LIST, (page - 1) * PER_LIST)).fetchall()
    unknown = conn.execute(
        "SELECT id, record_id, type, detected_at, vehicle_class FROM violations "
        "WHERE plate IS NULL AND user_id IS NULL AND status != 'dismissed' AND COALESCE(horn_source, '') != 'none' "
        "ORDER BY detected_at DESC LIMIT 30").fetchall()
    return render_template("admin/repeat.html", rows=rows, unknown=unknown, page=page, pages=pages)


@bp.route("/evidence/<int:vid>")
def evidence(vid):
    row = db.get_db().execute("SELECT image_path FROM violations WHERE id = ?", (vid,)).fetchone()
    if row is None or not row["image_path"]:
        abort(404)
    resp = send_from_directory(current_app.config["EVIDENCE_DIR"], row["image_path"])
    resp.headers["Cache-Control"] = "private, max-age=3600"
    return resp


@bp.route("/clip/<int:vid>")
def clip(vid):
    row = db.get_db().execute("SELECT video_path FROM violations WHERE id = ?", (vid,)).fetchone()
    if row is None or not row["video_path"]:
        abort(404)
    resp = send_from_directory(current_app.config["EVIDENCE_DIR"], row["video_path"], mimetype="video/mp4")
    resp.headers["Cache-Control"] = "private, max-age=3600"
    return resp


@bp.route("/sound/<int:vid>")
def sound(vid):
    row = db.get_db().execute("SELECT audio_path FROM violations WHERE id = ?", (vid,)).fetchone()
    if row is None or not row["audio_path"]:
        abort(404)
    resp = send_from_directory(current_app.config["EVIDENCE_DIR"], row["audio_path"], mimetype="audio/wav")
    resp.headers["Cache-Control"] = "private, max-age=3600"
    return resp


# ---------- live feed ----------
@bp.route("/live")
def live():
    hls_url, mjpeg_url = _stream_urls(db.get_setting("stream_url"))
    # the detector's lighter copy, for watching from outside the laptop (live.js picks it there, when it exists)
    online_url = url_for("admin.live_stream", name="live/online/live.m3u8") if hls_url else None
    return render_template("admin/live.html", stream_url=db.get_setting("stream_url"), hls_url=hls_url,
                           online_url=online_url, mjpeg_url=mjpeg_url, status=_system_status(), dev=_device_status())


@bp.route("/live/status")
def live_status():
    """The camera and microphone status for the live page, which asks every few seconds."""
    dev = _device_status()
    st = _system_status()
    resp = jsonify(sentence=dev["sentence"], level=dev["level"], details=dev["details"], running=dev["running"],
                   camera=dev["camera"], mic=dev["mic"], online=st["online"], online_detail=st["detail"])
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ---------- reports ----------
def _report_data(date_from, date_to):
    conn = db.get_db()
    base = "detected_at >= ? AND detected_at < ? AND status != 'dismissed' AND COALESCE(horn_source, '') != 'none'"
    p = utils.day_span(date_from, date_to)
    by_type = {r["type"]: r["c"] for r in conn.execute(
        f"SELECT type, COUNT(*) c FROM violations WHERE {base} GROUP BY type", p)}
    by_day = conn.execute(
        f"SELECT substr(detected_at,1,10) day, SUM(type='speeding') s, SUM(type='honking') h "
        f"FROM violations WHERE {base} GROUP BY day ORDER BY day", p).fetchall()
    top = conn.execute(
        "SELECT v.plate, u.full_name, COUNT(*) c FROM violations v "
        "LEFT JOIN users u ON u.id = v.user_id "
        "WHERE v.detected_at >= ? AND v.detected_at < ? AND v.status != 'dismissed' "
        "AND v.plate IS NOT NULL GROUP BY v.plate ORDER BY c DESC, v.plate LIMIT 10", p).fetchall()
    return by_type, by_day, top


def _range():
    today = utils.today_str()
    start = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=29)).strftime("%Y-%m-%d")
    f = request.args.get("date_from", "")
    t = request.args.get("date_to", "")
    return (f if utils.DATE_RE.match(f) else start), (t if utils.DATE_RE.match(t) else today)


@bp.route("/reports")
def reports():
    date_from, date_to = _range()
    by_type, by_day, top = _report_data(date_from, date_to)
    return render_template("admin/reports.html", date_from=date_from, date_to=date_to,
                           by_type=by_type, by_day=by_day, top=top,
                           total=sum(by_type.values()))


def _safe_cell(value):
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


@bp.route("/reports.csv")
def reports_csv():
    date_from, date_to = _range()
    rows = db.get_db().execute(
        "SELECT v.record_id, v.detected_at, v.type, v.plate, u.full_name, v.speed_kmh, v.speed_limit, "
        "v.db_level, v.offense_no, v.status FROM violations v LEFT JOIN users u ON u.id = v.user_id "
        "WHERE v.detected_at >= ? AND v.detected_at < ? ORDER BY v.detected_at",
        utils.day_span(date_from, date_to)).fetchall()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Record ID", "Detected at", "Type", "Plate", "Driver", "Speed (km/h)",
                     "Speed limit", "Horn level (dB)", "Offense no.", "Status"])
    for r in rows:
        writer.writerow([_safe_cell(r[k]) for k in r.keys()])
    return Response(buf.getvalue(), mimetype="text/csv", headers={
        "Content-Disposition": f"attachment; filename=roadsense_{date_from}_to_{date_to}.csv"})


# ---------- drivers ----------
@bp.route("/users")
def users():
    conn = db.get_db()
    q = request.args.get("q", "").strip()[:80]
    where, params = "u.role = 'user'", []                  # drivers only: admins are not drivers
    if q:
        like = f"%{q}%"
        where += (" AND (u.full_name LIKE ? OR u.email LIKE ? OR u.phone LIKE ? OR u.gate_pass_no LIKE ? "
                  "OR u.id IN (SELECT user_id FROM vehicles WHERE plate LIKE ?))")
        params = [like, like, like, like, f"%{utils.normalize_plate(q) or q}%"]
    total = conn.execute(f"SELECT COUNT(*) FROM users u WHERE {where}", params).fetchone()[0]
    everyone = total if not q else conn.execute("SELECT COUNT(*) FROM users WHERE role = 'user'").fetchone()[0]
    pages = max(1, -(-total // PER_LIST))
    page = min(_page(), pages)
    # the counts are worked out for the one page shown, not for every driver
    rows = conn.execute(
        "SELECT u.*, (SELECT COUNT(*) FROM vehicles v WHERE v.user_id = u.id) AS vehicles, "
        "(SELECT COUNT(*) FROM violations x WHERE x.user_id = u.id AND x.status != 'dismissed') AS violations "
        f"FROM (SELECT * FROM users u WHERE {where} ORDER BY u.full_name, u.id LIMIT ? OFFSET ?) u ORDER BY u.full_name, u.id",
        params + [PER_LIST, (page - 1) * PER_LIST]).fetchall()
    return render_template("admin/users.html", rows=rows, q=q, page=page, pages=pages, total=total,
                           searchable=everyone > PER_LIST or bool(q))


@bp.route("/users/<int:uid>/toggle", methods=["POST"])
def toggle_user(uid):
    if uid == g.user["id"]:
        flash("You can't deactivate your own account.", "error")
        return redirect(url_for("admin.users"))
    conn = db.get_db()
    row = conn.execute("SELECT active, full_name FROM users WHERE id = ?", (uid,)).fetchone()
    if row is None:
        abort(404)
    name = row["full_name"]
    keep = undo.Undo(f"{name}'s account " + ("deactivated." if row["active"] else "reactivated."),
                     f"{name}'s account is " + ("active again." if row["active"] else "deactivated again."))
    keep.take("users", "id", [uid])
    conn.execute("UPDATE users SET active = ? WHERE id = ?", (0 if row["active"] else 1, uid))
    conn.commit()
    keep.save()
    return redirect(_back_to("admin.users"))


@bp.route("/account", methods=["GET", "POST"])
def account():
    """The administrator's own name, mobile number (for reset codes by SMS) and password."""
    if request.method == "POST":
        category, message = utils.update_account(g.user, request.form, phone_required=False)
        flash(message, category)
        return redirect(url_for("admin.account"))
    return render_template("admin/account.html", **security.page_context())


# ---------- two-step sign-in and notifications on this device (security.py; drivers have the same on Profile) ----------
@bp.route("/two-step/start", methods=["POST"])
def two_step_start():
    return security.two_step_start(url_for("admin.account"))


@bp.route("/two-step/cancel", methods=["POST"])
def two_step_cancel():
    return security.two_step_cancel(url_for("admin.account"))


@bp.route("/two-step/confirm", methods=["POST"])
def two_step_confirm():
    return security.two_step_confirm(url_for("admin.account"), flash)


@bp.route("/two-step/codes", methods=["POST"])
def two_step_codes():
    return security.two_step_codes(url_for("admin.account"), flash)


@bp.route("/two-step/off", methods=["POST"])
def two_step_off():
    return security.two_step_off(url_for("admin.account"), flash)


@bp.route("/push/key")
def push_key():
    return security.push_key()


@bp.route("/push/subscribe", methods=["POST"])
def push_subscribe():
    return security.push_subscribe()


@bp.route("/push/unsubscribe", methods=["POST"])
def push_unsubscribe():
    return security.push_unsubscribe()


@bp.route("/push/test", methods=["POST"])
def push_test():
    return security.push_test("You will be told here when a record needs your check.", "/admin/")

@bp.route("/faceid/add", methods=["POST"])
def face_add():
    return security.face_add()


@bp.route("/faceid/alternate", methods=["POST"])
def face_alt_start():
    return security.face_alt_start()


@bp.route("/faceid/remove", methods=["POST"])
def face_remove():
    return security.face_remove(url_for("admin.account"), flash)



def _driver_to_delete(uid):
    """The driver to delete, or None with a message. Administrators and yourself cannot be deleted here."""
    row = db.get_db().execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    if row is None:
        abort(404)
    if row["id"] == g.user["id"]:
        flash("You can't delete your own account.", "error")
        return None
    if row["role"] != "user":
        flash("Administrators can’t be deleted. Deactivate instead.", "error")
        return None
    return row


@bp.route("/users/<int:uid>/delete", methods=["GET", "POST"])
def delete_user(uid):
    """Remove a driver who has left (graduated, resigned): the account, the plates and the appeals go.

    The violations stay as records of what the camera saw. They keep the plate, the photos and the clips, but
    are no longer tied to a person, and the plate is traced on its own again."""
    row = _driver_to_delete(uid)
    if row is None:
        return redirect(url_for("admin.users"))
    conn = db.get_db()
    plates = [r["plate"] for r in conn.execute("SELECT plate FROM vehicles WHERE user_id = ?", (uid,))]
    if request.method == "POST":
        if request.form.get("confirm", "").strip() != "DELETE":
            flash("Nothing deleted. Type DELETE to confirm.", "error")
            return redirect(url_for("admin.delete_user", uid=uid))
        vids = [r["id"] for r in conn.execute("SELECT id FROM violations WHERE user_id = ?", (uid,))]
        keep = undo.Undo(f"{row['full_name']} was deleted. Their {len(vids)} violation record{'' if len(vids) == 1 else 's'} "
                         "stay in the system under the plate.",
                         f"{row['full_name']} is back, with their plates and appeals.")
        keep.take("users", "id", [uid]).take("vehicles", "user_id", [uid]).take("violations", "user_id", [uid])
        keep.take("appeals", "user_id", [uid]).take("password_resets", "user_id", [uid]).take("face_ids", "user_id", [uid])
        keep.take("sms_log", "violation_id", vids).take("email_log", "violation_id", vids)
        for chunk in (vids[i:i + 500] for i in range(0, len(vids), 500)):
            marks = ",".join("?" * len(chunk))
            # nothing more is texted or emailed to a person who is gone, and their number and address are not
            # kept in the logs
            notify.cancel(chunk, "Driver account deleted", waiting=False)
            conn.execute(f"UPDATE sms_log SET phone = '(deleted driver)' WHERE violation_id IN ({marks})", chunk)
            conn.execute(f"UPDATE email_log SET address = '(deleted driver)' WHERE violation_id IN ({marks})", chunk)
        conn.execute("UPDATE violations SET user_id = NULL, vehicle_id = NULL, offense_no = NULL WHERE user_id = ?", (uid,))
        conn.execute("DELETE FROM appeals WHERE user_id = ?", (uid,))
        conn.execute("DELETE FROM vehicles WHERE user_id = ?", (uid,))
        conn.execute("DELETE FROM password_resets WHERE user_id = ?", (uid,))
        conn.execute("DELETE FROM users WHERE id = ?", (uid,))
        conn.commit()
        for plate in plates:
            db.recompute_plate_offenses(plate)
        keep.save()
        return redirect(url_for("admin.users"))
    counts = {
        "vehicles": len(plates),
        "violations": conn.execute("SELECT COUNT(*) FROM violations WHERE user_id = ?", (uid,)).fetchone()[0],
        "appeals": conn.execute("SELECT COUNT(*) FROM appeals WHERE user_id = ?", (uid,)).fetchone()[0],
    }
    return render_template("admin/user_delete.html", u=row, plates=plates, counts=counts)


# ---------- vehicles ----------
def _link_past(vehicle):
    conn = db.get_db()
    conn.execute(
        "UPDATE violations SET vehicle_id = ?, user_id = ? WHERE plate = ? AND vehicle_id IS NULL",
        (vehicle["id"], vehicle["user_id"], vehicle["plate"]))
    conn.commit()
    db.recompute_offenses(vehicle["user_id"])


def _unlink(vehicle):
    conn = db.get_db()
    conn.execute("UPDATE violations SET vehicle_id = NULL, user_id = NULL, offense_no = NULL "
                 "WHERE vehicle_id = ?", (vehicle["id"],))
    conn.commit()
    db.recompute_offenses(vehicle["user_id"])
    db.recompute_plate_offenses(vehicle["plate"])


@bp.route("/vehicles")
def vehicles():
    conn = db.get_db()
    q = request.args.get("q", "").strip()[:80]
    where, params = "1", []
    if q:
        like = f"%{q}%"
        where = "(v.plate LIKE ? OR u.full_name LIKE ? OR u.gate_pass_no LIKE ?)"
        params = [f"%{utils.normalize_plate(q) or q}%", like, like]
    total = conn.execute(f"SELECT COUNT(*) FROM vehicles v JOIN users u ON u.id = v.user_id WHERE {where}", params).fetchone()[0]
    everyone = total if not q else conn.execute("SELECT COUNT(*) FROM vehicles").fetchone()[0]
    pages = max(1, -(-total // PER_LIST))
    page = min(_page(), pages)
    rows = conn.execute(
        f"SELECT v.*, u.full_name, u.gate_pass_no FROM vehicles v JOIN users u ON u.id = v.user_id WHERE {where} "
        "ORDER BY v.verified, v.plate LIMIT ? OFFSET ?", params + [PER_LIST, (page - 1) * PER_LIST]).fetchall()
    drivers = conn.execute("SELECT id, full_name FROM users WHERE role = 'user' AND active = 1 "
                           "ORDER BY full_name").fetchall()
    return render_template("admin/vehicles.html", rows=rows, drivers=drivers, q=q, page=page, pages=pages,
                           total=total, searchable=everyone > PER_LIST or bool(q))


@bp.route("/vehicles/add", methods=["POST"])
def add_vehicle():
    conn = db.get_db()
    plate = utils.normalize_plate(request.form.get("plate", ""))
    vtype = request.form.get("vehicle_type")
    vtype = vtype if vtype in ("car", "motorcycle", "other") else "car"
    owner = conn.execute("SELECT id FROM users WHERE id = ? AND role = 'user'",
                         (request.form.get("user_id", 0),)).fetchone()
    if not owner or not utils.valid_plate(plate):
        flash("Choose a driver and enter a valid plate, like ABC 1234.", "error")
    elif conn.execute("SELECT 1 FROM vehicles WHERE plate = ?", (plate,)).fetchone():
        flash("That plate is already registered.", "error")
    else:
        cur = conn.execute(
            "INSERT INTO vehicles(user_id, plate, vehicle_type, verified, created_at) VALUES (?, ?, ?, 1, ?)",
            (owner["id"], plate, vtype, utils.now_str()))
        conn.commit()
        _link_past(conn.execute("SELECT * FROM vehicles WHERE id = ?", (cur.lastrowid,)).fetchone())
        flash(f"{plate} added and verified.", "ok")
    return redirect(_back_to("admin.vehicles"))


@bp.route("/vehicles/<int:vid>/verify", methods=["POST"])
def verify_vehicle(vid):
    conn = db.get_db()
    vehicle = conn.execute("SELECT * FROM vehicles WHERE id = ?", (vid,)).fetchone()
    if vehicle is None:
        abort(404)
    if vehicle["verified"]:
        conn.execute("UPDATE vehicles SET verified = 0 WHERE id = ?", (vid,))
        conn.commit()
        _unlink(vehicle)
        flash(f"{vehicle['plate']} is no longer verified.", "ok")
    else:
        conn.execute("UPDATE vehicles SET verified = 1 WHERE id = ?", (vid,))
        conn.commit()
        _link_past(vehicle)
        flash(f"{vehicle['plate']} verified. Past violations now count for the driver.", "ok")
    return redirect(_back_to("admin.vehicles"))


@bp.route("/vehicles/<int:vid>/delete", methods=["POST"])
def delete_vehicle(vid):
    conn = db.get_db()
    vehicle = conn.execute("SELECT * FROM vehicles WHERE id = ?", (vid,)).fetchone()
    if vehicle is None:
        abort(404)
    keep = undo.Undo(f"{utils.format_plate(vehicle['plate'])} removed.", f"{utils.format_plate(vehicle['plate'])} is back.")
    keep.take("vehicles", "id", [vid]).take("violations", "vehicle_id", [vid])
    _unlink(vehicle)
    conn.execute("DELETE FROM vehicles WHERE id = ?", (vid,))
    conn.commit()
    keep.save()
    return redirect(_back_to("admin.vehicles"))


# ---------- settings ----------
HORN_BAR_DEFAULT = 0.3       # the detector's own bar when it has not said yet (its horn_model_min_score)


def _detector_horn_bar():
    """The detector's own bar for a horn (0..1), as its last heartbeat said; None before it has said."""
    try:
        text = db.get_setting("detector_horn_min_score", "")
        return float(text) if str(text).strip() != "" else None
    except (TypeError, ValueError):
        return None


@bp.route("/settings", methods=["GET", "POST"])
def settings():
    if request.method == "POST":
        errors = []
        f = request.form

        def num(name, low, high):
            try:
                value = float(f.get(name, ""))
            except ValueError:
                errors.append(f"{name.replace('_', ' ').capitalize()} must be a number.")
                return None
            if not low <= value <= high:
                errors.append(f"{name.replace('_', ' ').capitalize()} must be between {low} and {high}.")
                return None
            return value

        speed = num("speed_limit", 1, 60)
        honk_db = num("honk_db", 40, 140)
        honk_s = num("honk_min_seconds", 0.1, 10)
        mode = f.get("sms_mode")
        if mode not in ("off", "log", "live"):
            errors.append("Choose an SMS mode.")
        email_mode = f.get("email_mode", "log")
        if email_mode not in ("off", "log", "live"):
            errors.append("Choose a mode for violation emails.")
        public_url = f.get("public_url", "").strip().rstrip("/")
        if public_url and not public_url.startswith(("http://", "https://")):
            errors.append("The website address for emails must start with http:// or https://.")
        sender = f.get("semaphore_sender", "").strip()
        if sender and not (sender.isalnum() and len(sender) <= 11):
            errors.append("The sender name can use up to 11 letters and digits.")
        stream = f.get("stream_url", "").strip()
        if stream and not stream.startswith(("http://", "https://")):
            errors.append("The live feed address must start with http:// or https://.")
        smtp_user = f.get("smtp_user", "").strip().lower()
        if smtp_user and not utils.EMAIL_RE.match(smtp_user):
            errors.append("Enter the Gmail address as a normal email, like name@gmail.com.")
        def optional(name, low, high, blank=False):
            """A review threshold: kept as it is when the form does not have it."""
            if name not in f:
                return db.get_setting(name)
            text = f.get(name, "").strip()
            if blank and text == "":
                return ""
            value = num(name, low, high)
            return None if value is None else f"{value:g}"
        review_mode = f.get("review_mode", db.get_setting("review_mode", "auto"))
        if review_mode not in ("auto", "all"):
            errors.append("Choose when records are checked.")
        def percent(name, stored, low, high, label, blank=False):
            """A confidence typed as a percentage (90), kept as the detector reads it (0.9). The old field, with
            the decimal itself, is still accepted."""
            if name not in f:
                return optional(stored, low / 100.0, high / 100.0, blank)
            text = f.get(name, "").strip().rstrip("%").strip()
            if blank and text == "":
                return ""
            try:
                value = float(text)
            except ValueError:
                errors.append(f"{label} must be a number.")
                return None
            if not low <= value <= high:
                errors.append(f"{label} must be between {low:g}% and {high:g}%.")
                return None
            return f"{value / 100.0:g}"
        plate_min_conf = percent("plate_min_pct", "plate_min_conf", 50, 100, "Plate confidence")
        horn_min_score = percent("horn_min_pct", "horn_min_score", 0, 100, "Horn confidence", blank=True)
        # The field starts at the detector's own bar (what its sound model needs to send a horn at all): left there,
        # or set to 0, it keeps following the detector; only a higher number holds weaker horns for review.
        own = _detector_horn_bar()
        bar = own if own is not None else HORN_BAR_DEFAULT
        if horn_min_score and (float(horn_min_score) == 0 or abs(float(horn_min_score) - bar) < 0.005):
            horn_min_score = ""
        speed_auto_margin = optional("speed_auto_margin", 0, 30)
        speed_max_plausible = optional("speed_max_plausible", 20, 200)
        keep_days = optional("evidence_keep_days", 0, 3650)
        backup_dir = f.get("backup_dir", db.get_setting("backup_dir", "")).strip()
        if backup_dir and not re.match(r"^([A-Za-z]:[\\/]|\\\\|/)", backup_dir):
            errors.append("The backup folder must be a full path, like E:\\RoadSenseBackup.")
        gid = f.get("google_client_id", "").strip()
        if gid and (len(gid) > 200 or any(ch.isspace() for ch in gid)):
            errors.append("Check the Google client ID: it is one long line with no spaces.")
        if errors:
            for e in errors:
                flash(e, "error")
        else:
            db.set_setting("smtp_user", smtp_user)
            if f.get("smtp_password", "").strip():
                db.set_setting("smtp_password", "".join(f["smtp_password"].split()))
            if not smtp_user:
                db.set_setting("smtp_password", "")              # clearing the address turns email codes off
            db.set_setting("google_client_id", gid)
            if f.get("google_client_secret", "").strip():
                db.set_setting("google_client_secret", f["google_client_secret"].strip())
            if not gid:
                db.set_setting("google_client_secret", "")      # clearing the ID turns Google sign-in off
            db.set_setting("speed_limit", f"{speed:g}")
            db.set_setting("honk_db", f"{honk_db:g}")
            db.set_setting("honk_min_seconds", f"{honk_s:g}")
            db.set_setting("sms_mode", mode)
            db.set_setting("email_mode", email_mode)
            db.set_setting("public_url", public_url)
            db.set_setting("semaphore_sender", sender)
            db.set_setting("stream_url", stream)
            db.set_setting("allow_direct_review", "1" if f.get("allow_direct_review") else "0")
            db.set_setting("review_mode", review_mode)
            for key, value in (("plate_min_conf", plate_min_conf), ("horn_min_score", horn_min_score),
                               ("speed_auto_margin", speed_auto_margin), ("speed_max_plausible", speed_max_plausible),
                               ("evidence_keep_days", None if keep_days is None else str(int(float(keep_days))))):
                db.set_setting(key, value)
            db.set_setting("backup_dir", backup_dir)
            if "turnstile_site_key" in f:
                db.set_setting("turnstile_site_key", f.get("turnstile_site_key", "").strip())
                if f.get("turnstile_secret", "").strip():
                    db.set_setting("turnstile_secret", f["turnstile_secret"].strip())
                # the switch (shown once both keys are saved): on means the check is asked; off keeps the keys.
                # Keys saved for the first time turn it on.
                if f.get("turnstile_switch"):
                    db.set_setting("turnstile_off", "0" if f.get("turnstile_on") else "1")
                else:
                    db.set_setting("turnstile_off", "0")
            if "review_mode" in f:            # (the boxes below are on the same form as the mode)
                db.set_setting("horn_blame_nearest", "1" if f.get("horn_blame_nearest") else "0")
                db.set_setting("review_alerts", "1" if f.get("review_alerts") else "0")
                db.set_setting("device_alerts", "1" if f.get("device_alerts") else "0")
            if f.get("semaphore_api_key", "").strip():
                db.set_setting("semaphore_api_key", f["semaphore_api_key"].strip())
            flash("Settings saved.", "ok")
        return redirect(url_for("admin.settings"))
    keys = ("speed_limit", "honk_db", "honk_min_seconds", "sms_mode", "email_mode", "public_url", "semaphore_sender",
            "stream_url", "allow_direct_review", "review_mode", "plate_min_conf", "horn_min_score", "speed_auto_margin",
            "speed_max_plausible", "horn_blame_nearest", "review_alerts",       # (the API key is never put in the page)
            "backup_dir", "backup_status", "evidence_keep_days", "device_alerts")
    s = {k: db.get_setting(k) for k in keys}

    def pct(value):
        try:
            return f"{float(value) * 100:g}" if str(value).strip() != "" else ""
        except ValueError:
            return ""
    s["plate_min_pct"], s["horn_min_pct"] = pct(s["plate_min_conf"]), pct(s["horn_min_score"])
    # a blank (or 0) Horn Confidence follows the detector: the page shows the detector's own number there
    own = _detector_horn_bar()
    s["horn_own_pct"] = f"{own * 100:.0f}" if own is not None else ""
    if s["horn_min_pct"] in ("", "0"):
        s["horn_min_pct"] = s["horn_own_pct"] or f"{HORN_BAR_DEFAULT * 100:.0f}"
    s["has_semaphore_key"] = bool(db.get_setting("semaphore_api_key"))
    from . import captcha
    s["turnstile_site_key"] = db.get_setting("turnstile_site_key", "")
    s["has_turnstile_secret"] = bool(db.get_setting("turnstile_secret", ""))
    s["turnstile_on"] = captcha.enabled()
    s["turnstile_keys"] = bool(s["turnstile_site_key"] and s["has_turnstile_secret"])
    s["smtp_user"] = db.get_setting("smtp_user")
    s["has_smtp_password"] = bool(db.get_setting("smtp_password"))
    s["smtp_env"] = bool(os.environ.get("ROADSENSE_SMTP_USER") and os.environ.get("ROADSENSE_SMTP_PASSWORD"))
    s["mail_on"] = mailer.enabled()
    s["google_client_id"] = db.get_setting("google_client_id")
    s["has_google_secret"] = bool(db.get_setting("google_client_secret"))
    s["google_env"] = bool(os.environ.get("ROADSENSE_GOOGLE_CLIENT_ID") and os.environ.get("ROADSENSE_GOOGLE_CLIENT_SECRET"))
    s["google_on"] = google.enabled()
    s["google_redirect"] = url_for("auth.google_callback", _external=True)
    return render_template("admin/settings.html", s=s)


@bp.route("/settings/test-email", methods=["POST"])
def test_email():
    """Send a test email to the administrator who is logged in, and say what happened."""
    if not mailer.enabled():
        flash("Add the Gmail address and app password first.", "error")
    else:
        status, detail = mailer.send_test(g.user["email"])
        if status == "sent":
            flash(f"Test email sent to {g.user['email']}. Check Spam if you don’t see it.", "ok")
        else:
            flash(detail, "error")
    return redirect(url_for("admin.settings"))


@bp.route("/settings/backup", methods=["POST"])
def backup_now():
    from . import maintenance
    ok, text = maintenance.backup_now()
    flash(text, "ok" if ok else "error")
    return redirect(url_for("admin.settings"))


@bp.route("/settings/api-key/show", methods=["POST"])
def show_key():
    """The detector's API key, the way Apple's Passwords shows a saved password: never written into the page, given
    only to an administrator who types their own password again, a few times at most."""
    now = time.time()
    tries = [t for t in session.get("key_tries", []) if now - t < 600]
    if len(tries) >= 5:
        return jsonify(ok=False, error="Too many wrong passwords. Try again in 10 minutes."), 429
    row = db.get_db().execute("SELECT password_hash FROM users WHERE id = ?", (g.user["id"],)).fetchone()
    if not row or not check_password_hash(row["password_hash"], request.form.get("password", "")):
        session["key_tries"] = tries + [now]
        left = 5 - len(tries) - 1
        return jsonify(ok=False, error="Incorrect password." + (f" {left} tries left." if left <= 2 else "")), 403
    session.pop("key_tries", None)
    resp = jsonify(ok=True, key=db.get_setting("api_key"))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.route("/settings/api-key", methods=["POST"])
def regenerate_key():
    db.set_setting("api_key", secrets.token_urlsafe(32))
    flash("New key created. Add it to the detector.", "ok")
    return redirect(url_for("admin.settings"))

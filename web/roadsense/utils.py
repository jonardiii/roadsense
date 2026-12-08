"""Shared helpers: time, validation, CSRF, access control, template filters."""
import functools
import re
import secrets
from datetime import datetime, timedelta, timezone

from flask import abort, g, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from . import db

PH_TZ = timezone(timedelta(hours=8))  # Philippines has no daylight saving
FMT = "%Y-%m-%d %H:%M:%S"
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ---------- time ----------
def now_str():
    return datetime.now(PH_TZ).strftime(FMT)


def today_str():
    return now_str()[:10]


def last_days(n):
    today = datetime.now(PH_TZ).date()
    return [(today - timedelta(days=i)).isoformat() for i in range(n - 1, -1, -1)]


def parse_dt(value):
    """Accept an ISO 8601 string from the detector and return local time text."""
    if not value:
        return now_str()
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("detected_at must be an ISO 8601 date and time")
    if dt.tzinfo:
        dt = dt.astimezone(PH_TZ)
    return dt.strftime(FMT)


def fmt_dt(value):
    if not value:
        return ""
    try:
        dt = datetime.strptime(value, FMT)
    except ValueError:
        return value
    return f"{dt.day} {dt:%b %Y}, {dt.strftime('%I:%M %p').lstrip('0')}"


def fmt_when(value):
    """The date and the time for a table cell: each stays whole, and a narrow column breaks only between them."""
    from markupsafe import Markup, escape
    text = fmt_dt(value)
    if ", " not in text:
        return text
    day, time = text.rsplit(", ", 1)
    return Markup('<span class="nw">{},</span> <span class="nw">{}</span>').format(escape(day), escape(time))


def fmt_day(value):
    """2026-11-19 -> 19 Nov 2026, the way dates read everywhere else."""
    try:
        d = datetime.strptime(str(value)[:10], "%Y-%m-%d")
    except ValueError:
        return value or ""
    return f"{d.day} {d:%b %Y}"


# ---------- validation ----------
def normalize_plate(text):
    return re.sub(r"[^A-Z0-9]", "", (text or "").upper())


VEHICLE_CLASSES = ("car", "motorcycle", "other", "van", "jeepney", "tricycle", "bus", "truck", "multicab")   # the last six are older records


def format_plate(plate):
    """How a plate is shown. It is stored without spaces so it can be matched, but a car plate is
    printed with a space (ABC 1234) and a motorcycle plate without one (1234AB). A temporary plate of
    ten digits is shown as 1201-401686. Anything else is shown as it is."""
    plate = plate or ""
    if re.fullmatch(r"[A-Z]{3}\d{3,4}", plate):
        return f"{plate[:3]} {plate[3:]}"
    if re.fullmatch(r"\d{10}", plate):
        return f"{plate[:4]}-{plate[4:]}"
    return plate


def valid_plate(plate):
    return bool(5 <= len(plate) <= 8 and re.search(r"[A-Z]", plate) and re.search(r"\d", plate))


def normalize_phone(text):
    digits = re.sub(r"[\s\-()]", "", text or "")
    m = re.fullmatch(r"(?:\+?63|0)(9\d{9})", digits)
    return "0" + m.group(1) if m else None


# A speeding and a honking record of one vehicle on one pass: the detector gives both the same vehicle_ref (its track);
# for records from before that, the same plate within a minute and a half of each other. A dismissed one doesn't count.
PAIR_SQL = ("o.id != v.id AND o.type != v.type AND o.status != 'dismissed' AND "
            "((v.vehicle_ref IS NOT NULL AND o.vehicle_ref = v.vehicle_ref) OR "
            "(v.plate IS NOT NULL AND o.plate = v.plate AND "
            "o.detected_at BETWEEN datetime(v.detected_at, '-90 seconds') AND datetime(v.detected_at, '+90 seconds')))")


def also(v):
    """The other violation of the same vehicle on the same pass (a speeding one for a horn, or the other way round),
    or None: {id, record_id, type, user_id, detected_at}. For kind()."""
    try:
        return db.get_db().execute(
            f"SELECT o.id, o.record_id, o.type, o.user_id, o.detected_at FROM violations v JOIN violations o ON {PAIR_SQL} "
            "WHERE v.id = ? ORDER BY ABS(julianday(o.detected_at) - julianday(v.detected_at)), o.id LIMIT 1",
            (v["id"],)).fetchone()
    except (KeyError, IndexError, TypeError):
        return None


def kind(v, o=False, mine=False):
    """What a record is, in words: "Speeding", "Honking", or for a vehicle that did both on the same pass "Speeding and
    Honking" or "Honking and Speeding", whichever it did first named first (the record's own time, then the order the
    records came in). o: also(v), when the page already has it (None: it has none). mine: a driver's page, which names the other record
    only when it is the driver's too."""
    if o is False:
        o = also(v)
    if not o or (mine and o["user_id"] != v["user_id"]):
        return label(v["type"])
    first, second = (o, v) if (o["detected_at"], o["id"]) < (v["detected_at"], v["id"]) else (v, o)
    return f"{label(first['type'])} and {label(second['type'])}"


def violation_filters(args):
    """The WHERE clause and its values for the violation filters (plate, type, status, from and to dates), the same
    for the administrator's list and the driver's own. A From date later than the To date is read the other way round
    instead of matching nothing."""
    where, params = [], []
    plate = normalize_plate(args.get("q", ""))
    if plate:
        where.append("v.plate LIKE ?")
        params.append(f"%{plate}%")
    if args.get("type") in ("speeding", "honking"):
        where.append("v.type = ?")
        params.append(args["type"])
    if args.get("status") in ("flagged", "under_review", "resolved", "dismissed"):
        where.append("v.status = ?")
        params.append(args["status"])
    start = args.get("date_from", "") if DATE_RE.match(args.get("date_from", "")) else ""
    end = args.get("date_to", "") if DATE_RE.match(args.get("date_to", "")) else ""
    if start and end and start > end:
        start, end = end, start
    if start:
        where.append("v.detected_at >= ?")
        params.append(start)
    if end:
        where.append("v.detected_at < ?")
        params.append(day_span(end, end)[1])
    return where, params


def day_span(first, last):
    """Days first..last (YYYY-MM-DD, both included) as a range on detected_at: (first, just after last). The same
    rows as comparing substr(detected_at,1,10), but the database can use its index on detected_at instead of reading
    every row (detected_at always starts with the date, and "~" sorts after anything that follows the date)."""
    return first, last + "~"


def next_step(offense_no):
    """What the campus rules require after the nth offense."""
    if not offense_no:
        return ""
    if offense_no == 1:
        return "Send an appeal or apology."
    if offense_no == 2:
        return "Report to Security Services in person."
    return "Your gate pass is suspended."


# ---------- images ----------
def image_extension(data):
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    return None


def is_mp4(data):
    return len(data) > 12 and data[4:8] == b"ftyp"


def is_wav(data):
    return len(data) > 44 and data[:4] == b"RIFF" and data[8:12] == b"WAVE"


# ---------- CSRF ----------
def csrf_token():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_urlsafe(32)
    return session["_csrf"]


def csrf_protect():
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.blueprint != "api":
        sent = request.form.get("csrf_token", "")
        expected = session.get("_csrf", "")
        if not sent or not expected or not secrets.compare_digest(sent, expected):
            abort(400, "Your session expired. Reload the page and try again.")


# ---------- current user ----------
def load_user():
    g.user = None
    uid = session.get("uid")
    if uid:
        row = db.get_db().execute(
            "SELECT * FROM users WHERE id = ? AND active = 1", (uid,)
        ).fetchone()
        if row is None:
            session.clear()
        g.user = row


def update_account(user, form, phone_required):
    """Save the name and mobile number, or change the password, from an account form.
    Returns (category, message) to flash. Used by the driver Profile page and the administrator Account page."""
    conn = db.get_db()
    if form.get("action") == "password":
        if not check_password_hash(user["password_hash"], form.get("current", "")):
            return "error", "Your current password is incorrect."
        new = form.get("new", "")
        if len(new) < 8 or new != form.get("confirm", ""):
            return "error", "New password must be at least 8 characters and match."
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?",
                     (generate_password_hash(new), user["id"]))
        conn.commit()
        return "ok", "Password changed."
    name = form.get("full_name", "").strip()
    raw_phone = form.get("phone", "").strip()
    phone = normalize_phone(raw_phone) if raw_phone else None
    if not 2 <= len(name) <= 80 or (raw_phone and not phone) or (phone_required and not phone):
        return "error", ("Enter your name and a mobile number, like 09171234567." if phone_required
                         else "Enter your name. Mobile number is optional, like 09171234567.")
    conn.execute("UPDATE users SET full_name = ?, phone = ? WHERE id = ?", (name, phone, user["id"]))
    conn.commit()
    return "ok", "Profile saved." if phone_required else "Account saved."


def home_for(user):
    return url_for("admin.dashboard" if user["role"] == "admin" else "user.dashboard")


def login_required(view):
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            return redirect(url_for("auth.login"))
        return view(*args, **kwargs)

    return wrapped


def count_phrase(speeding, honking):
    """'1 speeding violation', '2 honking violations', or, when both kinds are there, '3 speeding and 2 honking violations'."""
    if speeding and honking:
        return f"{speeding} speeding and {honking} honking violations"
    for n, name in ((speeding, "speeding"), (honking, "honking")):
        if n:
            return f"{n} {name} violation{'' if n == 1 else 's'}"
    return "no violations"


def inject_globals():
    return {"csrf_token": csrf_token, "violation_count": count_phrase}


LABELS = {
    "flagged": "Flagged",
    "under_review": "Under Review",
    "resolved": "Resolved",
    "dismissed": "Dismissed",
    "speeding": "Speeding",
    "honking": "Honking",
}


def label(value):
    return LABELS.get(value, value)


# The sound model's names (AudioSet's) in everyday words.
SOUND_NAMES = {
    "vehicle horn, car horn, honking": "Car horn", "air horn, truck horn": "Truck horn", "toot": "Short horn beep",
    "car alarm": "Car alarm", "train horn": "Train horn", "foghorn": "Foghorn", "bicycle bell": "Bicycle bell",
    "siren": "Siren", "police car (siren)": "Police siren", "ambulance (siren)": "Ambulance siren",
    "fire engine, fire truck (siren)": "Fire truck siren", "civil defense siren": "Siren",
    "emergency vehicle": "Emergency vehicle", "beep, bleep": "Beep", "buzzer": "Buzzer", "alarm": "Alarm",
    "whistle": "Whistle", "speech": "Someone talking", "music": "Music", "vehicle": "Vehicle", "car": "Car",
    "engine": "Engine", "motorcycle": "Motorcycle", "truck": "Truck", "bus": "Bus",
    "traffic noise, roadway noise": "Traffic", "idling": "Engine idling", "accelerating, revving, vroom": "Revving engine",
}


def _sound_name(raw):
    name = SOUND_NAMES.get(raw.strip().lower())
    if name:
        return name
    plain = re.sub(r"\s*\(.*?\)", "", raw).split(",")[0].strip()
    return plain[:1].upper() + plain[1:] if plain else raw.strip()


def sounds(note):
    """What the sound model heard, in plain words: {"name": "Car horn", "pct": 75, "also": "truck horn (42%) and
    short horn beep (18%)"}. None when the note cannot be read (the page then shows it as it is)."""
    heard = []
    for part in (note or "").split(";"):
        m = re.match(r"\s*(.+?)\s+([0-9]*\.?[0-9]+)\s*$", part)
        if not m:
            continue
        score = float(m.group(2))
        heard.append((_sound_name(m.group(1)), round(score * 100) if score <= 1 else round(score)))
    if not heard:
        return None
    rest = [f"{n.lower() if not n.isupper() else n} ({p}%)" for n, p in heard[1:] if p > 0]
    also = rest[0] if len(rest) == 1 else (", ".join(rest[:-1]) + " and " + rest[-1] if rest else "")
    return {"name": heard[0][0], "pct": heard[0][1], "also": also}


def one_address():
    """The website has one address on this laptop: http://localhost:<port>. Opened as http://127.0.0.1:<port>, a page
    moves to the same page on localhost. Google's sign-in only accepts the exact return address registered in Google
    Cloud, so an address that changed with how the site was opened made it refuse ("redirect_uri_mismatch"). The
    detector's calls (/api) and files (/static) are answered on either address."""
    if request.method not in ("GET", "HEAD") or request.path.startswith(("/api/", "/static/")):
        return None
    host = request.host or ""
    name, _, port = host.rpartition(":") if not host.endswith("]") else (host, "", "")
    if not name:
        name, port = host, ""
    if name in ("127.0.0.1", "[::1]"):
        from flask import redirect
        to = request.url.replace("//" + host, "//localhost" + (":" + port if port else ""), 1)
        return redirect(to, code=302)
    return None

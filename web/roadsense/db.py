"""SQLite access, schema, settings and offense numbering."""
import secrets
import sqlite3

from flask import current_app, g

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  full_name TEXT NOT NULL,
  email TEXT NOT NULL UNIQUE COLLATE NOCASE,
  phone TEXT,
  gate_pass_no TEXT,
  password_hash TEXT NOT NULL,
  google_sub TEXT,
  role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('admin','user')),
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS vehicles (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  plate TEXT NOT NULL UNIQUE,
  vehicle_type TEXT NOT NULL DEFAULT 'car',
  verified INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS violations (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  record_id TEXT UNIQUE,
  type TEXT NOT NULL CHECK (type IN ('speeding','honking')),
  plate TEXT,
  plate_confidence REAL,
  vehicle_class TEXT,
  vehicle_id INTEGER REFERENCES vehicles(id) ON DELETE SET NULL,
  user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  speed_kmh REAL,
  speed_limit REAL,
  db_level REAL,
  image_path TEXT,
  video_path TEXT,
  audio_path TEXT,
  sound_note TEXT,
  horn_source TEXT,
  detected_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'flagged'
    CHECK (status IN ('flagged','under_review','resolved','dismissed')),
  offense_no INTEGER,
  sms_status TEXT,
  email_status TEXT,
  event_id TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_viol_detected ON violations(detected_at);
CREATE INDEX IF NOT EXISTS idx_viol_user ON violations(user_id);
CREATE INDEX IF NOT EXISTS idx_viol_plate ON violations(plate);
-- lookups that otherwise read a whole table on every page (a driver's vehicles, a record's appeals and messages,
-- the plates not registered to anyone); databases made before these get them on the next start
CREATE INDEX IF NOT EXISTS idx_viol_unregistered ON violations(plate, detected_at) WHERE user_id IS NULL;
CREATE INDEX IF NOT EXISTS idx_vehicles_user ON vehicles(user_id);
CREATE INDEX IF NOT EXISTS idx_viol_awaiting ON violations(detected_at) WHERE sms_status = 'awaiting_review';

CREATE TABLE IF NOT EXISTS appeals (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  violation_id INTEGER NOT NULL REFERENCES violations(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('apology','dispute')),
  message TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','reviewed')),
  admin_note TEXT,
  created_at TEXT NOT NULL,
  reviewed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_appeals_viol ON appeals(violation_id);

CREATE TABLE IF NOT EXISTS sms_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  violation_id INTEGER REFERENCES violations(id) ON DELETE SET NULL,
  phone TEXT NOT NULL,
  message TEXT NOT NULL,
  status TEXT NOT NULL,
  detail TEXT,
  attempts INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sms_viol ON sms_log(violation_id);
CREATE INDEX IF NOT EXISTS idx_sms_created ON sms_log(created_at);

CREATE TABLE IF NOT EXISTS email_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  violation_id INTEGER REFERENCES violations(id) ON DELETE SET NULL,
  address TEXT NOT NULL,
  subject TEXT NOT NULL,
  body TEXT NOT NULL,
  status TEXT NOT NULL,
  detail TEXT,
  attempts INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_email_viol ON email_log(violation_id);
CREATE INDEX IF NOT EXISTS idx_email_created ON email_log(created_at);

CREATE TABLE IF NOT EXISTS password_resets (
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  code_hash TEXT NOT NULL,
  expires_at REAL NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0,
  sent_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS undo_log (
  token TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  message TEXT NOT NULL,
  data TEXT NOT NULL,
  files TEXT NOT NULL DEFAULT '[]',
  expires_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS push_subscriptions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  endpoint TEXT NOT NULL UNIQUE,
  p256dh TEXT NOT NULL,
  auth TEXT NOT NULL,
  created_at TEXT NOT NULL
);

-- Face ID (faceid.py): each person's face prints from the laptop camera (128 numbers per look, never a picture)
CREATE TABLE IF NOT EXISTS face_ids (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
  prints TEXT NOT NULL,
  created_at TEXT NOT NULL,
  last_used_at TEXT
);

CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
"""

DEFAULT_SETTINGS = {
    "speed_limit": "10",
    "honk_db": "85",
    "honk_min_seconds": "1",
    "sms_mode": "log",          # off | log (dry run) | live
    "email_mode": "log",        # violation emails: off | log (dry run) | live (through the Gmail account below)
    "public_url": "",           # the website's address for the link in violation emails, like http://192.168.1.5:5000
    "semaphore_api_key": "",
    "semaphore_sender": "",
    "stream_url": "",
    "horn_needs_review": "1",    # (older setting, no longer on the Settings page: see review_mode)
    # When a record waits for an administrator before its driver is told (notify.review_reasons):
    "review_mode": "auto",       # auto = only when the detector is unsure; all = every record
    "plate_min_conf": "0.90",    # a plate read with less confidence than this is checked first
    "horn_min_score": "",        # a horn scored lower than this is checked first (blank: the detector's own level)
    "speed_auto_margin": "5",    # km/h over the limit needed when the detector sends no 95% range for a speed
    "speed_max_plausible": "60", # a faster reading at the gate is checked first (the tracking may have slipped)
    "horn_blame_nearest": "0",   # 1 = with several vehicles in view, the clearly nearest one is taken as the honker
    "review_alerts": "1",        # 1 = text and email the administrators when records are waiting (every 10 min at most)
    "review_alert_at": "",       # when they were last told
    "review_alert_last": "0",    # the newest record they were told about
    "backup_dir": "",            # where the daily backup goes (blank: the website's own backups folder, database only)
    "backup_at": "",
    "backup_status": "",
    "evidence_keep_days": "0",   # photos, clips and sounds older than this are deleted (0: kept)
    "retention_at": "",
    "device_alerts": "1",        # 1 = tell the administrators when the detector, camera or microphone goes offline
    "watch_problem": "",
    "watch_since": "",
    "watch_alerted": "",
    "allow_direct_review": "0",  # 1 = admins may close a violation without an appeal
    "heartbeat_at": "",
    "heartbeat_info": "",
    "heartbeat_camera": "",      # online | offline, as the detector last reported
    "heartbeat_mic": "",         # online | offline | off
    "google_client_id": "",
    "google_client_secret": "",
    "smtp_user": "",
    "smtp_password": "",
}


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(_err=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_db():
    conn = get_db()
    conn.executescript(SCHEMA)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(violations)")}
    user_cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)")}
    if "google_sub" not in user_cols:                  # Sign in with Google
        conn.execute("ALTER TABLE users ADD COLUMN google_sub TEXT")
    for name, kind in (("totp_secret", "TEXT"), ("totp_backup", "TEXT"), ("totp_last", "INTEGER"), ("totp_since", "TEXT")):
        if name not in user_cols:                      # two-step sign-in for administrators (totp.py)
            conn.execute(f"ALTER TABLE users ADD COLUMN {name} {kind}")
    if "attempts" not in {r["name"] for r in conn.execute("PRAGMA table_info(sms_log)")}:
        conn.execute("ALTER TABLE sms_log ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0")
    if "vehicle_class" not in cols:      # databases made before vehicle kinds were recorded
        conn.execute("ALTER TABLE violations ADD COLUMN vehicle_class TEXT")
    if "sound_note" not in cols:         # what the horn sound model heard
        conn.execute("ALTER TABLE violations ADD COLUMN sound_note TEXT")
    if "horn_source" not in cols:        # where a horn came from: none (no vehicle in view), several, entering, identified
        conn.execute("ALTER TABLE violations ADD COLUMN horn_source TEXT")
    if "video_path" not in cols:         # databases made before video clips
        conn.execute("ALTER TABLE violations ADD COLUMN video_path TEXT")
    if "audio_path" not in cols:         # databases made before the separate sound clips
        conn.execute("ALTER TABLE violations ADD COLUMN audio_path TEXT")
    if "email_status" not in cols:       # databases made before violation emails
        conn.execute("ALTER TABLE violations ADD COLUMN email_status TEXT")
    if "event_id" not in cols:           # databases made before the detector numbered its records
        conn.execute("ALTER TABLE violations ADD COLUMN event_id TEXT")
    # how sure the detector was, and why a record waits for an administrator (or was sent without one)
    for name, kind in (("horn_score", "REAL"), ("speed_low_kmh", "REAL"), ("track_frames", "INTEGER"),
                       ("overlapped", "INTEGER"), ("plate_reads", "INTEGER"), ("nearest_plate", "TEXT"),
                       ("review_reason", "TEXT"), ("auto_sent", "INTEGER"), ("pushed", "INTEGER"),
                       ("evidence_removed_at", "TEXT"), ("vehicle_ref", "TEXT")):
        if name not in cols:
            conn.execute(f"ALTER TABLE violations ADD COLUMN {name} {kind}")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_viol_event ON violations(event_id) WHERE event_id IS NOT NULL")
    # Face ID's alternate appearance (glasses, a cap...), as on an iPhone: a second look of the same account
    face_cols = {r["name"] for r in conn.execute("PRAGMA table_info(face_ids)")}
    for name in ("alt_prints", "alt_created_at"):
        if name not in face_cols:
            conn.execute(f"ALTER TABLE face_ids ADD COLUMN {name} TEXT")
    # one vehicle's pass in front of the camera (the detector's track), to show a vehicle that sped and honked
    conn.execute("CREATE INDEX IF NOT EXISTS idx_viol_vref ON violations(vehicle_ref) WHERE vehicle_ref IS NOT NULL")
    for key, value in DEFAULT_SETTINGS.items():
        conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (key, value))
    conn.execute(
        "INSERT OR IGNORE INTO settings(key, value) VALUES ('api_key', ?)",
        (secrets.token_urlsafe(32),),
    )
    conn.commit()


def init_app(app):
    app.teardown_appcontext(close_db)
    with app.app_context():
        init_db()


def get_setting(key, default=""):
    row = get_db().execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key, value):
    conn = get_db()
    conn.execute(
        "INSERT INTO settings(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )
    conn.commit()


def recompute_plate_offenses(plate):
    """Offense numbers for a plate that is not registered to any driver.

    The vehicle is still traced by its plate: its violations are numbered 1, 2, 3... in time order,
    so a repeat offender is known as one even before the owner registers. When the plate is later
    registered and verified, these violations move to the driver and are numbered there instead.
    """
    conn = get_db()
    if not plate:
        # Plate not read: the vehicle is not identified yet, but the violation is real and has its
        # photo and video, so it counts as an offense of its own until an administrator identifies it.
        # A horn heard with no vehicle in view has no one to count against until an administrator identifies it.
        conn.execute("UPDATE violations SET offense_no = CASE WHEN status = 'dismissed' OR horn_source = 'none' "
                     "THEN NULL ELSE 1 END WHERE plate IS NULL AND user_id IS NULL")
        conn.commit()
        return
    rows = conn.execute(
        "SELECT id, status FROM violations WHERE plate = ? AND user_id IS NULL ORDER BY detected_at, id",
        (plate,),
    ).fetchall()
    n = 0
    for row in rows:
        if row["status"] == "dismissed":
            conn.execute("UPDATE violations SET offense_no = NULL WHERE id = ?", (row["id"],))
        else:
            n += 1
            conn.execute("UPDATE violations SET offense_no = ? WHERE id = ?", (n, row["id"]))
    conn.commit()


def recompute_offenses(user_id):
    """Number a driver's valid violations 1, 2, 3... in time order.

    Dismissed violations do not count toward the offense total.
    """
    if user_id is None:
        return
    conn = get_db()
    rows = conn.execute(
        "SELECT id, status FROM violations WHERE user_id = ? ORDER BY detected_at, id",
        (user_id,),
    ).fetchall()
    n = 0
    for row in rows:
        if row["status"] == "dismissed":
            conn.execute("UPDATE violations SET offense_no = NULL WHERE id = ?", (row["id"],))
        else:
            n += 1
            conn.execute("UPDATE violations SET offense_no = ? WHERE id = ?", (n, row["id"]))
    conn.commit()

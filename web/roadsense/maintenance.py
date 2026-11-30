"""Looking after the records by itself, once a day (from the website's minute loop, sms.start_retry_thread):

- Backup. Every day the database is copied, safely while the website runs (SQLite's own backup), into the website's
  backups folder, and the last 14 copies are kept. With a backup folder set on the Settings page (another drive, a
  USB disk, a shared folder of the school), the copy goes there instead, together with the photos, clips and sounds,
  so one broken disk does not lose the records.
- Keeping evidence no longer than needed (Data Privacy Act). With "keep photos and clips for N days" set, the photo,
  clip and sound of an older record are deleted; the record itself stays (type, time, plate, speed, what was decided).
  A record with an appeal still open, or still waiting for an administrator, keeps its evidence until that is settled.
"""
import glob
import logging
import os
import shutil
import sqlite3
from datetime import datetime, timedelta

from flask import current_app

from . import db, utils

log = logging.getLogger(__name__)
KEEP_COPIES = 14
EVIDENCE_TYPES = (".jpg", ".jpeg", ".png", ".mp4", ".webm", ".wav")


def _now():
    return datetime.strptime(utils.now_str(), utils.FMT)


def _due(key, hours=24):
    last = db.get_setting(key, "")
    try:
        return not last or _now() - datetime.strptime(last, utils.FMT) >= timedelta(hours=hours)
    except ValueError:
        return True


def backup_folder():
    """Where the copies go: the folder set on the Settings page, or the website's own backups folder."""
    chosen = (db.get_setting("backup_dir", "") or "").strip()
    return chosen or os.path.join(current_app.instance_path, "backups"), bool(chosen)


def backup_now():
    """Copy the database (and, to a chosen folder, the evidence). Returns a sentence for the Settings page."""
    folder, chosen = backup_folder()
    stamp = _now().strftime("%Y%m%d-%H%M%S")
    try:
        os.makedirs(folder, exist_ok=True)
        target, n = os.path.join(folder, f"roadsense-{stamp}.db"), 1
        while os.path.exists(target):            # (two in the same second: Back up now twice)
            n += 1
            target = os.path.join(folder, f"roadsense-{stamp}-{n}.db")
        src = sqlite3.connect(current_app.config["DATABASE"])
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)                     # a consistent copy, even while records are coming in
        finally:
            dst.close()
            src.close()
        for old in sorted(glob.glob(os.path.join(folder, "roadsense-*.db")))[:-KEEP_COPIES]:
            os.remove(old)
        files = size = 0
        if chosen:
            files, size = _mirror(current_app.config["EVIDENCE_DIR"], os.path.join(folder, "evidence"))
        text = (f"Last backup {utils.fmt_dt(utils.now_str())}: the database"
                + (f" and {files:,} evidence files ({size / 1e9:.1f} GB)" if chosen else "")
                + f", to {folder}.")
        ok = True
    except Exception as exc:  # noqa: BLE001 - a full or missing disk must not stop the website
        log.exception("Backup failed")
        text = f"The backup on {utils.fmt_dt(utils.now_str())} failed: {exc}"
        ok = False
    db.set_setting("backup_at", utils.now_str())
    db.set_setting("backup_status", text)
    if not ok:
        try:
            from . import push
            push.send("RoadSense backup failed", text[:180], url="/admin/settings", tag="rs-backup")
        except Exception:  # noqa: BLE001
            pass
    return ok, text


def _mirror(src, dst):
    """Make dst hold exactly the evidence files src holds (new ones copied, deleted ones deleted, so a photo removed
    on purpose is not kept in the backup either). Returns (files, bytes)."""
    os.makedirs(dst, exist_ok=True)
    have = set(os.listdir(src)) if os.path.isdir(src) else set()
    files = size = 0
    have = {n for n in have if n.lower().endswith(EVIDENCE_TYPES)}   # (photos, clips and sounds only)
    for name in have:
        a, b = os.path.join(src, name), os.path.join(dst, name)
        if not os.path.isfile(a):
            continue
        st = os.stat(a)
        if not os.path.exists(b) or os.path.getsize(b) != st.st_size:
            shutil.copy2(a, b)
        files += 1
        size += st.st_size
    for name in os.listdir(dst):
        if name not in have:
            try:
                os.remove(os.path.join(dst, name))
            except OSError:
                pass
    return files, size


def keep_days():
    try:
        return max(0, int(float(db.get_setting("evidence_keep_days", "0") or 0)))
    except ValueError:
        return 0


def remove_old_evidence():
    """Delete the photos, clips and sounds of records older than the days set (0 = keep them). Returns how many
    records lost their evidence."""
    days = keep_days()
    if not days:
        return 0
    conn = db.get_db()
    cutoff = (_now() - timedelta(days=days)).strftime(utils.FMT)
    rows = conn.execute(
        "SELECT id, image_path, video_path, audio_path FROM violations v WHERE detected_at < ? "
        "AND (image_path IS NOT NULL OR video_path IS NOT NULL OR audio_path IS NOT NULL) "
        "AND COALESCE(sms_status, '') != 'awaiting_review' AND status != 'under_review' "
        "AND NOT EXISTS (SELECT 1 FROM appeals a WHERE a.violation_id = v.id AND a.status = 'pending')",
        (cutoff,)).fetchall()
    folder = current_app.config["EVIDENCE_DIR"]
    for r in rows:
        for name in (r["image_path"], r["video_path"], r["audio_path"]):
            if name:
                try:
                    os.remove(os.path.join(folder, os.path.basename(name)))
                except OSError:
                    pass
        conn.execute("UPDATE violations SET image_path = NULL, video_path = NULL, audio_path = NULL, "
                     "evidence_removed_at = ? WHERE id = ?", (utils.now_str(), r["id"]))
    if rows:
        conn.commit()
        log.info("Removed the photos and clips of %d records older than %d days", len(rows), days)
    return len(rows)


def daily():
    """Called every minute: does each job when a day has passed since it last ran."""
    if _due("backup_at"):
        backup_now()
    if _due("retention_at"):
        db.set_setting("retention_at", utils.now_str())
        remove_old_evidence()

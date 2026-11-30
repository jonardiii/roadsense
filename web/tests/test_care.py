"""Looking after itself: the daily backup, deleting old photos and clips, telling the administrators when the
detector or camera goes offline, and saying why a test notification did not arrive.
Run from the web folder:  python -m unittest discover -s tests -v"""
import glob
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from roadsense import db, maintenance, notify, push, utils  # noqa: E402

import test_app as base  # noqa: E402


class CareTest(base.AppTest):
    def admin(self):
        a = self.app.test_client()
        self.login(a, "admin@example.com", "adminpass1")
        return a

    def ago(self, **kw):
        return (datetime.strptime(utils.now_str(), utils.FMT) - timedelta(**kw)).strftime(utils.FMT)

    # ---------- backup ----------
    def test_a_backup_copies_the_database_and_the_evidence(self):
        out = tempfile.mkdtemp()
        self.api(self.app.test_client(), type="speeding", speed_kmh="30", plate="ABC1234", image=base.JPEG,
                 detected_at="2026-11-10T09:00:00+08:00")
        with self.app.app_context():
            db.set_setting("backup_dir", out)
            ok, text = maintenance.backup_now()
        self.assertTrue(ok, text)
        copies = glob.glob(os.path.join(out, "roadsense-*.db"))
        self.assertEqual(len(copies), 1)
        n = sqlite3.connect(copies[0]).execute("SELECT COUNT(*) FROM violations").fetchone()[0]
        self.assertEqual(n, 1)
        self.assertEqual(len(os.listdir(os.path.join(out, "evidence"))), 1)          # the photo, not the database
        self.assertIn("1 evidence files", text)

    def test_only_the_last_14_copies_are_kept(self):
        out = tempfile.mkdtemp()
        for i in range(16):
            open(os.path.join(out, f"roadsense-20260101-0000{i:02d}.db"), "w").close()
        with self.app.app_context():
            db.set_setting("backup_dir", out)
            maintenance.backup_now()
        self.assertEqual(len(glob.glob(os.path.join(out, "roadsense-*.db"))), 14)

    def test_once_a_day(self):
        out = tempfile.mkdtemp()
        with self.app.app_context():
            db.set_setting("backup_dir", out)
            maintenance.daily()
            maintenance.daily()
            self.assertEqual(len(glob.glob(os.path.join(out, "roadsense-*.db"))), 1)
            db.set_setting("backup_at", self.ago(hours=25))
            maintenance.daily()
        self.assertEqual(len(glob.glob(os.path.join(out, "roadsense-*.db"))), 2)

    def test_a_failed_backup_says_so(self):
        with self.app.app_context():
            db.set_setting("backup_dir", "/proc/no-such-place/roadsense")
            ok, text = maintenance.backup_now()
            self.assertFalse(ok)
            self.assertIn("failed", db.get_setting("backup_status"))

    def test_settings_keep_the_folder_and_the_days(self):
        a = self.admin()
        with self.app.app_context():
            keep = {k: db.get_setting(k) for k in ("speed_limit", "honk_db", "honk_min_seconds", "sms_mode",
                                                     "email_mode", "public_url", "semaphore_sender", "stream_url")}
        self.post(a, "/admin/settings", dict(keep, backup_dir="E:\\RoadSenseBackup", evidence_keep_days="90"))
        with self.app.app_context():
            self.assertEqual((db.get_setting("backup_dir"), db.get_setting("evidence_keep_days")), ("E:\\RoadSenseBackup", "90"))
        r = self.post(a, "/admin/settings", dict(keep, backup_dir="backups here"), follow_redirects=True)
        self.assertIn("must be a full path", r.get_data(as_text=True))

    # ---------- keeping evidence no longer than needed ----------
    def test_old_photos_go_and_the_record_stays(self):
        api = self.app.test_client()
        old = self.api(api, type="speeding", speed_kmh="30", plate="AAA1111", image=base.JPEG,
                       detected_at="2026-01-05T09:00:00+08:00").get_json()["id"]
        new = self.api(api, type="speeding", speed_kmh="30", plate="BBB2222", image=base.JPEG,
                       detected_at=datetime.now(utils.PH_TZ).strftime("%Y-%m-%dT%H:%M:%S+08:00")).get_json()["id"]
        with self.app.app_context():
            self.assertEqual(maintenance.remove_old_evidence(), 0)          # 0 days: kept
            db.set_setting("evidence_keep_days", "90")
            self.assertEqual(maintenance.remove_old_evidence(), 1)
            rows = {r["id"]: r for r in db.get_db().execute("SELECT * FROM violations")}
        self.assertIsNone(rows[old]["image_path"])
        self.assertIsNotNone(rows[old]["evidence_removed_at"])
        self.assertEqual(rows[old]["plate"], "AAA1111")                     # the record itself stays
        self.assertIsNotNone(rows[new]["image_path"])
        page = self.admin().get(f"/admin/violations/{old}").get_data(as_text=True)
        self.assertIn("The photo and clips were deleted on", page)

    def test_an_open_appeal_keeps_its_evidence(self):
        d = self.app.test_client()
        self.signup(d)
        with self.app.app_context():
            conn = db.get_db()
            conn.execute("UPDATE vehicles SET verified = 1")
            conn.commit()
        vid = self.api(self.app.test_client(), type="speeding", speed_kmh="30", plate="ABC1234", image=base.JPEG,
                       detected_at="2026-01-05T09:00:00+08:00").get_json()["id"]
        with self.app.app_context():
            conn = db.get_db()
            uid = conn.execute("SELECT id FROM users WHERE email = 'juan@example.com'").fetchone()[0]
            conn.execute("INSERT INTO appeals(violation_id, user_id, kind, message, status, created_at) "
                         "VALUES (?, ?, 'apology', 'Sorry', 'pending', ?)", (vid, uid, utils.now_str()))
            conn.commit()
            db.set_setting("evidence_keep_days", "30")
            self.assertEqual(maintenance.remove_old_evidence(), 0)

    # ---------- the detector, camera and microphone ----------
    def beat(self, at, camera="online", mic="online"):
        with self.app.app_context():
            db.set_setting("heartbeat_at", at)
            db.set_setting("heartbeat_camera", camera)
            db.set_setting("heartbeat_mic", mic)

    def test_the_administrators_are_told_when_it_stops_and_when_it_is_back(self):
        told = []
        self.addCleanup(setattr, push, "send", push.send)
        self.addCleanup(setattr, notify, "tell_admins", notify.tell_admins)
        push.send = lambda title, body, **kw: told.append(("push", title)) or 1
        notify.tell_admins = lambda subject, text, sms_too=True: told.append(("text" if sms_too else "email", subject))
        with self.app.app_context():
            self.assertIsNone(notify.device_watch())                      # never connected: nothing to say
            self.beat(utils.now_str())
            self.assertIsNone(notify.device_watch())                      # all well
            self.beat(utils.now_str(), camera="offline")
            self.assertIsNone(notify.device_watch())                      # offline for a moment: wait
            db.set_setting("watch_since", self.ago(minutes=3))
            self.assertEqual(notify.device_watch(), "down")
            self.assertIsNone(notify.device_watch())                      # told once
            self.beat(utils.now_str())
            self.assertEqual(notify.device_watch(), "back")
            self.beat(self.ago(minutes=5))                                 # the detector stopped
            notify.device_watch()
            db.set_setting("watch_since", self.ago(minutes=3))
            self.assertEqual(notify.device_watch(), "down")
        self.assertEqual(told[:2], [("push", "RoadSense needs attention"), ("text", "RoadSense needs attention")])
        self.assertIn(("email", "RoadSense is back online"), told)
        self.assertNotIn(("text", "RoadSense is back online"), told)       # no text to say it is fine

    def test_it_can_be_turned_off(self):
        with self.app.app_context():
            db.set_setting("device_alerts", "0")
            self.beat(self.ago(minutes=10))
            db.set_setting("watch_since", self.ago(minutes=30))
            self.assertIsNone(notify.device_watch())

    # ---------- why a test notification did not arrive ----------
    def test_the_test_says_what_went_wrong(self):
        import json
        import pywebpush

        class Resp:
            status_code = 403
            text = "the VAPID credentials do not match"
        self.addCleanup(setattr, pywebpush, "webpush", pywebpush.webpush)

        def refuse(*a, **k):
            raise pywebpush.WebPushException("refused", response=Resp())
        pywebpush.webpush = refuse
        a = self.admin()
        sub = {"endpoint": "https://fcm.googleapis.com/fcm/send/x", "keys": {"p256dh": "k", "auth": "a"}}
        self.post(a, "/admin/push/subscribe", {"subscription": json.dumps(sub)})
        r = self.post(a, "/admin/push/test").get_json()
        self.assertFalse(r["ok"])
        self.assertIn("did not accept this website's signing key", r["error"])
        self.assertIn("HTTP 403", r["error"])
        self.post(a, "/admin/push/unsubscribe", {"endpoint": sub["endpoint"]})
        self.assertIn("not turned on in any browser", self.post(a, "/admin/push/test").get_json()["error"])


if __name__ == "__main__":
    unittest.main()

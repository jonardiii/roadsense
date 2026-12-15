"""Violation alerts by email, sent together with the text message.
Run from the web folder:  python -m unittest discover -s tests -v"""
import os
import smtplib
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from roadsense import db, mailer, utils  # noqa: E402

import test_app as base  # noqa: E402

JPEG = base.JPEG


class FakeSMTP:
    """Stands in for Gmail. outcome: ok, offline, busy (a 4xx answer) or refused (a bad address)."""
    outcome = "ok"
    sent = []
    calls = 0

    def __init__(self, host, port, timeout=15, **kw):
        FakeSMTP.calls += 1
        if FakeSMTP.outcome == "offline":
            raise OSError("no internet")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self, context=None):
        pass

    def login(self, user, password):
        pass

    def send_message(self, msg):
        if FakeSMTP.outcome == "busy":
            raise smtplib.SMTPDataError(451, b"try later")
        if FakeSMTP.outcome == "refused":
            raise smtplib.SMTPRecipientsRefused({msg["To"]: (550, b"no such user")})
        FakeSMTP.sent.append(msg)


class EmailAlertTest(base.AppTest):
    def setUp(self):
        super().setUp()
        self.real_smtp = mailer.smtplib.SMTP
        mailer.smtplib.SMTP = FakeSMTP
        FakeSMTP.outcome, FakeSMTP.sent, FakeSMTP.calls = "ok", [], 0
        self.addCleanup(setattr, mailer.smtplib, "SMTP", self.real_smtp)

    # ---- helpers ----
    def driver(self, email_live=True, gmail=True, phone="09171234567"):
        """A verified car ABC1234 whose owner has a phone and an email; both alerts in live mode."""
        with self.app.app_context():
            conn = db.get_db()
            cur = conn.execute("INSERT INTO users(full_name,email,phone,password_hash,role,created_at) "
                               "VALUES ('Dana Cruz','dana@example.com',?,'x','user',?)", (phone, utils.now_str()))
            conn.execute("INSERT INTO vehicles(user_id,plate,vehicle_type,verified,created_at) "
                         "VALUES (?, 'ABC1234', 'car', 1, ?)", (cur.lastrowid, utils.now_str()))
            conn.commit()
            self.uid = cur.lastrowid
            if email_live:
                db.set_setting("email_mode", "live")
            if gmail:
                db.set_setting("smtp_user", "roadsense.buksu@gmail.com")
                db.set_setting("smtp_password", "abcdabcdabcdabcd")

    def email_state(self):
        with self.app.app_context():
            conn = db.get_db()
            rows = conn.execute("SELECT * FROM email_log ORDER BY id").fetchall()
            vstat = conn.execute("SELECT email_status FROM violations ORDER BY id DESC").fetchone()[0]
            return rows, vstat

    def speeding(self, when="2026-11-05T10:00:00+08:00"):
        return self.api(self.app.test_client(), type="speeding", speed_kmh="22.4", plate="ABC1234", image=JPEG,
                        detected_at=when)

    def admin(self):
        a = self.app.test_client()
        self.login(a, "admin@example.com", "adminpass1")
        return a

    # ---- tests ----
    def test_a_violation_is_texted_and_emailed_together(self):
        self.driver()
        body = self.speeding().get_json()
        self.assertEqual(body["sms"], "logged")               # SMS is still in its own test mode
        self.assertEqual(body["email"], "sent")
        rows, vstat = self.email_state()
        self.assertEqual(vstat, "sent")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["address"], "dana@example.com")
        msg = FakeSMTP.sent[0]
        self.assertEqual(msg["To"], "dana@example.com")
        self.assertIn("Speeding violation, ABC 1234", msg["Subject"])
        self.assertIn("offense #1", msg["Subject"])
        text = msg.get_content()
        self.assertIn("Hello Dana Cruz", text)
        self.assertIn(body["record_id"], text)
        self.assertIn("22.4 km/h (limit 10 km/h)", text)
        self.assertIn("Send an appeal or apology.", text)
        with self.app.app_context():
            self.assertEqual(db.get_db().execute("SELECT COUNT(*) FROM sms_log").fetchone()[0], 1)

    def test_test_mode_logs_the_email_and_sends_nothing(self):
        self.driver(email_live=False)                          # the default mode is Test
        self.assertEqual(self.speeding().get_json()["email"], "logged")
        rows, vstat = self.email_state()
        self.assertEqual((rows[0]["status"], vstat), ("logged", "logged"))
        self.assertEqual(FakeSMTP.calls, 0)

    def test_off_sends_no_email(self):
        self.driver(email_live=False)
        with self.app.app_context():
            db.set_setting("email_mode", "off")
        self.assertEqual(self.speeding().get_json()["email"], "skipped")
        self.assertEqual(FakeSMTP.calls, 0)

    def test_live_without_gmail_says_so(self):
        self.driver(gmail=False)
        self.assertEqual(self.speeding().get_json()["email"], "failed")
        rows, _ = self.email_state()
        self.assertIn("Gmail is not set up", rows[0]["detail"])

    def test_the_link_goes_to_the_record_when_an_address_is_set(self):
        self.driver()
        with self.app.app_context():
            db.set_setting("public_url", "http://192.168.1.5:5000")
        vid = self.speeding().get_json()["id"]
        self.assertIn(f"http://192.168.1.5:5000/me/violations/{vid}", FakeSMTP.sent[0].get_content())

    def test_no_link_without_an_address(self):
        self.driver()
        self.speeding()
        text = FakeSMTP.sent[0].get_content()
        self.assertNotIn("http", text)
        self.assertIn("Sign in to RoadSense", text)

    def test_queued_when_offline_and_sent_when_back(self):
        self.driver()
        FakeSMTP.outcome = "offline"
        self.assertEqual(self.speeding().get_json()["email"], "queued")
        with self.app.app_context():
            self.assertEqual(mailer.retry_pending(), 0)
        rows, vstat = self.email_state()
        self.assertEqual((rows[0]["status"], rows[0]["attempts"], vstat), ("queued", 2, "queued"))
        FakeSMTP.outcome = "ok"
        with self.app.app_context():
            self.assertEqual(mailer.retry_pending(), 1)
        rows, vstat = self.email_state()
        self.assertEqual((rows[0]["status"], rows[0]["attempts"], vstat), ("sent", 3, "sent"))
        self.assertEqual(len(FakeSMTP.sent), 1)

    def test_a_busy_gmail_is_retried_a_refused_address_is_not(self):
        self.driver()
        FakeSMTP.outcome = "busy"
        self.assertEqual(self.speeding().get_json()["email"], "queued")
        FakeSMTP.outcome = "refused"
        self.assertEqual(self.speeding("2026-11-05T11:00:00+08:00").get_json()["email"], "failed")
        FakeSMTP.calls = 0
        with self.app.app_context():
            mailer.retry_pending()                             # only the queued one is tried
        self.assertEqual(FakeSMTP.calls, 1)

    def test_a_horn_is_emailed_only_after_the_review(self):
        self.driver()
        r = self.api(self.app.test_client(), type="honking", db_level="92", plate="ABC1234", image=JPEG,
                     detected_at="2026-11-05T10:00:00+08:00").get_json()
        self.assertEqual((r["sms"], r["email"]), ("awaiting_review", "awaiting_review"))
        self.assertEqual(FakeSMTP.calls, 0)
        admin = self.admin()
        page = admin.get(f"/admin/violations/{r['id']}").data
        self.assertIn(b"Needs Review", page)
        self.assertIn(b"Confirm Horn and Notify Driver", page)
        self.post(admin, f"/admin/violations/{r['id']}/confirm-horn")
        self.assertEqual(len(FakeSMTP.sent), 1)
        self.assertIn("Horn violation", FakeSMTP.sent[0]["Subject"])
        self.assertIn("92.0 dB", FakeSMTP.sent[0].get_content())
        self.assertEqual(self.email_state()[1], "sent")

    def test_dismissing_cancels_a_waiting_email(self):
        self.driver()
        FakeSMTP.outcome = "offline"
        vid = self.speeding().get_json()["id"]
        admin = self.admin()
        self.post(admin, f"/admin/violations/{vid}/decision", {"decision": "dismissed"})
        rows, vstat = self.email_state()
        self.assertEqual((rows[0]["status"], vstat), ("cancelled", "cancelled"))
        FakeSMTP.outcome, FakeSMTP.calls = "ok", 0
        with self.app.app_context():
            mailer.retry_pending()
        self.assertEqual(FakeSMTP.calls, 0)

    def test_a_plate_entered_by_hand_texts_and_emails_the_owner(self):
        self.driver()
        r = self.api(self.app.test_client(), type="speeding", speed_kmh="20", image=JPEG,
                     detected_at="2026-11-05T10:00:00+08:00").get_json()       # plate not read
        self.assertEqual(FakeSMTP.calls, 0)
        self.post(self.admin(), f"/admin/violations/{r['id']}/set-plate", {"plate": "ABC 1234"})
        self.assertEqual(len(FakeSMTP.sent), 1)
        with self.app.app_context():
            row = db.get_db().execute("SELECT sms_status, email_status FROM violations WHERE id=?", (r["id"],)).fetchone()
        self.assertEqual((row["sms_status"], row["email_status"]), ("logged", "sent"))

    def test_resend_now_from_the_violation_page(self):
        self.driver()
        FakeSMTP.outcome = "offline"
        vid = self.speeding().get_json()["id"]
        admin = self.admin()
        page = admin.get(f"/admin/violations/{vid}").data
        self.assertIn(b"<h2>Emails</h2>", page)
        self.assertIn(b"Resend Email", page)
        FakeSMTP.outcome = "ok"
        self.post(admin, f"/admin/violations/{vid}/resend-email")
        self.assertEqual(self.email_state()[1], "sent")
        self.assertNotIn(b"Resend Email", admin.get(f"/admin/violations/{vid}").data)

    def test_deleting_the_driver_keeps_no_address(self):
        self.driver()
        FakeSMTP.outcome = "offline"
        self.speeding()
        admin = self.admin()
        self.post(admin, f"/admin/users/{self.uid}/delete", {"confirm": "DELETE"})
        rows, _ = self.email_state()
        self.assertEqual((rows[0]["address"], rows[0]["status"]), ("(deleted driver)", "cancelled"))

    def test_settings_save_the_email_mode_and_address(self):
        admin = self.admin()
        form = {"speed_limit": "10", "honk_db": "85", "honk_min_seconds": "1", "sms_mode": "log",
                "email_mode": "live", "public_url": "http://192.168.1.5:5000/"}
        self.post(admin, "/admin/settings", form)
        with self.app.app_context():
            self.assertEqual(db.get_setting("email_mode"), "live")
            self.assertEqual(db.get_setting("public_url"), "http://192.168.1.5:5000")
        self.post(admin, "/admin/settings", dict(form, public_url="192.168.1.5"))
        with self.app.app_context():
            self.assertEqual(db.get_setting("public_url"), "http://192.168.1.5:5000")   # refused, unchanged
        page = admin.get("/admin/settings").data
        self.assertIn(b"Email Alerts", page)
        self.assertIn(b"Live (Gmail)", page)

    def test_an_older_database_gets_the_email_column(self):
        import sqlite3
        path = self.app.config["DATABASE"]
        with self.app.app_context():
            db.get_db().close()
        conn = sqlite3.connect(path)
        conn.execute("DROP TABLE email_log")
        conn.execute("ALTER TABLE violations DROP COLUMN email_status")
        conn.commit()
        conn.close()
        with self.app.app_context():
            db.init_db()
            cols = {r["name"] for r in db.get_db().execute("PRAGMA table_info(violations)")}
            self.assertIn("email_status", cols)
            db.get_db().execute("SELECT COUNT(*) FROM email_log").fetchone()

    # ---- the driver's side ----
    def driver_client(self):
        with self.app.app_context():
            from werkzeug.security import generate_password_hash
            db.get_db().execute("UPDATE users SET password_hash=? WHERE id=?", (generate_password_hash("driverpass1"), self.uid))
            db.get_db().commit()
        d = self.app.test_client()
        self.login(d, "dana@example.com", "driverpass1")
        return d

    def test_the_driver_sees_whether_the_alerts_were_sent(self):
        self.driver()
        with self.app.app_context():
            db.set_setting("sms_mode", "off")
        FakeSMTP.outcome = "offline"
        vid = self.speeding().get_json()["id"]
        page = self.driver_client().get(f"/me/violations/{vid}").get_data(as_text=True)
        self.assertIn("Pending", page)                                  # the email waits for the network
        self.assertIn("Sends when the network is back.", page)
        FakeSMTP.outcome = "ok"
        with self.app.app_context():
            mailer.retry_pending()
        page = self.driver_client().get(f"/me/violations/{vid}").get_data(as_text=True)
        self.assertIn("to dana@example.com", page)
        self.assertIn("Not Sent", page)                                 # SMS is off

    def test_the_driver_filters_like_the_office(self):
        self.driver()
        self.speeding("2026-11-03T10:00:00+08:00")
        self.speeding("2026-11-05T10:00:00+08:00")
        self.api(self.app.test_client(), type="honking", db_level="92", plate="ABC1234", image=JPEG,
                 detected_at="2026-11-05T11:00:00+08:00")
        d = self.driver_client()
        def count(q):
            return d.get("/me/violations?" + q).get_data(as_text=True).count('class="rec"')
        self.assertEqual(count(""), 3)
        self.assertEqual(count("type=honking"), 1)
        self.assertEqual(count("date_from=2026-11-04"), 2)
        self.assertEqual(count("date_from=2026-11-06&date_to=2026-11-04"), 2)    # From after To still works
        self.assertEqual(count("q=XYZ"), 0)
        page = d.get("/me/violations?type=speeding").get_data(as_text=True)
        for name in ('name="q"', 'name="type"', 'name="status"', 'name="date_from"', 'name="date_to"'):
            self.assertIn(name, page)
        self.assertIn('<span class="chip">2 records</span>', page)          # the count, in a glass pill


# the tests of the base class run in test_app.py; here only the email ones
for name in [n for n in dir(base.AppTest) if n.startswith("test_")]:
    if getattr(EmailAlertTest, name) is getattr(base.AppTest, name):
        setattr(EmailAlertTest, name, None)

if __name__ == "__main__":
    unittest.main()

"""The dashboard's panels: what needs attention, the busiest hours, speed this week, repeat offenders, alerts sent
today and the detector. Run from the web folder:  python -m unittest discover -s tests -v"""
import os
import re
import sys
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from roadsense import db, utils  # noqa: E402

import test_app as base  # noqa: E402


class DashboardTest(base.AppTest):
    def admin(self):
        a = self.app.test_client()
        self.login(a, "admin@example.com", "adminpass1")
        return a

    def text(self, client):
        """The dashboard as it reads: words only, single spaces."""
        html = client.get("/admin/").get_data(as_text=True)
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"<script.*?</script>", "", html, flags=re.S)))

    def at(self, hours_ago, hour=None):
        t = datetime.now(utils.PH_TZ) - timedelta(hours=hours_ago)
        if hour is not None:
            t = t.replace(hour=hour, minute=10)
        return t.strftime("%Y-%m-%dT%H:%M:%S+08:00")

    def test_an_empty_system(self):
        page = self.text(self.admin())
        for text in ("Needs your attention", "All caught up.", "Busiest hours", "No violations yet.", "Speed this week",
                     "No speeding in the last 7 days.", "Honking this week", "No honking in the last 7 days.", "Repeat offenders this week", "Alerts sent today",
                     "No texts or emails to drivers yet today.", "Detector", "Never"):
            self.assertIn(text, page)

    def test_the_panels_fill_in(self):
        a = self.admin()
        api = self.app.test_client()
        # the same unregistered plate three times this week (a few hours apart), at 7 in the morning
        for n in range(3):
            self.api(api, type="speeding", speed_kmh=str(20 + n * 5), plate="ZZZ1234", image=base.JPEG,
                     detected_at=self.at(24 * n + 1, hour=7))
        # a plate that was not read
        self.api(api, type="speeding", speed_kmh="15", image=base.JPEG, detected_at=self.at(2))
        page, words = a.get("/admin/").get_data(as_text=True), self.text(a)
        self.assertIn("1 vehicle not identified", words)
        self.assertIn("#unidentified", page)
        self.assertIn("from 7 AM to 8 AM (3)", words)
        self.assertIn("4 speeding violations in the last 7 days.", words)
        self.assertIn("30.0 km/h", words)                                   # the fastest
        self.assertIn("ZZZ 1234", words)
        self.assertRegex(page, r'class="num rep-n">3<')                     # ZZZ1234 three times this week
        self.assertIn("3 speeding", words)
        self.assertIn('id="unidentified"', a.get("/admin/repeat").get_data(as_text=True))

    def test_honking_this_week(self):
        a = self.admin()
        api = self.app.test_client()
        self.api(api, type="honking", db_level="90", plate="AAA1111", image=base.JPEG, detected_at=self.at(2))
        self.api(api, type="honking", db_level="96", plate="BBB2222", image=base.JPEG, detected_at=self.at(30))
        self.api(api, type="honking", db_level="99", plate="CCC3333", image=base.JPEG, detected_at=self.at(24 * 9))  # too old
        words = self.text(a)
        self.assertIn("2 honking violations in the last 7 days.", words)
        self.assertIn("Average loudness 93 dB", words)
        self.assertIn("Loudest BBB 2222 96 dB", words)
        self.assertIn("Over the horn level, on average +8 dB", words)          # the level set is 85 dB

    def test_waiting_appeals_and_plates_name_the_next_one(self):
        a = self.admin()
        d = self.app.test_client()
        self.signup(d)                                     # Juan Dela Cruz registers ABC 1234: waiting for verification
        words = self.text(a)
        self.assertIn("1 plate to verify", words)
        self.assertIn("Next: ABC 1234, Juan Dela Cruz", words)
        with self.app.app_context():
            conn = db.get_db()
            conn.execute("UPDATE vehicles SET verified = 1")
            conn.commit()
        vid = self.api(self.app.test_client(), type="speeding", speed_kmh="25", plate="ABC1234", image=base.JPEG,
                       detected_at=self.at(1)).get_json()["id"]
        with self.app.app_context():
            conn = db.get_db()
            uid = conn.execute("SELECT id FROM users WHERE email = 'juan@example.com'").fetchone()[0]
            conn.execute("INSERT INTO appeals(violation_id, user_id, kind, message, status, created_at) "
                         "VALUES (?, ?, 'apology', 'Sorry', 'pending', ?)", (vid, uid, utils.now_str()))
            conn.commit()
            rec = conn.execute("SELECT record_id FROM violations WHERE id = ?", (vid,)).fetchone()[0]
        page, words = a.get("/admin/").get_data(as_text=True), self.text(a)
        self.assertIn("1 appeal waiting", words)
        self.assertIn(f"Next: Juan Dela Cruz, {rec}", words)
        self.assertIn(f'href="/admin/violations/{vid}"', page)
        self.assertRegex(words, r"Text messages \d+ sent")

    def test_a_driver_cannot_see_it(self):
        d = self.app.test_client()
        self.signup(d)
        self.assertEqual(d.get("/admin/").status_code, 403)


if __name__ == "__main__":
    unittest.main()

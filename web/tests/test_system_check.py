"""Fixes from the full system check (28 Nov 2026).
Run from the web folder:  python -m unittest discover -s tests -v"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from roadsense import db, utils  # noqa: E402

import test_app as base  # noqa: E402

JPEG = base.JPEG


class SystemCheckTest(base.AppTest):
    def count(self):
        with self.app.app_context():
            return db.get_db().execute("SELECT COUNT(*) FROM violations").fetchone()[0]

    def admin(self):
        a = self.app.test_client()
        self.login(a, "admin@example.com", "adminpass1")
        return a

    def test_two_unread_vehicles_a_second_apart_are_two_records(self):
        c = self.app.test_client()
        self.api(c, type="speeding", speed_kmh="18", event_id="aa" * 16, detected_at="2026-11-28T08:00:00+08:00")
        self.api(c, type="speeding", speed_kmh="21", event_id="bb" * 16, detected_at="2026-11-28T08:00:01+08:00")
        self.assertEqual(self.count(), 2)

    def test_the_same_record_sent_again_is_kept_once(self):
        c = self.app.test_client()
        first = self.api(c, type="speeding", speed_kmh="18", event_id="cc" * 16, image=JPEG,
                         detected_at="2026-11-28T08:00:00+08:00").get_json()
        again = self.api(c, type="speeding", speed_kmh="18", event_id="cc" * 16, image=JPEG,
                         detected_at="2026-11-28T08:00:00+08:00").get_json()
        self.assertTrue(again["duplicate"])
        self.assertEqual(again["id"], first["id"])
        self.assertEqual(self.count(), 1)
        # the copy's photo was not kept
        photos = [f for f in os.listdir(self.tmp.name) if f.endswith(".jpg")]
        self.assertEqual(len(photos), 1)

    def test_an_older_detector_without_ids_still_has_the_time_rule(self):
        c = self.app.test_client()
        self.api(c, type="speeding", speed_kmh="18", detected_at="2026-11-28T08:00:00+08:00")
        self.assertTrue(self.api(c, type="speeding", speed_kmh="18",
                                 detected_at="2026-11-28T08:00:02+08:00").get_json()["duplicate"])

    def test_a_bad_record_id_is_ignored_not_trusted(self):
        c = self.app.test_client()
        r = self.api(c, type="speeding", speed_kmh="18", event_id="'; DROP TABLE violations; --",
                     detected_at="2026-11-28T08:00:00+08:00")
        self.assertEqual(r.status_code, 201)
        with self.app.app_context():
            self.assertIsNone(db.get_db().execute("SELECT event_id FROM violations").fetchone()[0])

    def test_signed_in_pages_are_not_kept_by_the_browser(self):
        a = self.admin()
        self.assertEqual(a.get("/admin/").headers.get("Cache-Control"), "no-store")
        self.assertNotEqual(self.app.test_client().get("/login").headers.get("Cache-Control"), "no-store")

    def test_confirming_a_horn_says_what_really_went_out(self):
        with self.app.app_context():
            conn = db.get_db()
            cur = conn.execute("INSERT INTO users(full_name,email,phone,password_hash,role,created_at) "
                               "VALUES ('Dana','d@example.com','09171234567','x','user',?)", (utils.now_str(),))
            conn.execute("INSERT INTO vehicles(user_id,plate,vehicle_type,verified,created_at) "
                         "VALUES (?, 'ABC1234', 'car', 1, ?)", (cur.lastrowid, utils.now_str()))
            conn.commit()
        vid = self.api(self.app.test_client(), type="honking", db_level="92", plate="ABC1234",
                       detected_at="2026-11-28T08:00:00+08:00").get_json()["id"]
        a = self.admin()
        page = self.post(a, f"/admin/violations/{vid}/confirm-horn", follow_redirects=True).get_data(as_text=True)
        self.assertIn("Text in test mode (logged, not sent); email in test mode (logged, not sent).", page)
        self.assertNotIn("was texted and emailed", page)

    def test_the_microphone_turned_off_is_not_called_offline(self):
        self.app.test_client().post("/api/v1/heartbeat", json={"info": "12 fps", "camera": "online", "mic": "off"},
                                    headers={"X-API-Key": self.key})
        page = self.admin().get("/admin/").get_data(as_text=True)
        self.assertIn("Microphone off (horn detection is turned off)", page)

    def test_every_page_chooses_light_or_dark_before_drawing(self):
        for url in ("/", "/login", "/signup"):
            page = self.app.test_client().get(url).get_data(as_text=True)
            head = page.split("</head>")[0]
            self.assertIn('data-theme', head)
            self.assertLess(head.index("rsTheme"), head.index("style.css"))      # decided before the styles load

    def test_the_appearance_control_and_the_main_button(self):
        a = self.admin()
        page = a.get("/admin/settings").get_data(as_text=True)
        self.assertIn('class="appearance"', page)                                # in the sidebar
        self.assertIn('class="btn btn-primary" type="submit">Save Settings', page)
        self.assertIn('class="appearance"', a.get("/admin/account").get_data(as_text=True))
        self.assertIn('btn btn-primary" type="submit">Sign In', self.app.test_client().get("/login").get_data(as_text=True))


for name in [n for n in dir(base.AppTest) if n.startswith("test_")]:
    if getattr(SystemCheckTest, name) is getattr(base.AppTest, name):
        setattr(SystemCheckTest, name, None)

if __name__ == "__main__":
    unittest.main()

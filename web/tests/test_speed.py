"""Speed work: long lists come in pages with a search, date ranges use the index and give the same rows,
files are kept by the browser and sent compressed.
Run from the web folder:  python -m unittest discover -s tests -v"""
import gzip
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from werkzeug.security import generate_password_hash  # noqa: E402

from roadsense import db, utils  # noqa: E402

import test_app as base  # noqa: E402


class SpeedTest(base.AppTest):
    def admin(self):
        a = self.app.test_client()
        self.login(a, "admin@example.com", "adminpass1")
        return a

    def add_drivers(self, n):
        with self.app.app_context():
            conn = db.get_db()
            pw = generate_password_hash("password1")
            for i in range(n):
                cur = conn.execute("INSERT INTO users(full_name,email,phone,password_hash,role,created_at) VALUES (?,?,?,?, 'user', ?)",
                                   (f"Driver {i:03d}", f"d{i}@example.com", "0917%07d" % i, pw, utils.now_str()))
                conn.execute("INSERT INTO vehicles(user_id,plate,vehicle_type,verified,created_at) VALUES (?,?, 'car', 1, ?)",
                             (cur.lastrowid, f"ABC{1000 + i}", utils.now_str()))
            conn.commit()

    def test_a_short_list_looks_as_before(self):
        a = self.admin()
        self.add_drivers(3)
        for url in ("/admin/users", "/admin/vehicles"):
            page = a.get(url).get_data(as_text=True)
            self.assertNotIn('class="pager"', page)
            self.assertNotIn('role="search"', page)

    def test_drivers_and_vehicles_come_in_pages_with_a_search(self):
        a = self.admin()
        self.add_drivers(120)
        page = a.get("/admin/users").get_data(as_text=True)
        self.assertEqual(page.count('data-row="user-'), 50)
        self.assertIn("Page 1 of 3", page)
        self.assertIn('role="search"', page)
        last = a.get("/admin/users?page=3").get_data(as_text=True)
        self.assertEqual(last.count('data-row="user-'), 20)
        self.assertIn("Driver 119", last)
        self.assertIn("Page 3 of 3", a.get("/admin/users?page=99").get_data(as_text=True))   # past the end: the last page
        found = a.get("/admin/users?q=Driver 07").get_data(as_text=True)
        self.assertEqual(found.count('data-row="user-'), 10)
        self.assertEqual(sorted(set(re.findall(r"Driver 07\d", found))), [f"Driver 07{i}" for i in range(10)])
        self.assertIn("Driver 042", a.get("/admin/users?q=abc 1042").get_data(as_text=True))   # by plate, as written
        self.assertIn('No Results for', a.get("/admin/users?q=nobody-like-this").get_data(as_text=True))
        veh = a.get("/admin/vehicles").get_data(as_text=True)
        self.assertEqual(veh.count('data-row="vehicle-'), 50)
        self.assertIn("Page 1 of 3", veh)
        self.assertEqual(a.get("/admin/vehicles?q=ABC1101").get_data(as_text=True).count('data-row="vehicle-'), 1)

    def test_an_action_on_page_2_comes_back_to_page_2(self):
        a = self.admin()
        self.add_drivers(70)
        with self.app.app_context():
            uid = db.get_db().execute("SELECT id FROM users WHERE full_name = 'Driver 060'").fetchone()[0]
            vid = db.get_db().execute("SELECT id FROM vehicles WHERE plate = 'ABC1060'").fetchone()[0]
        r = self.post(a, f"/admin/users/{uid}/toggle", headers={"Referer": "http://localhost/admin/users?page=2"})
        self.assertTrue(r.headers["Location"].endswith("/admin/users?page=2"))
        r = self.post(a, f"/admin/vehicles/{vid}/verify", headers={"Referer": "http://localhost/admin/vehicles?q=ABC10&page=2"})
        self.assertTrue(r.headers["Location"].endswith("/admin/vehicles?q=ABC10&page=2"))
        # never somewhere else
        r = self.post(a, f"/admin/users/{uid}/toggle", headers={"Referer": "http://evil.example/admin/users?page=2"})
        self.assertTrue(r.headers["Location"].endswith("/admin/users"))
        r = self.post(a, f"/admin/users/{uid}/toggle", headers={"Referer": "http://localhost/admin/settings"})
        self.assertTrue(r.headers["Location"].endswith("/admin/users"))

    def test_date_filters_keep_the_same_rows(self):
        a = self.admin()
        api = self.app.test_client()
        for n, at in enumerate(("2026-06-01T00:00:00+08:00", "2026-06-15T12:00:00+08:00", "2026-06-30T23:59:59+08:00",
                                "2026-07-01T00:00:00+08:00", "2026-05-31T23:59:59+08:00")):
            # a different vehicle each time (the same plate close together counts once)
            self.api(api, type="speeding", speed_kmh="18", plate=f"ABC{1230 + n}", image=base.JPEG, detected_at=at)
        page = a.get("/admin/violations?date_from=2026-06-01&date_to=2026-06-30").get_data(as_text=True)
        self.assertIn('<span class="chip">3 records</span>', page)
        self.assertIn('<span class="chip">1 record</span>', a.get("/admin/violations?date_from=2026-07-01").get_data(as_text=True))
        self.assertIn('<span class="chip">1 record</span>', a.get("/admin/violations?date_to=2026-05-31").get_data(as_text=True))
        self.assertIn('<span class="chip">3 records</span>', a.get("/admin/violations?date_from=2026-06-30&date_to=2026-06-01").get_data(as_text=True))
        self.assertEqual(utils.day_span("2026-06-01", "2026-06-30"), ("2026-06-01", "2026-06-30~"))

    def test_files_are_kept_by_the_browser_and_sent_compressed(self):
        a = self.admin()
        page = a.get("/admin/").get_data(as_text=True)
        css = re.search(r'href="(/static/style\.css\?v=\d+)"', page).group(1)
        r = a.get(css, headers={"Accept-Encoding": "gzip, deflate"})
        self.assertEqual(r.headers["Cache-Control"], "public, max-age=31536000, immutable")
        self.assertEqual(r.headers["Content-Encoding"], "gzip")
        with open(os.path.join(self.app.static_folder, "style.css"), "rb") as fh:
            self.assertEqual(gzip.decompress(r.data), fh.read())
        self.assertNotIn("Content-Encoding", a.get(css).headers)                  # only to browsers that ask
        r = a.get("/admin/", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(r.headers["Content-Encoding"], "gzip")
        self.assertEqual(r.headers["Cache-Control"], "no-store")                  # a signed-in page is never kept
        self.assertIn(b"Dashboard", gzip.decompress(r.data))
        self.assertNotIn("immutable", a.get("/static/style.css").headers.get("Cache-Control", ""))   # no version: not kept
        part = a.get(css, headers={"Accept-Encoding": "gzip", "Range": "bytes=0-99"})
        self.assertEqual(part.status_code, 206)
        self.assertNotIn("Content-Encoding", part.headers)

    def test_new_indexes_exist(self):
        with self.app.app_context():
            names = {r[0] for r in db.get_db().execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
        for n in ("idx_vehicles_user", "idx_appeals_viol", "idx_sms_viol", "idx_email_viol", "idx_viol_unregistered"):
            self.assertIn(n, names)


if __name__ == "__main__":
    unittest.main()

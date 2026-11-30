"""Undo after a delete, and the questions asked before one.
Run from the web folder:  python -m unittest discover -s tests -v"""
import os
import re
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from roadsense import db, undo  # noqa: E402

import test_app as base  # noqa: E402

JPEG = base.JPEG


class UndoTest(base.AppTest):
    def admin(self):
        a = self.app.test_client()
        self.login(a, "admin@example.com", "adminpass1")
        return a

    def driver(self):
        d = self.app.test_client()
        self.signup(d)
        with self.app.app_context():
            uid = db.get_db().execute("SELECT id FROM users WHERE email = 'juan@example.com'").fetchone()[0]
        return d, uid

    def q(self, sql, *args):
        with self.app.app_context():
            return db.get_db().execute(sql, args).fetchall()

    def token_on(self, page):
        m = re.search(r'name="token" value="([^"]+)"', page)
        self.assertIsNotNone(m, "no undo toast on the page")
        return m.group(1)

    def undo(self, client, token, back="/admin/violations"):
        return self.post(client, "/undo", {"token": token, "back": back}, follow_redirects=True)

    def test_a_deleted_violation_comes_back_with_its_photo_and_logs(self):
        a = self.admin()
        vid = self.api(self.app.test_client(), type="speeding", speed_kmh="18", plate="ABC1234", image=JPEG,
                       detected_at="2026-11-28T08:00:00+08:00").get_json()["id"]
        photo = self.q("SELECT image_path, record_id FROM violations WHERE id = ?", vid)[0]
        before = [dict(r) for r in self.q("SELECT * FROM violations")]
        page = self.post(a, f"/admin/violations/{vid}/delete", follow_redirects=True).get_data(as_text=True)
        self.assertIn(f"Violation {photo['record_id']} deleted.", page)
        self.assertIn('class="undo-toast"', page)
        self.assertEqual(self.q("SELECT COUNT(*) FROM violations")[0][0], 0)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, os.path.basename(photo["image_path"]))))
        self.assertEqual(a.get(f"/admin/evidence/{vid}").status_code, 404)        # gone while it is deleted
        page = self.undo(a, self.token_on(page)).get_data(as_text=True)
        self.assertIn(f"Violation {photo['record_id']} is back.", page)
        self.assertNotIn('class="undo-toast"', page)                               # nothing left to undo
        self.assertEqual([dict(r) for r in self.q("SELECT * FROM violations")], before)
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, os.path.basename(photo["image_path"]))))
        self.assertEqual(a.get(f"/admin/evidence/{vid}").status_code, 200)
        self.assertIn(f'data-restored="violation-{vid}"', page)                  # the row slides back in
        self.assertIn(f'<tr data-row="violation-{vid}">', page)
        self.assertNotIn("data-restored", a.get("/admin/violations").get_data(as_text=True))   # only once

    def test_undo_only_once_and_only_by_the_one_who_did_it(self):
        a, other = self.admin(), self.admin()
        vid = self.api(self.app.test_client(), type="speeding", speed_kmh="18",
                       detected_at="2026-11-28T08:00:00+08:00").get_json()["id"]
        token = self.token_on(self.post(a, f"/admin/violations/{vid}/delete", follow_redirects=True).get_data(as_text=True))
        d, _ = self.driver()
        self.assertIn("too late", self.undo(d, token, "/me/").get_data(as_text=True))     # a driver: not theirs
        self.assertEqual(self.q("SELECT COUNT(*) FROM violations")[0][0], 0)
        self.undo(a, token)
        self.assertEqual(self.q("SELECT COUNT(*) FROM violations")[0][0], 1)
        self.assertIn("too late", self.undo(a, token).get_data(as_text=True))           # a second time: nothing
        self.assertEqual(self.q("SELECT COUNT(*) FROM violations")[0][0], 1)
        self.assertEqual(self.post(self.app.test_client(), "/undo", {"token": token}).status_code, 302)  # signed out

    def test_after_the_time_is_over_it_is_for_good(self):
        a = self.admin()
        vid = self.api(self.app.test_client(), type="speeding", speed_kmh="18", image=JPEG,
                       detected_at="2026-11-28T08:00:00+08:00").get_json()["id"]
        name = os.path.basename(self.q("SELECT image_path FROM violations WHERE id = ?", vid)[0][0])
        token = self.token_on(self.post(a, f"/admin/violations/{vid}/delete", follow_redirects=True).get_data(as_text=True))
        with self.app.app_context():
            conn = db.get_db()
            conn.execute("UPDATE undo_log SET expires_at = ?", (time.time() - undo.GRACE - 1,))
            conn.commit()
        with a.session_transaction() as s:
            s["undo"] = dict(s["undo"], until=time.time() - 1)
        self.assertNotIn('class="undo-toast"', a.get("/admin/violations").get_data(as_text=True))
        self.assertIn("too late", self.undo(a, token).get_data(as_text=True))
        with self.app.app_context():
            undo.purge()
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "_undo", name)))
        self.assertEqual(self.q("SELECT COUNT(*) FROM undo_log")[0][0], 0)

    def test_the_toast_follows_to_the_next_page_while_time_is_left(self):
        a = self.admin()
        vid = self.api(self.app.test_client(), type="speeding", speed_kmh="18",
                       detected_at="2026-11-28T08:00:00+08:00").get_json()["id"]
        self.post(a, f"/admin/violations/{vid}/delete")
        page = a.get("/admin/").get_data(as_text=True)
        self.assertIn('class="undo-toast"', page)
        left = float(re.search(r'data-left="([\d.]+)"', page).group(1))
        self.assertTrue(0 < left <= undo.SECONDS)

    def test_deleting_a_driver_is_undone_completely(self):
        a = self.admin()
        d, uid = self.driver()
        vehicle = self.q("SELECT id FROM vehicles WHERE user_id = ?", uid)[0][0]
        self.post(a, f"/admin/vehicles/{vehicle}/verify")
        ids = [self.api(self.app.test_client(), type="speeding", speed_kmh=str(15 + i), plate="ABC1234",
                        detected_at=f"2026-11-28T08:0{i}:00+08:00").get_json()["id"] for i in range(2)]
        self.post(d, f"/me/violations/{ids[0]}/appeal", {"kind": "apology", "message": "Sorry, I was late for class."})
        with self.app.app_context():
            conn = db.get_db()
            conn.execute("INSERT INTO sms_log(violation_id, phone, message, status, attempts, created_at) "
                         "VALUES (?, '09171234567', 'x', 'queued', 1, 'now')", (ids[1],))
            conn.commit()
        snap = {t: [dict(r) for r in self.q(f"SELECT * FROM {t} ORDER BY 1")]
                for t in ("users", "vehicles", "violations", "appeals", "sms_log", "email_log")}
        page = self.post(a, f"/admin/users/{uid}/delete", {"confirm": "DELETE"}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("Juan Dela Cruz was deleted.", page)
        self.assertEqual(self.q("SELECT COUNT(*) FROM users WHERE id = ?", uid)[0][0], 0)
        self.assertEqual({r[0] for r in self.q("SELECT phone FROM sms_log")}, {"(deleted driver)"})
        page = self.undo(a, self.token_on(page), "/admin/users").get_data(as_text=True)
        self.assertIn("Juan Dela Cruz is back, with their plates and appeals.", page)
        for t, rows in snap.items():
            self.assertEqual([dict(r) for r in self.q(f"SELECT * FROM {t} ORDER BY 1")], rows, t)
        self.assertEqual(d.get("/me/").status_code, 200)                         # they can carry on

    def test_deactivating_asks_first_and_can_be_undone(self):
        a = self.admin()
        _, uid = self.driver()
        page = a.get("/admin/users").get_data(as_text=True)
        self.assertIn('data-confirm-title="Deactivate Juan Dela Cruz?"', page)
        self.assertIn('data-confirm-ok="Deactivate"', page)
        page = self.post(a, f"/admin/users/{uid}/toggle", follow_redirects=True).get_data(as_text=True)
        self.assertIn("Juan Dela Cruz&#39;s account deactivated.", page)
        self.assertIn('data-confirm-title="Reactivate Juan Dela Cruz?"', page)
        self.assertEqual(self.q("SELECT active FROM users WHERE id = ?", uid)[0][0], 0)
        page = self.undo(a, self.token_on(page), "/admin/users").get_data(as_text=True)
        self.assertIn("account is active again.", page)
        self.assertEqual(self.q("SELECT active FROM users WHERE id = ?", uid)[0][0], 1)

    def test_removing_a_verified_plate_is_undone_with_its_violations(self):
        a = self.admin()
        _, uid = self.driver()
        vehicle = self.q("SELECT id FROM vehicles WHERE user_id = ?", uid)[0][0]
        self.post(a, f"/admin/vehicles/{vehicle}/verify")
        self.api(self.app.test_client(), type="speeding", speed_kmh="16", plate="ABC1234",
                 detected_at="2026-11-28T08:00:00+08:00")
        page = a.get("/admin/vehicles").get_data(as_text=True)
        self.assertIn('data-confirm-title="Remove ABC 1234?"', page)
        self.assertIn('<td class="actions">', page)
        page = self.post(a, f"/admin/vehicles/{vehicle}/delete", follow_redirects=True).get_data(as_text=True)
        self.assertEqual(self.q("SELECT user_id FROM violations")[0][0], None)
        self.undo(a, self.token_on(page), "/admin/vehicles")
        self.assertEqual(self.q("SELECT user_id, vehicle_id, offense_no FROM violations")[0][:], (uid, vehicle, 1))
        self.assertEqual(self.q("SELECT verified FROM vehicles WHERE id = ?", vehicle)[0][0], 1)

    def test_undo_says_so_when_the_plate_was_taken_in_the_meantime(self):
        a = self.admin()
        d, uid = self.driver()
        vehicle = self.q("SELECT id FROM vehicles WHERE user_id = ?", uid)[0][0]
        page = self.post(d, f"/me/vehicles/{vehicle}/remove", follow_redirects=True).get_data(as_text=True)
        self.assertIn("ABC 1234 removed.", page)
        token = self.token_on(page)
        self.post(a, "/admin/vehicles/add", {"user_id": uid, "plate": "ABC1234", "vehicle_type": "car"})
        self.assertIn("couldn&#39;t be undone", self.undo(d, token, "/me/vehicles").get_data(as_text=True))
        self.assertEqual(self.q("SELECT COUNT(*) FROM vehicles")[0][0], 1)

    def test_a_driver_can_undo_removing_their_own_plate(self):
        d, uid = self.driver()
        vehicle = self.q("SELECT id FROM vehicles WHERE user_id = ?", uid)[0][0]
        page = d.get("/me/vehicles").get_data(as_text=True)
        self.assertIn('data-confirm-title="Remove ABC 1234?"', page)
        page = self.post(d, f"/me/vehicles/{vehicle}/remove", follow_redirects=True).get_data(as_text=True)
        self.undo(d, self.token_on(page), "/me/vehicles")
        self.assertEqual(self.q("SELECT plate FROM vehicles WHERE user_id = ?", uid)[0][0], "ABC1234")

    def test_deleting_every_match_is_undone_in_one_go(self):
        a = self.admin()
        for i in range(3):
            self.api(self.app.test_client(), type="speeding", speed_kmh=str(15 + i), image=JPEG,
                     detected_at=f"2026-11-28T08:0{i}:00+08:00")
        page = self.post(a, "/admin/violations/delete-matching", {"confirm": "DELETE"}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("Deleted 3 speeding violations.", page)
        self.assertEqual(self.q("SELECT COUNT(*) FROM violations")[0][0], 0)
        self.assertIn("Brought back 3 speeding violations.", self.undo(a, self.token_on(page)).get_data(as_text=True))
        self.assertEqual(self.q("SELECT COUNT(*) FROM violations")[0][0], 3)
        self.assertEqual(len([f for f in os.listdir(self.tmp.name) if f.endswith(".jpg")]), 3)

    def test_a_new_detector_key_is_asked_about_first(self):
        page = self.admin().get("/admin/settings").get_data(as_text=True)
        self.assertIn('data-confirm-title="Create a new key?"', page)

    def test_detail_pages_have_a_back_button(self):
        a = self.admin()
        vid = self.api(self.app.test_client(), type="speeding", speed_kmh="18",
                       detected_at="2026-11-28T08:00:00+08:00").get_json()["id"]
        page = a.get(f"/admin/violations/{vid}").get_data(as_text=True)
        self.assertIn('href="/admin/violations" data-back data-back-label="Violations"', page)
        d, uid = self.driver()
        self.assertIn('data-back data-back-label="Drivers"', a.get(f"/admin/users/{uid}/delete").get_data(as_text=True))

    def test_your_name_is_a_pill_to_your_account(self):
        a = self.admin()
        page = a.get("/admin/").get_data(as_text=True)
        self.assertIn('class="btn who-pill" href="/admin/account"', page)
        self.assertNotIn('who-pill" href="/admin/account" title="Office Admin: my account" aria-current', page)
        self.assertIn('aria-current="page"', a.get("/admin/account").get_data(as_text=True).split('class="btn who-pill"')[1][:200])
        d, _ = self.driver()
        self.assertIn('class="btn who-pill" href="/me/profile"', d.get("/me/").get_data(as_text=True))

    def test_the_drivers_list_has_drivers_only(self):
        a = self.admin()
        page = a.get("/admin/users").get_data(as_text=True)
        self.assertNotIn("Office Admin", page.split("<main")[1].split("side-foot")[0] if "side-foot" in page.split("<main")[1] else page.split("<main")[1])
        self.assertIn("No drivers have signed up yet.", page)
        self.driver()
        page = a.get("/admin/users").get_data(as_text=True).split("<main")[1]
        self.assertIn("Juan Dela Cruz", page)
        self.assertNotIn("Office Admin", page)

    def test_export_has_its_icon(self):
        page = self.admin().get("/admin/violations").get_data(as_text=True)
        self.assertIn('class="dl"', page)


for name in [n for n in dir(base.AppTest) if n.startswith("test_")]:
    if getattr(UndoTest, name) is getattr(base.AppTest, name):
        setattr(UndoTest, name, None)

if __name__ == "__main__":
    unittest.main()

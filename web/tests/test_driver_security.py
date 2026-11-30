"""Drivers have the same two-step sign-in and notifications on this device as administrators, on their Profile; a
driver who turns notifications on is told on their own devices when a violation is recorded for their vehicle.
Run from the web folder:  python -m unittest discover -s tests -v"""
import json
import os
import re
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from roadsense import db, push, totp  # noqa: E402

import test_app as base  # noqa: E402

SUB = {"endpoint": "https://fcm.googleapis.com/fcm/send/driver1", "keys": {"p256dh": "BPkey", "auth": "authkey"}}
ADMIN_SUB = {"endpoint": "https://fcm.googleapis.com/fcm/send/admin1", "keys": {"p256dh": "BPkey", "auth": "authkey"}}


class DriverSecurityTest(base.AppTest):
    def driver(self):
        d = self.app.test_client()
        self.signup(d)                                    # Juan Dela Cruz, juan@example.com, ABC 1234
        with self.app.app_context():
            db.get_db().execute("UPDATE vehicles SET verified = 1")
            db.get_db().commit()
        return d

    def uid(self):
        with self.app.app_context():
            return db.get_db().execute("SELECT id FROM users WHERE email = 'juan@example.com'").fetchone()[0]

    def fake_push(self):
        import pywebpush
        got = []

        def webpush(info, data, **kw):
            got.append((info["endpoint"], json.loads(data)))
        self.addCleanup(setattr, pywebpush, "webpush", pywebpush.webpush)
        pywebpush.webpush = webpush
        return got

    # ---- the sidebar ----
    def test_profile_is_reached_from_your_name_not_a_second_menu_item(self):
        page = self.driver().get("/me/vehicles").get_data(as_text=True)
        nav = page[page.index("<nav"):page.index("</nav>")]
        self.assertNotIn("/me/profile", nav)
        self.assertIn('class="btn who-pill" href="/me/profile"', page)

    # ---- the Profile page ----
    def test_profile_has_both_panels_pointing_at_the_drivers_own_routes(self):
        page = self.driver().get("/me/profile").get_data(as_text=True)
        self.assertIn("Notifications on this device", page)
        self.assertIn('data-subscribe="/me/push/subscribe"', page)
        self.assertIn("when a violation is recorded for your vehicle", page)
        self.assertIn("Two-step sign-in", page)
        self.assertIn('action="/me/two-step/start"', page)
        self.assertNotIn("/admin/", page.split('id="push-panel"')[1].split("Change password")[0])

    def test_the_administrators_page_is_unchanged(self):
        a = self.app.test_client()
        self.login(a, "admin@example.com", "adminpass1")
        page = a.get("/admin/account").get_data(as_text=True)
        self.assertIn('data-subscribe="/admin/push/subscribe"', page)
        self.assertIn("when a record waits for your check", page)
        self.assertIn('action="/admin/two-step/start"', page)

    def test_a_driver_cannot_use_the_administrators_routes_nor_the_other_way(self):
        d = self.driver()
        self.assertEqual(self.post(d, "/admin/two-step/start").status_code, 403)
        a = self.app.test_client()
        self.login(a, "admin@example.com", "adminpass1")
        self.assertEqual(self.post(a, "/me/push/subscribe", {"subscription": json.dumps(SUB)}).status_code, 302)

    # ---- two-step sign-in for a driver ----
    def turn_on(self, d):
        self.post(d, "/me/two-step/start")
        page = d.get("/me/profile").get_data(as_text=True)
        secret = re.search(r'class="setup-key">([A-Z2-7 ]+)<', page).group(1).replace(" ", "")
        r = self.post(d, "/me/two-step/confirm", {"code": totp.code_at(secret, int(time.time()) // 30)},
                      follow_redirects=True)
        page = r.get_data(as_text=True)
        self.assertIn("Two-step sign-in is on", page)
        return secret, re.findall(r"<code>(\d{4}-\d{4})</code>", page)

    def test_a_driver_turns_it_on_and_logging_in_then_asks_for_the_code(self):
        _, codes = self.turn_on(self.driver())
        self.assertEqual(len(codes), 8)
        c = self.app.test_client()
        r = self.login(c, "juan@example.com", "password1")
        self.assertTrue(r.headers["Location"].endswith("/login/code"))
        self.assertEqual(c.get("/me/profile").status_code, 302)               # not in yet
        tok = self.token(c)
        r = c.post("/login/code", data={"csrf_token": tok, "code": codes[0]})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(c.get("/me/profile").status_code, 200)

    def test_continue_with_google_asks_for_the_code_too(self):
        self.google_on()
        g = self.app.test_client()
        self.google_login(g)
        self.post(g, "/signup/google", {"full_name": "Gina Google", "phone": "0917 123 4567", "plate": "GGG 123",
                                        "vehicle_type": "car"})
        self.post(g, "/me/two-step/start")
        secret = re.search(r'class="setup-key">([A-Z2-7 ]+)<', g.get("/me/profile").get_data(as_text=True)).group(1)
        self.post(g, "/me/two-step/confirm", {"code": totp.code_at(secret.replace(" ", ""), int(time.time()) // 30)})
        again = self.app.test_client()
        r = self.google_login(again)
        self.assertTrue(r.headers["Location"].endswith("/login/code"))
        self.assertEqual(again.get("/me/profile").status_code, 302)

    # ---- notifications for a driver ----
    def test_a_driver_turns_notifications_on_and_off(self):
        d = self.driver()
        self.assertEqual(self.post(d, "/me/push/subscribe", {"subscription": json.dumps(SUB)}).get_json(), {"ok": True})
        self.assertIn("It is on in 1 browser of yours", d.get("/me/profile").get_data(as_text=True))
        self.post(d, "/me/push/unsubscribe", {"endpoint": SUB["endpoint"]})
        with self.app.app_context():
            self.assertEqual(push.count(self.uid()), 0)

    def test_the_drivers_test_button(self):
        got = self.fake_push()
        d = self.driver()
        self.post(d, "/me/push/subscribe", {"subscription": json.dumps(SUB)})
        r = self.post(d, "/me/push/test").get_json()
        self.assertEqual(r["sent"], 1)
        self.assertIn("violation is recorded for your vehicle", got[0][1]["body"])

    def test_a_violation_sent_to_the_driver_reaches_their_devices_only(self):
        got = self.fake_push()
        d = self.driver()
        self.post(d, "/me/push/subscribe", {"subscription": json.dumps(SUB)})
        a = self.app.test_client()
        self.login(a, "admin@example.com", "adminpass1")
        self.post(a, "/admin/push/subscribe", {"subscription": json.dumps(ADMIN_SUB)})
        sent = []
        orig = push.tell_driver
        push.tell_driver = lambda vid, uid: sent.append((vid, uid))
        self.addCleanup(setattr, push, "tell_driver", orig)
        vid = self.api(self.app.test_client(), type="speeding", speed_kmh="31", plate="ABC1234", image=base.JPEG,
                       detected_at="2026-11-10T09:00:00+08:00").get_json()["id"]
        self.assertEqual(sent, [(vid, self.uid())])                  # with the text and the email
        with self.app.app_context():
            self.assertEqual(push.driver_now(vid, self.uid()), 1)
        self.assertEqual(len(got), 1)
        endpoint, data = got[0]
        self.assertEqual(endpoint, SUB["endpoint"])                  # not the administrator's browser
        self.assertEqual(data["title"], "Speeding Violation")
        self.assertIn("ABC 1234 went at 31 km/h", data["body"])
        self.assertEqual(data["url"], f"/me/violations/{vid}")

    def test_a_record_waiting_for_an_administrator_does_not_tell_the_driver_yet(self):
        self.driver()
        sent = []
        orig = push.tell_driver
        push.tell_driver = lambda vid, uid: sent.append(vid)
        self.addCleanup(setattr, push, "tell_driver", orig)
        self.api(self.app.test_client(), type="honking", db_level="90", horn_source="none", plate="ABC1234",
                 detected_at="2026-11-10T09:05:00+08:00")
        self.assertEqual(sent, [])

    def test_no_subscription_no_push(self):
        got = self.fake_push()
        self.driver()
        vid = self.api(self.app.test_client(), type="speeding", speed_kmh="31", plate="ABC1234", image=base.JPEG,
                       detected_at="2026-11-10T09:10:00+08:00").get_json()["id"]
        with self.app.app_context():
            self.assertEqual(push.driver_now(vid, self.uid()), 0)
        self.assertEqual(got, [])


if __name__ == "__main__":
    unittest.main()

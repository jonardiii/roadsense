"""Notifications on an administrator's laptop or phone (Web Push) when a record waits for their check.
Run from the web folder:  python -m unittest discover -s tests -v"""
import base64
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from roadsense import db, push  # noqa: E402

import test_app as base  # noqa: E402

SUB = {"endpoint": "https://fcm.googleapis.com/fcm/send/abc123", "keys": {"p256dh": "BPkey", "auth": "authkey"}}


class PushTest(base.AppTest):
    def admin(self):
        a = self.app.test_client()
        self.login(a, "admin@example.com", "adminpass1")
        return a

    def fake_push(self, status=201):
        import pywebpush
        got = []

        class Resp:
            status_code = status

        def webpush(info, data, **kw):
            got.append((info["endpoint"], json.loads(data), kw["vapid_claims"]))
            if status >= 400:
                raise pywebpush.WebPushException("gone", response=Resp())
        self.addCleanup(setattr, pywebpush, "webpush", pywebpush.webpush)
        pywebpush.webpush = webpush
        return got

    def test_the_key_is_made_once_and_is_a_real_public_key(self):
        a = self.admin()
        k1 = a.get("/admin/push/key").get_json()["key"]
        k2 = a.get("/admin/push/key").get_json()["key"]
        self.assertEqual(k1, k2)
        raw = base64.urlsafe_b64decode(k1 + "=" * (-len(k1) % 4))
        self.assertEqual((len(raw), raw[0]), (65, 4))                 # an uncompressed P-256 point
        with self.app.app_context():
            self.assertNotIn(db.get_setting("vapid_private"), a.get("/admin/account").get_data(as_text=True))

    def test_turning_it_on_and_off(self):
        a = self.admin()
        self.assertEqual(self.post(a, "/admin/push/subscribe", {"subscription": json.dumps(SUB)}).get_json(), {"ok": True})
        self.post(a, "/admin/push/subscribe", {"subscription": json.dumps(SUB)})      # again: still one
        with self.app.app_context():
            self.assertEqual(db.get_db().execute("SELECT COUNT(*) FROM push_subscriptions").fetchone()[0], 1)
        self.assertIn("It is on in 1 browser of yours", a.get("/admin/account").get_data(as_text=True))
        self.post(a, "/admin/push/unsubscribe", {"endpoint": SUB["endpoint"]})
        with self.app.app_context():
            self.assertEqual(db.get_db().execute("SELECT COUNT(*) FROM push_subscriptions").fetchone()[0], 0)

    def test_nonsense_is_refused(self):
        a = self.admin()
        for bad in ("", "{}", json.dumps({"endpoint": "http://not-secure/x", "keys": {"p256dh": "a", "auth": "b"}})):
            self.assertEqual(self.post(a, "/admin/push/subscribe", {"subscription": bad}).status_code, 400)

    def test_a_driver_cannot(self):
        d = self.app.test_client()
        self.signup(d)
        self.assertEqual(self.post(d, "/admin/push/subscribe", {"subscription": json.dumps(SUB)}).status_code, 403)

    def test_a_held_record_is_pushed_once_to_the_administrators(self):
        got = self.fake_push()
        a = self.admin()
        self.post(a, "/admin/push/subscribe", {"subscription": json.dumps(SUB)})
        vid = self.api(self.app.test_client(), type="honking", db_level="90", horn_source="none",
                       detected_at="2026-11-10T09:00:00+08:00").get_json()["id"]
        with self.app.app_context():
            self.assertEqual(push.waiting(vid), 1)
            self.assertEqual(push.waiting(vid), 0)                     # claimed: never twice
            self.assertEqual(push.waiting(), 0)                        # (nor by the minute loop)
        endpoint, data, claims = got[0]
        self.assertEqual(endpoint, SUB["endpoint"])
        self.assertEqual(data["title"], "Review Horn")
        self.assertEqual(data["body"], "A horn was heard but no vehicle was in view")
        self.assertEqual(data["url"], f"/admin/violations/{vid}")
        self.assertTrue(claims["sub"].startswith("mailto:"))

    def test_the_minute_loop_catches_what_was_missed(self):
        got = self.fake_push()
        a = self.admin()
        self.post(a, "/admin/push/subscribe", {"subscription": json.dumps(SUB)})
        self.api(self.app.test_client(), type="honking", db_level="90", horn_source="none",
                 detected_at="2026-11-10T09:00:00+08:00")
        with self.app.app_context():
            self.assertEqual(push.waiting(), 1)
        self.assertEqual(len(got), 1)

    def test_a_browser_that_has_gone_is_forgotten(self):
        self.fake_push(status=410)
        a = self.admin()
        self.post(a, "/admin/push/subscribe", {"subscription": json.dumps(SUB)})
        r = self.post(a, "/admin/push/test").get_json()
        self.assertFalse(r["ok"])
        with self.app.app_context():
            self.assertEqual(db.get_db().execute("SELECT COUNT(*) FROM push_subscriptions").fetchone()[0], 0)

    def test_the_test_button(self):
        got = self.fake_push()
        a = self.admin()
        self.post(a, "/admin/push/subscribe", {"subscription": json.dumps(SUB)})
        self.assertEqual(self.post(a, "/admin/push/test").get_json()["sent"], 1)
        self.assertEqual(got[0][1]["title"], "RoadSense notifications are on")

    def test_the_worker_is_served_from_the_top(self):
        r = self.app.test_client().get("/sw.js")
        self.assertEqual(r.status_code, 200)
        self.assertIn("javascript", r.headers["Content-Type"])
        self.assertEqual(r.headers["Service-Worker-Allowed"], "/")
        self.assertIn(b"showNotification", r.data)
        self.assertNotIn(b'addEventListener("fetch"', r.data)               # it never handles page loads


if __name__ == "__main__":
    unittest.main()

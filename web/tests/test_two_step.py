"""Two-step sign-in for administrators: an authenticator app's code after the password, and backup codes.
Run from the web folder:  python -m unittest discover -s tests -v"""
import os
import re
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from roadsense import db, totp  # noqa: E402

import test_app as base  # noqa: E402


class TotpMath(unittest.TestCase):
    def test_rfc_6238_vectors(self):
        secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"                    # "12345678901234567890"
        for t, want in ((59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (2000000000, "279037")):
            self.assertEqual(totp.code_at(secret, t // 30), want)

    def test_a_code_works_once_and_a_little_late(self):
        s = totp.new_secret()
        now = 1_800_000_000
        c = totp.code_at(s, now // 30)
        step = totp.check(s, c, 0, now=now)
        self.assertTrue(step)
        self.assertIsNone(totp.check(s, c, step, now=now))                # not twice
        self.assertTrue(totp.check(s, totp.code_at(s, now // 30 - 1), 0, now=now))   # a phone clock 30 s behind
        self.assertIsNone(totp.check(s, totp.code_at(s, now // 30 - 3), 0, now=now))  # not 90 s

    def test_backup_codes(self):
        codes, stored = totp.new_backup_codes()
        self.assertEqual(len(codes), 8)
        ok, left = totp.use_backup_code(stored, codes[2].replace("-", ""))
        self.assertTrue(ok)
        self.assertFalse(totp.use_backup_code(left, codes[2])[0])            # used up
        self.assertFalse(totp.use_backup_code(left, "0000-0000")[0] and "0000-0000" not in codes)


class TwoStepTest(base.AppTest):
    def admin(self):
        a = self.app.test_client()
        self.login(a, "admin@example.com", "adminpass1")
        return a

    def turn_on(self, a):
        self.post(a, "/admin/two-step/start")
        page = a.get("/admin/account").get_data(as_text=True)
        secret = re.search(r'class="setup-key">([A-Z2-7 ]+)<', page).group(1).replace(" ", "")
        self.assertIn("<svg", page)                                          # the QR code
        r = self.post(a, "/admin/two-step/confirm", {"code": totp.code_at(secret, int(time.time()) // 30)},
                      follow_redirects=True)
        page = r.get_data(as_text=True)
        self.assertIn("Two-factor authentication is on", page)
        codes = re.findall(r"<code>(\d{4}-\d{4})</code>", page)
        self.assertEqual(len(codes), 8)
        self.assertNotIn("<code>" + codes[0], a.get("/admin/account").get_data(as_text=True))   # shown once
        return secret, codes

    def log_in(self, password="adminpass1"):
        c = self.app.test_client()
        page = c.get("/login").get_data(as_text=True)
        tok = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
        r = c.post("/login", data={"csrf_token": tok, "email": "admin@example.com", "password": password})
        return c, r

    def code_form(self, c, code):
        page = c.get("/login/code").get_data(as_text=True)
        tok = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
        return c.post("/login/code", data={"csrf_token": tok, "code": code})

    def test_the_password_alone_is_no_longer_enough(self):
        secret, _ = self.turn_on(self.admin())
        c, r = self.log_in()
        self.assertTrue(r.headers["Location"].endswith("/login/code"))
        self.assertEqual(c.get("/admin/").status_code, 302)                   # not in yet
        self.assertEqual(self.code_form(c, "000000").status_code, 401)
        with self.app.app_context():
            last = db.get_db().execute("SELECT totp_last FROM users WHERE role='admin'").fetchone()[0]
        r = self.code_form(c, totp.code_at(secret, last + 1 if last >= int(time.time()) // 30 else int(time.time()) // 30))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(c.get("/admin/").status_code, 200)

    def test_a_backup_code_works_once(self):
        _, codes = self.turn_on(self.admin())
        c, _ = self.log_in()
        self.assertEqual(self.code_form(c, codes[0]).status_code, 302)
        self.assertEqual(c.get("/admin/").status_code, 200)
        c2, _ = self.log_in()
        self.assertEqual(self.code_form(c2, codes[0]).status_code, 401)

    def test_five_wrong_codes_send_you_back(self):
        self.turn_on(self.admin())
        c, _ = self.log_in()
        for _ in range(5):
            self.code_form(c, "111111")
        self.assertTrue(c.get("/login/code").headers["Location"].endswith("/login"))

    def test_turning_it_off_needs_the_password_and_a_code(self):
        a = self.admin()
        secret, _ = self.turn_on(a)
        self.post(a, "/admin/two-step/off", {"password": "adminpass1", "code": "123456"})
        with self.app.app_context():
            self.assertIsNotNone(db.get_db().execute("SELECT totp_secret FROM users WHERE role='admin'").fetchone()[0])
        with self.app.app_context():
            last = db.get_db().execute("SELECT totp_last FROM users WHERE role='admin'").fetchone()[0]
        nxt = max(last + 1, int(time.time()) // 30)
        if nxt > int(time.time()) // 30 + 1:
            self.skipTest("clock")
        self.post(a, "/admin/two-step/off", {"password": "adminpass1", "code": totp.code_at(secret, nxt)})
        with self.app.app_context():
            self.assertIsNone(db.get_db().execute("SELECT totp_secret FROM users WHERE role='admin'").fetchone()[0])
        c, r = self.log_in()
        self.assertFalse(r.headers["Location"].endswith("/login/code"))

    def test_without_it_nothing_changes(self):
        c, r = self.log_in()
        self.assertFalse(r.headers["Location"].endswith("/login/code"))
        self.assertIn("Set Up Two-Factor Authentication", self.admin().get("/admin/account").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()

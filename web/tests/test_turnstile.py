"""The "I am human" check (Cloudflare Turnstile, captcha.py): off until both keys are saved in Settings; then Sign up and
Forgot password need it, and Log in asks for it after a few wrong passwords. Cloudflare itself is never called here.
Run from the web folder:  python -m unittest discover -s tests -v"""
import io
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from roadsense import captcha, db  # noqa: E402

import test_app as base  # noqa: E402

SITE, SECRET = "0x4AAAAAAA-test-site", "0x4AAAAAAA-test-secret-do-not-show"


class Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def cloudflare(success):
    return mock.patch.object(captcha, "urlopen",
                             return_value=Answer(json.dumps({"success": success, "error-codes": []}).encode()))


class TurnstileTest(base.AppTest):
    def turn_on(self):
        with self.app.app_context():
            db.set_setting("turnstile_site_key", SITE)
            db.set_setting("turnstile_secret", SECRET)

    def forgot(self, client, **extra):
        return self.post(client, "/forgot", dict(email="admin@example.com", **extra))

    # ---- off (the default) ----
    def test_off_by_default_nothing_changes(self):
        c = self.app.test_client()
        for url in ("/signup", "/forgot", "/login"):
            self.assertNotIn("cf-turnstile", c.get(url).get_data(as_text=True))
        self.assertEqual(self.signup(c).status_code, 302)
        self.assertEqual(self.forgot(self.app.test_client()).status_code, 302)
        for _ in range(4):
            self.login(self.app.test_client(), "admin@example.com", "wrong")
        r = self.login(self.app.test_client(), "admin@example.com", "adminpass1")
        self.assertEqual(r.status_code, 302)

    def test_one_key_alone_keeps_it_off(self):
        with self.app.app_context():
            db.set_setting("turnstile_site_key", SITE)
            self.assertFalse(captcha.enabled())
        self.assertNotIn("cf-turnstile", self.app.test_client().get("/signup").get_data(as_text=True))

    # ---- on ----
    def test_on_the_forms_show_it_and_never_the_secret(self):
        self.turn_on()
        c = self.app.test_client()
        for url in ("/signup", "/forgot"):
            page = c.get(url).get_data(as_text=True)
            self.assertIn(f'data-sitekey="{SITE}"', page)
            self.assertIn("challenges.cloudflare.com/turnstile/v0/api.js", page)
            self.assertNotIn(SECRET, page)
        self.assertNotIn("cf-turnstile", c.get("/login").get_data(as_text=True))   # not before wrong passwords

    def test_sign_up_without_it_is_refused(self):
        self.turn_on()
        r = self.signup(self.app.test_client())
        self.assertEqual(r.status_code, 400)
        self.assertIn("uman verification", r.get_data(as_text=True))
        with self.app.app_context():
            self.assertIsNone(db.get_db().execute("SELECT 1 FROM users WHERE email = 'juan@example.com'").fetchone())

    def test_sign_up_with_a_passing_check(self):
        self.turn_on()
        with cloudflare(True) as call:
            r = self.signup(self.app.test_client(), **{"cf-turnstile-response": "tok"})
        self.assertEqual(r.status_code, 302)
        sent = call.call_args[0][0].data.decode()
        self.assertIn("response=tok", sent)
        self.assertIn("secret=", sent)

    def test_sign_up_with_a_failing_check(self):
        self.turn_on()
        with cloudflare(False):
            r = self.signup(self.app.test_client(), **{"cf-turnstile-response": "bad"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("Verification failed", r.get_data(as_text=True))

    def test_other_mistakes_are_shown_first_without_calling_cloudflare(self):
        self.turn_on()
        with cloudflare(True) as call:
            r = self.signup(self.app.test_client(), confirm="different1", **{"cf-turnstile-response": "tok"})
        self.assertEqual(r.status_code, 400)
        call.assert_not_called()

    def test_forgot_password_needs_it(self):
        self.turn_on()
        r = self.forgot(self.app.test_client())
        self.assertEqual(r.status_code, 400)
        self.assertIn("uman verification", r.get_data(as_text=True))
        with cloudflare(True):
            self.assertEqual(self.forgot(self.app.test_client(), **{"cf-turnstile-response": "tok"}).status_code, 302)

    def test_cloudflare_unreachable_lets_people_through(self):
        self.turn_on()
        with mock.patch.object(captcha, "urlopen", side_effect=OSError("no internet")):
            r = self.signup(self.app.test_client(), **{"cf-turnstile-response": "tok"})
        self.assertEqual(r.status_code, 302)

    def test_log_in_asks_only_after_wrong_passwords(self):
        self.turn_on()
        c = self.app.test_client()
        self.assertEqual(self.login(c, "admin@example.com", "wrong").status_code, 401)
        r = self.login(c, "admin@example.com", "wrong")             # the second wrong one: now it asks
        self.assertIn("cf-turnstile", r.get_data(as_text=True))
        r = self.login(c, "admin@example.com", "adminpass1")         # right password but no check
        self.assertEqual(r.status_code, 400)
        self.assertIn("uman verification", r.get_data(as_text=True))
        with cloudflare(True):
            r = self.post(c, "/login", {"email": "admin@example.com", "password": "adminpass1",
                                        "cf-turnstile-response": "tok"})
        self.assertEqual(r.status_code, 302)

    def test_a_right_password_first_time_needs_nothing(self):
        self.turn_on()
        self.assertEqual(self.login(self.app.test_client(), "admin@example.com", "adminpass1").status_code, 302)

    # ---- Settings ----
    def admin(self):
        a = self.app.test_client()
        self.login(a, "admin@example.com", "adminpass1")
        return a

    def form(self, **fields):
        with self.app.app_context():
            keep = {k: db.get_setting(k) for k in ("speed_limit", "honk_db", "honk_min_seconds", "sms_mode",
                                                     "email_mode", "public_url", "semaphore_sender", "stream_url")}
        return dict(keep, **fields)

    def test_settings_save_keep_and_clear_the_keys(self):
        a = self.admin()
        page = a.get("/admin/settings").get_data(as_text=True)
        self.assertIn("Human Verification", page)
        self.assertIn("Add both keys to turn on.", page)
        self.assertNotIn('name="turnstile_on"', page)                       # no switch before there are keys
        self.post(a, "/admin/settings", self.form(turnstile_site_key=SITE, turnstile_secret=SECRET))
        page = a.get("/admin/settings").get_data(as_text=True)
        self.assertNotIn("Add both keys to turn on.", page)                              # keys saved: on
        self.assertIn(SITE, page)
        self.assertNotIn(SECRET, page)
        self.assertRegex(page, r'name="turnstile_on" checked')               # the switch shows on, as it is
        self.post(a, "/admin/settings", self.form(turnstile_site_key=SITE, turnstile_secret=""))   # blank keeps it
        with self.app.app_context():
            self.assertEqual(db.get_setting("turnstile_secret"), SECRET)
        # the switch turned off: off, and the keys are kept
        self.post(a, "/admin/settings", self.form(turnstile_site_key=SITE, turnstile_switch="1"))
        with self.app.app_context():
            self.assertFalse(captcha.enabled())
            self.assertEqual((db.get_setting("turnstile_site_key"), db.get_setting("turnstile_secret")), (SITE, SECRET))
        page = a.get("/admin/settings").get_data(as_text=True)
        self.assertIn('name="turnstile_on">', page)                                       # the switch shows off
        self.assertNotRegex(page, r'name="turnstile_on" checked')
        self.assertNotIn("cf-turnstile", self.app.test_client().get("/signup").get_data(as_text=True))
        # and on again, without typing the keys again
        self.post(a, "/admin/settings", self.form(turnstile_site_key=SITE, turnstile_switch="1", turnstile_on="on"))
        with self.app.app_context():
            self.assertTrue(captcha.enabled())
        # emptying the site key removes it: off
        self.post(a, "/admin/settings", self.form(turnstile_site_key="", turnstile_switch="1", turnstile_on="on"))
        with self.app.app_context():
            self.assertFalse(captcha.enabled())

    def test_saving_other_settings_leaves_the_keys_alone(self):
        self.turn_on()
        a = self.admin()
        self.post(a, "/admin/settings", self.form(speed_limit="30"))
        with self.app.app_context():
            self.assertEqual(db.get_setting("speed_limit"), "30")
            self.assertTrue(captcha.enabled())


if __name__ == "__main__":
    unittest.main()

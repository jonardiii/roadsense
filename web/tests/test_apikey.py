"""The detector's API key is kept like a saved password: never written into the Settings page, shown only to an
administrator who types their password again, with a few tries at most.
Run from the web folder:  python -m unittest discover -s tests -v"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from roadsense import db  # noqa: E402

import test_app as base  # noqa: E402


class ApiKeyTest(base.AppTest):
    def admin(self):
        a = self.app.test_client()
        self.login(a, "admin@example.com", "adminpass1")
        return a

    def show(self, client, password):
        return self.post(client, "/admin/settings/api-key/show", {"password": password})

    def test_the_settings_page_never_holds_the_key(self):
        page = self.admin().get("/admin/settings").get_data(as_text=True)
        self.assertNotIn(self.key, page)
        self.assertIn("••••", page)
        self.assertIn("apikey.js", page)

    def test_your_password_shows_it(self):
        a = self.admin()
        r = self.show(a, "adminpass1")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json(), {"ok": True, "key": self.key})
        self.assertEqual(r.headers["Cache-Control"], "no-store")

    def test_a_wrong_password_does_not_and_five_lock_it(self):
        a = self.admin()
        for n in range(5):
            r = self.show(a, "wrong")
            self.assertEqual(r.status_code, 403)
            self.assertNotIn(self.key, r.get_data(as_text=True))
        r = self.show(a, "adminpass1")                         # even the right one, for 10 minutes
        self.assertEqual(r.status_code, 429)
        self.assertNotIn(self.key, r.get_data(as_text=True))

    def test_a_driver_or_a_stranger_cannot(self):
        d = self.app.test_client()
        self.signup(d)
        self.assertEqual(self.show(d, "password1").status_code, 403)
        r = self.show(self.app.test_client(), "adminpass1")
        self.assertIn(r.status_code, (302, 403))
        self.assertNotIn(self.key, r.get_data(as_text=True))

    def test_a_new_key_is_shown_the_same_way(self):
        a = self.admin()
        self.post(a, "/admin/settings/api-key")
        with self.app.app_context():
            new = db.get_setting("api_key")
        self.assertNotEqual(new, self.key)
        self.assertNotIn(new, a.get("/admin/settings").get_data(as_text=True))
        self.assertEqual(self.show(a, "adminpass1").get_json()["key"], new)


if __name__ == "__main__":
    unittest.main()

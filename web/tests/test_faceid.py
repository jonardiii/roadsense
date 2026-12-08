"""Face ID with the laptop camera (faceid.py): set up on the account page, then signing in with a look.
The browser's face model is stood in for by made-up face prints: 128 numbers per look, as face.js sends them.
Run from the web folder:  python -m unittest discover -s tests -v"""
import json
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from roadsense import db, totp  # noqa: E402

import test_app as base  # noqa: E402


def face(seed):
    """A person's face print (unit length, as the model's are)."""
    r = random.Random(seed)
    v = [r.gauss(0, 1) for _ in range(128)]
    n = sum(x * x for x in v) ** .5
    return [x / n for x in v]


def looks(person, n=8, wobble=0.012, seed=1):
    """n looks of the same face: a little different each time, as from a camera."""
    r = random.Random(seed)
    return [[x + r.gauss(0, wobble) for x in person] for _ in range(n)]


ALICE, BOB = face(1), face(2)


class FaceIdTest(base.AppTest):
    def admin(self):
        a = self.app.test_client()
        self.login(a, "admin@example.com", "adminpass1")
        return a

    def set_up(self, client, person, prefix="/admin"):
        r = self.post(client, prefix + "/faceid/add", {"prints": json.dumps(looks(person))})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        self.assertTrue(r.get_json()["ok"])

    def sign_in(self, person, client=None, seed=7):
        c = client or self.app.test_client()
        c.get("/login")
        return c, self.post(c, "/login/face", {"prints": json.dumps(looks(person, n=3, seed=seed))})

    def test_the_login_page_offers_face_id(self):
        page = self.app.test_client().get("/login").get_data(as_text=True)
        self.assertIn("data-faceid-login", page)
        self.assertIn("Sign in with Face ID", page)
        self.assertIn("/login/face", page)
        self.assertIn("faceid/face-api.js", page)

    def test_face_id_does_not_start_by_itself_over_a_message(self):
        """Google refusing an administrator's address sends them back to Sign In with a message: the page stays as it
        is (email, password, Google), and the camera does not open by itself."""
        c = self.app.test_client()
        self.assertIn('data-auto="1"', c.get("/login").get_data(as_text=True))
        with c.session_transaction() as s:
            s["_flashes"] = [("error", "Administrator accounts sign in with email and password, not Google.")]
        page = c.get("/login").get_data(as_text=True)
        self.assertIn('data-auto="0"', page)
        self.assertIn("Sign In Another Way", page)

    def test_the_face_model_is_part_of_the_website(self):
        c = self.app.test_client()
        for name in ("face-api.js", "tiny_face_detector_model-weights_manifest.json", "face_landmark_68_model.bin",
                     "face_recognition_model.bin"):
            self.assertEqual(c.get("/static/faceid/" + name).status_code, 200, name)

    def test_set_up_then_sign_in_with_a_look(self):
        a = self.admin()
        self.set_up(a, ALICE)
        self.assertIn("Face ID Is On", a.get("/admin/account").get_data(as_text=True))
        c, r = self.sign_in(ALICE)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["ok"])
        self.assertEqual(r.get_json()["next"], "/admin/")
        self.assertEqual(c.get("/admin/").status_code, 200)
        with self.app.app_context():
            self.assertTrue(db.get_db().execute("SELECT last_used_at FROM face_ids").fetchone()[0])

    def test_only_numbers_are_kept_never_a_picture(self):
        self.set_up(self.admin(), ALICE)
        with self.app.app_context():
            row = db.get_db().execute("SELECT * FROM face_ids").fetchone()
        prints = json.loads(row["prints"])
        self.assertEqual(len(prints), 8)
        self.assertTrue(all(len(p) == 128 for p in prints))

    def test_someone_else_is_not_let_in(self):
        self.set_up(self.admin(), ALICE)
        c, r = self.sign_in(BOB)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.get_json()["ok"])
        self.assertTrue(r.get_json()["keep"])          # the camera keeps looking until the time runs out
        self.assertEqual(c.get("/admin/").status_code, 302)

    def test_two_look_alikes_are_never_confused(self):
        self.set_up(self.admin(), ALICE)
        d = self.app.test_client()
        self.signup(d)
        twin = [x + 0.001 for x in ALICE]
        self.set_up(d, twin, prefix="/me")
        c, r = self.sign_in(ALICE)
        self.assertFalse(r.get_json()["ok"])           # too close to call: nobody is signed in

    def test_two_circles_of_looks_are_kept(self):
        a = self.admin()
        r = self.post(a, "/admin/faceid/add", {"prints": json.dumps(looks(ALICE, n=20, wobble=0.03))})
        self.assertEqual(r.status_code, 200)
        with self.app.app_context():
            self.assertEqual(len(json.loads(db.get_db().execute("SELECT prints FROM face_ids").fetchone()[0])), 20)

    def test_a_set_up_with_two_people_is_refused(self):
        r = self.post(self.admin(), "/admin/faceid/add", {"prints": json.dumps(looks(ALICE, 4) + looks(BOB, 4))})
        self.assertEqual(r.status_code, 400)
        with self.app.app_context():
            self.assertEqual(db.get_db().execute("SELECT COUNT(*) FROM face_ids").fetchone()[0], 0)

    def test_nonsense_is_refused(self):
        a = self.admin()
        for bad in ("", "[]", "[[1,2,3]]", json.dumps([["x"] * 128] * 8), json.dumps([[1e9] * 128] * 8)):
            r = self.post(a, "/admin/faceid/add", {"prints": bad})
            self.assertEqual(r.status_code, 400, bad[:20])

    def test_two_step_still_asks_for_its_code(self):
        self.set_up(self.admin(), ALICE)
        with self.app.app_context():
            db.get_db().execute("UPDATE users SET totp_secret = ? WHERE email = 'admin@example.com'", (totp.new_secret(),))
            db.get_db().commit()
        c, r = self.sign_in(ALICE)
        self.assertTrue(r.get_json()["ok"])
        self.assertEqual(r.get_json()["next"], "/login/code")
        self.assertEqual(c.get("/admin/").status_code, 302)   # not in until the code is entered

    def test_a_closed_account_cannot_sign_in(self):
        self.set_up(self.admin(), ALICE)
        with self.app.app_context():
            db.get_db().execute("UPDATE users SET active = 0 WHERE email = 'admin@example.com'")
            db.get_db().commit()
        c, r = self.sign_in(ALICE)
        self.assertEqual(r.status_code, 403)
        self.assertFalse(r.get_json()["keep"])

    def test_endless_tries_are_stopped(self):
        self.set_up(self.admin(), ALICE)
        c = self.app.test_client()
        c.get("/login")
        for k in range(40):
            self.post(c, "/login/face", {"prints": json.dumps(looks(BOB, n=1, seed=k))})
        r = self.post(c, "/login/face", {"prints": json.dumps(looks(ALICE, n=3))})
        self.assertEqual(r.status_code, 403)          # even the right face, after 40 wrong ones in two minutes
        self.assertIn("password", r.get_json()["error"])

    def test_drivers_have_it_too(self):
        d = self.app.test_client()
        self.signup(d)
        self.set_up(d, BOB, prefix="/me")
        self.assertIn("Face ID Is On", d.get("/me/profile").get_data(as_text=True))
        c, r = self.sign_in(BOB)
        self.assertEqual(r.get_json()["next"], "/me/")

    def test_turning_it_off_needs_the_password(self):
        a = self.admin()
        self.set_up(a, ALICE)
        self.post(a, "/admin/faceid/remove", {"password": "wrong"})
        with self.app.app_context():
            self.assertEqual(db.get_db().execute("SELECT COUNT(*) FROM face_ids").fetchone()[0], 1)
        self.post(a, "/admin/faceid/remove", {"password": "adminpass1"})
        with self.app.app_context():
            self.assertEqual(db.get_db().execute("SELECT COUNT(*) FROM face_ids").fetchone()[0], 0)
        c, r = self.sign_in(ALICE)
        self.assertFalse(r.get_json()["ok"])

    def test_an_alternate_appearance_needs_the_password_and_then_signs_in_too(self):
        a = self.admin()
        page = a.get("/admin/account").get_data(as_text=True)
        self.assertIn("Set Up Face ID", page)
        self.assertNotIn("Set Up an Alternate Appearance", page)          # (only once Face ID is on)
        self.set_up(a, ALICE)
        page = a.get("/admin/account").get_data(as_text=True)
        self.assertIn("Set Up an Alternate Appearance", page)
        self.assertIn("Reset Face ID", page)
        glasses = face(3)                                                # the same person, looking quite different
        # not without the password, and not with a wrong one
        r = self.post(a, "/admin/faceid/add", {"prints": json.dumps(looks(glasses)), "alt": "1"})
        self.assertEqual(r.status_code, 403)
        r = self.post(a, "/admin/faceid/alternate", {"password": "wrong"})
        self.assertEqual(r.status_code, 403)
        r = self.post(a, "/admin/faceid/add", {"prints": json.dumps(looks(glasses)), "alt": "1"})
        self.assertEqual(r.status_code, 403)
        # with it: kept beside the first look, which stays
        self.assertTrue(self.post(a, "/admin/faceid/alternate", {"password": "adminpass1"}).get_json()["ok"])
        r = self.post(a, "/admin/faceid/add", {"prints": json.dumps(looks(glasses)), "alt": "1"})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        page = a.get("/admin/account").get_data(as_text=True)
        self.assertIn("Alternate appearance added", page)
        self.assertNotIn("Set Up an Alternate Appearance", page)          # (two looks at most, as on an iPhone)
        # the password is good once: another alternate needs it again
        r = self.post(a, "/admin/faceid/add", {"prints": json.dumps(looks(BOB)), "alt": "1"})
        self.assertEqual(r.status_code, 403)
        # either look signs in
        for person in (ALICE, glasses):
            c, r = self.sign_in(person)
            self.assertTrue(r.get_json()["ok"], r.get_json())
        # Reset Face ID takes both away
        self.post(a, "/admin/faceid/remove", {"password": "adminpass1"})
        for person in (ALICE, glasses):
            c, r = self.sign_in(person)
            self.assertFalse(r.get_json()["ok"])

    def test_no_alternate_without_face_id(self):
        a = self.admin()
        r = self.post(a, "/admin/faceid/alternate", {"password": "adminpass1"})
        self.assertEqual(r.status_code, 400)

    def test_a_driver_has_it_too(self):
        d = self.app.test_client()
        self.signup(d)
        self.set_up(d, BOB, prefix="/me")
        self.assertIn("Set Up an Alternate Appearance", d.get("/me/profile").get_data(as_text=True))
        self.assertTrue(self.post(d, "/me/faceid/alternate", {"password": "password1"}).get_json()["ok"])
        r = self.post(d, "/me/faceid/add", {"prints": json.dumps(looks(face(4))), "alt": "1"})
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        c, r = self.sign_in(face(4))
        self.assertEqual(r.get_json()["next"], "/me/")

    def test_deleting_a_driver_deletes_the_face_and_undo_brings_it_back(self):
        d = self.app.test_client()
        self.signup(d)
        self.set_up(d, BOB, prefix="/me")
        with self.app.app_context():
            uid = db.get_db().execute("SELECT id FROM users WHERE email = 'juan@example.com'").fetchone()[0]
        a = self.admin()
        self.post(a, f"/admin/users/{uid}/delete", {"confirm": "DELETE"})
        with self.app.app_context():
            self.assertEqual(db.get_db().execute("SELECT COUNT(*) FROM face_ids").fetchone()[0], 0)
            token = db.get_db().execute("SELECT token FROM undo_log ORDER BY rowid DESC").fetchone()[0]
        self.post(a, "/undo", {"token": token, "back": "/admin/users"})
        with self.app.app_context():
            self.assertEqual(db.get_db().execute("SELECT COUNT(*) FROM face_ids").fetchone()[0], 1)


class OneAddressTest(base.AppTest):
    """Google's sign-in needs the same return address every time: the site has one, localhost."""
    def test_pages_on_127_0_0_1_move_to_localhost(self):
        r = self.app.test_client().get("/login?next=x", base_url="http://127.0.0.1:5000")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.headers["Location"], "http://localhost:5000/login?next=x")

    def test_the_detector_and_files_answer_on_either(self):
        c = self.app.test_client()
        self.assertNotEqual(c.post("/api/v1/heartbeat", base_url="http://127.0.0.1:5000").status_code, 302)
        self.assertEqual(c.get("/static/style.css", base_url="http://127.0.0.1:5000").status_code, 200)

    def test_settings_show_the_exact_address_to_register(self):
        a = self.app.test_client()
        self.login(a, "admin@example.com", "adminpass1")
        page = a.get("/admin/settings", base_url="http://localhost:5000").get_data(as_text=True)
        self.assertIn('<code id="google-uri">http://localhost:5000/auth/google/callback</code>', page)
        self.assertIn("google-uri-copy", page)
        self.assertIn("Test users", page)

    def test_google_refusing_says_what_to_check(self):
        with self.app.app_context():
            from roadsense import db as d
            d.set_setting("google_client_id", "123-abc.apps.googleusercontent.com")
            d.set_setting("google_client_secret", "s")
        c = self.app.test_client()
        c.get("/auth/google")
        page = c.get("/auth/google/callback?error=access_denied", follow_redirects=True).get_data(as_text=True)
        self.assertIn("test user", page)

    def test_the_google_return_address_is_on_localhost(self):
        a = self.app.test_client()
        self.login(a, "admin@example.com", "adminpass1")
        self.assertIn("http://localhost/auth/google/callback", a.get("/admin/settings").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()

"""End-to-end checks. Run from the web folder:  python -m unittest discover -s tests -v"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from werkzeug.security import generate_password_hash  # noqa: E402

from roadsense import create_app, db, utils  # noqa: E402

# Smallest valid JPEG header bytes are enough: the server checks the file signature.
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64


class AppTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app({
            "TESTING": True,
            "DATABASE": os.path.join(self.tmp.name, "t.db"),
            "EVIDENCE_DIR": self.tmp.name,
        })
        with self.app.app_context():
            conn = db.get_db()
            conn.execute(
                "INSERT INTO users(full_name,email,password_hash,role,created_at) VALUES (?,?,?,?,?)",
                ("Office Admin", "admin@example.com", generate_password_hash("adminpass1"), "admin", utils.now_str()))
            conn.commit()
            # These tests send speeds only a little over the limit, with none of the detector's 95% range: with the
            # usual 5 km/h margin they would wait for an administrator. test_review.py tests the waiting.
            db.set_setting("speed_auto_margin", "0")
            self.key = db.get_setting("api_key")

    def tearDown(self):
        self.tmp.cleanup()

    # ---- helpers ----
    def token(self, client):
        # Pages that render a form create the token. Logged-in clients are redirected away
        # from /login, so set one directly in the session when it's missing.
        with client.session_transaction() as s:
            s.setdefault("_csrf", "test-csrf-token")
            return s["_csrf"]

    def post(self, client, url, data=None, **kw):
        data = dict(data or {})
        data["csrf_token"] = self.token(client)
        return client.post(url, data=data, **kw)

    def login(self, client, email, password):
        return self.post(client, "/login", {"email": email, "password": password})

    def signup(self, client, **over):
        data = dict(full_name="Juan Dela Cruz", email="juan@example.com", phone="0917 123 4567",
                    plate="ABC 1234", vehicle_type="car", password="password1", confirm="password1")
        data.update(over)
        return self.post(client, "/signup", data)

    def api(self, client, **fields):
        fields = {k: v for k, v in fields.items() if v is not None}
        image = fields.pop("image", None)
        video = fields.pop("video", None)
        audio = fields.pop("audio", None)
        if audio:
            import io
            fields["audio"] = (io.BytesIO(audio), "x.wav")
        if video:
            import io
            fields["video"] = (io.BytesIO(video), "x.mp4")
        if image:
            import io
            fields["image"] = (io.BytesIO(image), "x.jpg")
        return client.post("/api/v1/violations", data=fields,
                           headers={"X-API-Key": self.key}, content_type="multipart/form-data")

    # ---- tests ----
    def test_the_second_record_of_a_pass_restamps_the_firsts_photo(self):
        import io
        from roadsense import db as rdb
        c = self.app.test_client()
        first = self.api(c, type="speeding", speed_kmh="30", detected_at="2026-12-09T10:00:00", vehicle_ref="ab12-3",
                         event_id="aaaa1111", image=JPEG)
        self.assertEqual(first.status_code, 201)
        newer = JPEG + b"both"
        fields = dict(type="honking", detected_at="2026-12-09T10:00:04", vehicle_ref="ab12-3", event_id="bbbb2222",
                      partner_event_id="aaaa1111", image=(io.BytesIO(JPEG), "x.jpg"),
                      partner_image=(io.BytesIO(newer), "p.jpg"))
        r = c.post("/api/v1/violations", data=fields, headers={"X-API-Key": self.key},
                   content_type="multipart/form-data")
        self.assertEqual(r.status_code, 201)
        with self.app.app_context():
            row = rdb.get_db().execute("SELECT image_path FROM violations WHERE event_id = 'aaaa1111'").fetchone()
        with open(os.path.join(self.tmp.name, row["image_path"]), "rb") as fh:
            self.assertEqual(fh.read(), newer)
        # another vehicle's record can never be touched this way
        fields = dict(type="honking", detected_at="2026-12-09T10:00:09", vehicle_ref="zz99-1", event_id="cccc3333",
                      partner_event_id="aaaa1111", partner_image=(io.BytesIO(JPEG + b"other"), "p.jpg"))
        c.post("/api/v1/violations", data=fields, headers={"X-API-Key": self.key}, content_type="multipart/form-data")
        with self.app.app_context():
            again = rdb.get_db().execute("SELECT image_path FROM violations WHERE event_id = 'aaaa1111'").fetchone()
        self.assertEqual(again["image_path"], row["image_path"])

    def test_a_vehicle_that_sped_and_honked_shows_both(self):
        c = self.app.test_client()
        # the same pass (the detector's vehicle_ref), no plate read; and another vehicle on its own
        self.api(c, type="speeding", speed_kmh="20", detected_at="2026-11-20T10:00:05", vehicle_ref="ab12cd34-7")
        self.api(c, type="honking", detected_at="2026-11-20T10:00:00", vehicle_ref="ab12cd34-7")
        self.api(c, type="honking", detected_at="2026-11-20T10:00:02", vehicle_ref="ab12cd34-8")
        # older records with no vehicle_ref: the same plate within a minute and a half
        self.api(c, type="speeding", speed_kmh="20", plate="XYZ 789", detected_at="2026-11-20T11:00:00")
        self.api(c, type="honking", plate="XYZ 789", detected_at="2026-11-20T11:01:00")
        self.api(c, type="honking", plate="XYZ 789", detected_at="2026-11-20T15:00:00")   # (hours later: not)
        self.login(c, "admin@example.com", "adminpass1")
        page = c.get("/admin/violations").get_data(as_text=True)
        # named in the order they happened: the horn came first on the first pass, the speeding on the second
        self.assertEqual((page.count("Honking and Speeding"), page.count("Speeding and Honking")), (2, 2))
        self.assertIn('<option value="">Both</option>', page)                 # (the Type filter: Both, not All)
        with self.app.app_context():
            ids = [r[0] for r in db.get_db().execute(
                "SELECT id FROM violations WHERE vehicle_ref = 'ab12cd34-7' ORDER BY type DESC")]
        record = c.get(f"/admin/violations/{ids[0]}").get_data(as_text=True)          # the speeding one
        self.assertIn("<h1>Honking and Speeding Violation</h1>", record)
        self.assertIn(f"/admin/violations/{ids[1]}", record)                       # the pill to the horn's record
        self.assertIn("Honking Record", record)
        # a dismissed horn is no longer said
        with self.app.app_context():
            db.get_db().execute("UPDATE violations SET status = 'dismissed' WHERE id = ?", (ids[1],))
            db.get_db().commit()
        self.assertIn("<h1>Speeding Violation</h1>", c.get(f"/admin/violations/{ids[0]}").get_data(as_text=True))

    def test_api_needs_key(self):
        c = self.app.test_client()
        self.assertEqual(c.get("/api/v1/health").status_code, 401)
        self.assertEqual(c.get("/api/v1/health", headers={"X-API-Key": "nope"}).status_code, 401)
        self.assertEqual(c.get("/api/v1/health", headers={"X-API-Key": self.key}).status_code, 200)
        cfg = c.get("/api/v1/config", headers={"X-API-Key": self.key}).get_json()
        self.assertEqual(cfg["speed_limit_kmh"], 10.0)

    def test_signup_validation_and_login(self):
        c = self.app.test_client()
        self.assertEqual(self.signup(c, phone="12345").status_code, 400)
        self.assertEqual(self.signup(c, confirm="different").status_code, 400)
        self.assertEqual(self.signup(c, password="short", confirm="short").status_code, 400)
        self.assertEqual(self.signup(c).status_code, 302)
        # duplicate email / plate refused
        c2 = self.app.test_client()
        self.assertEqual(self.signup(c2).status_code, 400)
        # wrong password
        c3 = self.app.test_client()
        self.assertEqual(self.login(c3, "juan@example.com", "wrongwrong").status_code, 401)
        self.assertEqual(self.login(c3, "juan@example.com", "password1").status_code, 302)
        self.assertEqual(c3.get("/me/").status_code, 200)

    def test_roles_and_anonymous_access(self):
        anon = self.app.test_client()
        for url in ("/admin/", "/me/", "/admin/settings", "/admin/reports.csv"):
            r = anon.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertIn("/login", r.headers["Location"])
        driver = self.app.test_client()
        self.signup(driver)
        for url in ("/admin/", "/admin/settings", "/admin/vehicles", "/admin/reports.csv", "/admin/live",
                    "/admin/live/stream/live/live.m3u8", "/admin/live/stream/live/seg_1.ts", "/admin/live/stream/video_feed"):
            self.assertEqual(driver.get(url).status_code, 403, url)     # (the live feed is for admins only)
        admin = self.app.test_client()
        self.login(admin, "admin@example.com", "adminpass1")
        self.assertEqual(admin.get("/admin/").status_code, 200)
        self.assertEqual(admin.get("/me/").status_code, 302)  # admins go to their own dashboard

    def test_horn_can_be_dismissed_without_an_appeal(self):
        admin = self.app.test_client()
        self.login(admin, "admin@example.com", "adminpass1")
        r = self.api(admin, type="honking", plate="HHH1111", db_level="95", detected_at="2026-11-10T09:00:00",
                     sound_note="Vehicle horn, car horn, honking 0.82; Engine 0.30")
        vid = r.get_json()["id"]
        self.assertIn(b"Sound Heard", admin.get(f"/admin/violations/{vid}").data)
        self.post(admin, f"/admin/violations/{vid}/decision", {"decision": "dismissed"})
        with self.app.app_context():
            row = db.get_db().execute("SELECT status, offense_no FROM violations WHERE id=?", (vid,)).fetchone()
        self.assertEqual((row["status"], row["offense_no"]), ("dismissed", None))

    def test_speeding_can_be_dismissed_restored_and_plate_corrected(self):
        admin = self.app.test_client()
        self.login(admin, "admin@example.com", "adminpass1")
        r = self.api(admin, type="speeding", plate="AAA1111", speed_kmh="30", detected_at="2026-11-10T08:00:00")
        vid = r.get_json()["id"]
        # a wrongly read plate is corrected by hand; the old plate's count closes up
        r2 = self.api(admin, type="speeding", plate="AAA1111", speed_kmh="31", detected_at="2026-11-10T08:30:00")
        self.assertEqual(r2.get_json()["offense_no"], 2)
        self.assertIn(b"Correct Plate", admin.get(f"/admin/violations/{vid}").data)
        self.post(admin, f"/admin/violations/{vid}/set-plate", {"plate": "bbb 2222"})
        with self.app.app_context():
            conn = db.get_db()
            self.assertEqual(conn.execute("SELECT plate, offense_no FROM violations WHERE id=?", (vid,)).fetchone()[:], ("BBB2222", 1))
            self.assertEqual(conn.execute("SELECT offense_no FROM violations WHERE id=?", (r2.get_json()["id"],)).fetchone()[0], 1)
        # speeding, no appeal: dismiss works, nothing is counted, then it can be restored
        self.post(admin, f"/admin/violations/{vid}/decision", {"decision": "dismissed", "note": "No vehicle in the picture"})
        with self.app.app_context():
            row = db.get_db().execute("SELECT status, offense_no FROM violations WHERE id=?", (vid,)).fetchone()
        self.assertEqual((row["status"], row["offense_no"]), ("dismissed", None))
        page = admin.get(f"/admin/violations/{vid}").data
        self.assertIn(b">Restore</button>", page)
        self.assertIn(b"chip-dismissed", page)
        self.post(admin, f"/admin/violations/{vid}/decision", {"decision": "restored"})
        with self.app.app_context():
            row = db.get_db().execute("SELECT status, offense_no FROM violations WHERE id=?", (vid,)).fetchone()
        self.assertEqual((row["status"], row["offense_no"]), ("flagged", 1))

    def test_horn_with_no_vehicle_in_view_is_kept_for_review_and_not_counted(self):
        admin = self.app.test_client()
        self.login(admin, "admin@example.com", "adminpass1")
        r = self.api(admin, type="honking", horn_source="none", detected_at="2026-11-10T09:00:00", db_level="90")
        self.assertEqual(r.status_code, 201)
        vid = r.get_json()["id"]
        self.assertIsNone(r.get_json()["offense_no"])
        with self.app.app_context():
            row = db.get_db().execute("SELECT sms_status, offense_no, horn_source FROM violations WHERE id=?", (vid,)).fetchone()
        self.assertEqual(tuple(row), ("awaiting_review", None, "none"))
        page = admin.get(f"/admin/violations/{vid}").data
        self.assertIn(b"Not in view", page)
        self.assertIn(b"No vehicle in view", page)
        self.assertNotIn(b"Confirm horn", page)
        self.assertIn(b"Not in view", admin.get("/admin/violations").data)
        # it is a lead, not a violation: the totals and the unidentified list leave it out
        with self.app.app_context():
            self.assertEqual(db.get_db().execute(
                "SELECT COUNT(*) FROM violations WHERE status != 'dismissed' AND COALESCE(horn_source, '') != 'none'").fetchone()[0], 0)
        self.assertNotIn(b"RS-20261110", admin.get("/admin/repeat").data)
        # the administrator recognises the vehicle in the clip and enters its plate: now it counts
        self.post(admin, f"/admin/violations/{vid}/set-plate", {"plate": "ccc 3333"})
        with self.app.app_context():
            row = db.get_db().execute("SELECT plate, offense_no, horn_source FROM violations WHERE id=?", (vid,)).fetchone()
        self.assertEqual(tuple(row), ("CCC3333", 1, "identified"))
        self.assertIn(b"Set by an administrator", admin.get(f"/admin/violations/{vid}").data)

    def test_horn_source_is_only_accepted_for_honking_and_known_values(self):
        admin = self.app.test_client()
        self.login(admin, "admin@example.com", "adminpass1")
        r1 = self.api(admin, type="speeding", speed_kmh="30", horn_source="none", detected_at="2026-11-10T09:10:00")
        r2 = self.api(admin, type="honking", horn_source="bogus", detected_at="2026-11-10T09:20:00")
        r3 = self.api(admin, type="honking", horn_source="entering", plate="DDD4444", detected_at="2026-11-10T09:30:00")
        with self.app.app_context():
            got = [db.get_db().execute("SELECT horn_source FROM violations WHERE id=?", (r.get_json()["id"],)).fetchone()[0]
                   for r in (r1, r2, r3)]
        self.assertEqual(got, [None, None, "entering"])

    def test_unregistered_plate_is_counted_by_plate(self):
        admin = self.app.test_client()
        self.login(admin, "admin@example.com", "adminpass1")
        a = self.api(admin, type="speeding", plate="QQQ1111", speed_kmh="30", detected_at="2026-11-10T08:00:00")
        b = self.api(admin, type="honking", plate="QQQ1111", db_level="95", detected_at="2026-11-10T09:00:00")
        c = self.api(admin, type="speeding", speed_kmh="30", detected_at="2026-11-10T10:00:00")  # plate not read
        self.assertEqual(a.get_json()["offense_no"], 1)
        self.assertEqual(b.get_json()["offense_no"], 2)
        self.assertEqual(c.get_json()["offense_no"], 1)   # plate not read: still counted, on its own
        page = admin.get(f"/admin/violations/{c.get_json()['id']}").data
        self.assertIn(b"Identify Vehicle", page)
        # repeat list shows the plate with 2 violations, and the unidentified record
        rep = admin.get("/admin/repeat").data
        self.assertIn(b"QQQ 1111", rep) if b"QQQ 1111" in rep else self.assertIn(b"QQQ1111", rep)
        self.assertIn(c.get_json()["record_id"].encode(), rep)
        # the administrator reads the plate from the photo: it now counts under QQQ1111 as #3
        r = self.post(admin, f"/admin/violations/{c.get_json()['id']}/set-plate", {"plate": "qqq 1111"})
        self.assertEqual(r.status_code, 302)
        with self.app.app_context():
            n = db.get_db().execute("SELECT offense_no, plate FROM violations WHERE id=?", (c.get_json()["id"],)).fetchone()
        self.assertEqual((n["offense_no"], n["plate"]), (3, "QQQ1111"))
        self.assertIn(b"counted by plate", admin.get(f"/admin/violations/{b.get_json()['id']}").data)
        self.post(admin, f"/admin/violations/{a.get_json()['id']}/delete")     # numbers close up
        with self.app.app_context():
            n = db.get_db().execute("SELECT offense_no FROM violations WHERE id=?", (b.get_json()["id"],)).fetchone()[0]
        self.assertEqual(n, 1)
        # the set plate record is #2 now (b stays 1, c follows)
        with self.app.app_context():
            n = db.get_db().execute("SELECT offense_no FROM violations WHERE id=?", (c.get_json()["id"],)).fetchone()[0]
        self.assertEqual(n, 2)

    def test_video_clip_is_stored_shown_and_deleted(self):
        admin = self.app.test_client()
        self.login(admin, "admin@example.com", "adminpass1")
        mp4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 200
        r = self.api(admin, type="speeding", plate="ABC1234", speed_kmh="30", image=JPEG, video=mp4,
                     detected_at="2026-11-10T10:00:00")
        vid = r.get_json()["id"]
        bad = self.api(admin, type="speeding", plate="XYZ9999", speed_kmh="30", image=JPEG,
                       video=b"not a video at all, just text", detected_at="2026-11-10T11:00:00")
        self.assertEqual(bad.status_code, 201)
        bad_id = bad.get_json()["id"]
        with self.app.app_context():
            self.assertTrue(db.get_db().execute("SELECT video_path FROM violations WHERE id=?", (vid,)).fetchone()[0])
            self.assertIsNone(db.get_db().execute("SELECT video_path FROM violations WHERE id=?", (bad_id,)).fetchone()[0])
        self.assertEqual(admin.get(f"/admin/clip/{vid}").status_code, 200)
        self.assertEqual(admin.get(f"/admin/clip/{bad_id}").status_code, 404)
        page = admin.get(f"/admin/violations/{vid}").data
        self.assertIn(b"<video", page)
        self.assertIn(b'data-zoom="/admin/evidence/', page)   # photo can be zoomed
        self.assertIn(b'id="zv"', page)
        self.assertEqual(len([f for f in os.listdir(self.tmp.name) if f.endswith(".mp4")]), 1)
        self.post(admin, f"/admin/violations/{vid}/delete")
        self.assertEqual([f for f in os.listdir(self.tmp.name) if f.endswith(".mp4")], [])

    def test_sound_clip_is_stored_shown_and_deleted(self):
        admin = self.app.test_client()
        self.login(admin, "admin@example.com", "adminpass1")
        wav = b"RIFF" + b"\x00" * 4 + b"WAVEfmt " + b"\x00" * 60
        r = self.api(admin, type="honking", plate="ABC1234", db_level="95", image=JPEG, audio=wav,
                     detected_at="2026-11-10T10:00:00")
        vid = r.get_json()["id"]
        bad = self.api(admin, type="speeding", plate="XYZ9999", speed_kmh="30", image=JPEG,
                       audio=b"definitely not a sound file, only text " * 3, detected_at="2026-11-10T11:00:00")
        bad_id = bad.get_json()["id"]
        self.assertEqual(admin.get(f"/admin/sound/{vid}").status_code, 200)
        self.assertEqual(admin.get(f"/admin/sound/{bad_id}").status_code, 404)
        self.assertIn(b"<audio", admin.get(f"/admin/violations/{vid}").data)
        self.assertNotIn(b"<audio", admin.get(f"/admin/violations/{bad_id}").data)
        self.assertEqual(len([f for f in os.listdir(self.tmp.name) if f.endswith(".wav")]), 1)
        self.post(admin, f"/admin/violations/{vid}/delete")
        self.assertEqual([f for f in os.listdir(self.tmp.name) if f.endswith(".wav")], [])

    def test_admin_can_delete_violations(self):
        admin = self.app.test_client()
        self.login(admin, "admin@example.com", "adminpass1")
        driver = self.app.test_client()
        self.signup(driver)
        for n, plate in enumerate(("ABC1234", "ABC1234", "XYZ9999")):
            self.api(admin, type="speeding", plate=plate, speed_kmh="30", speed_limit="10",
                     detected_at=f"2026-11-10T10:{n * 10:02d}:00", image=JPEG,
                     record_id=os.urandom(4).hex())
        with self.app.app_context():
            ids = [r["id"] for r in db.get_db().execute("SELECT id FROM violations ORDER BY id")]
        self.assertEqual(len(ids), 3)
        page = admin.get("/admin/violations?type=speeding")
        self.assertIn(b"Type DELETE to Confirm", page.data)
        self.assertIn(b"Delete Violation", admin.get(f"/admin/violations/{ids[0]}").data)
        files_before = [f for f in os.listdir(self.tmp.name) if f.endswith(".jpg")]
        r = self.post(admin, f"/admin/violations/{ids[0]}/delete")
        self.assertEqual(r.status_code, 302)
        with self.app.app_context():
            self.assertEqual(db.get_db().execute("SELECT COUNT(*) FROM violations").fetchone()[0], 2)
        self.assertLess(len([f for f in os.listdir(self.tmp.name) if f.endswith(".jpg")]), len(files_before))
        # no confirmation word: nothing happens
        self.post(admin, "/admin/violations/delete-matching", {"confirm": "yes"})
        with self.app.app_context():
            self.assertEqual(db.get_db().execute("SELECT COUNT(*) FROM violations").fetchone()[0], 2)
        # only the ones matching the filter
        self.post(admin, "/admin/violations/delete-matching", {"confirm": "DELETE", "q": "XYZ9999"})
        with self.app.app_context():
            left = [r["plate"] for r in db.get_db().execute("SELECT plate FROM violations")]
        self.assertEqual(left, ["ABC1234"])
        self.post(admin, "/admin/violations/delete-matching", {"confirm": "DELETE"})
        with self.app.app_context():
            self.assertEqual(db.get_db().execute("SELECT COUNT(*) FROM violations").fetchone()[0], 0)
        # drivers cannot delete
        self.assertEqual(self.post(driver, "/admin/violations/delete-matching", {"confirm": "DELETE"}).status_code, 403)

    def test_password_reset_with_sms_code(self):
        from unittest import mock
        self.assertEqual(self.signup(self.app.test_client()).status_code, 302)
        c = self.app.test_client()
        with mock.patch("roadsense.auth.sms.send_code") as send:
            self.assertEqual(self.post(c, "/forgot", {"email": "juan@example.com"}).status_code, 302)
        code = send.call_args[0][1]
        self.assertEqual(len(code), 6)
        self.assertEqual(send.call_args[0][0], "09171234567")
        new = {"password": "newpass123", "confirm": "newpass123"}
        self.assertEqual(self.post(c, "/reset", dict(new, code="bad")).status_code, 400)
        self.assertEqual(self.post(c, "/reset", dict(new, code=code)).status_code, 302)
        self.assertEqual(self.login(self.app.test_client(), "juan@example.com", "password1").status_code, 401)
        self.assertEqual(self.login(self.app.test_client(), "juan@example.com", "newpass123").status_code, 302)
        # the code works once
        self.assertEqual(self.post(self.app.test_client(), "/reset", dict(new, code=code)).status_code, 400)

    def test_reset_code_is_locked_after_wrong_tries_and_expires(self):
        from unittest import mock
        self.signup(self.app.test_client())
        c = self.app.test_client()
        with mock.patch("roadsense.auth.sms.send_code") as send:
            self.post(c, "/forgot", {"email": "juan@example.com"})
        code = send.call_args[0][1]
        wrong = "000000" if code != "000000" else "111111"
        new = {"password": "newpass123", "confirm": "newpass123"}
        for _ in range(5):
            self.assertEqual(self.post(c, "/reset", dict(new, code=wrong)).status_code, 400)
        # locked: even the right code is refused now
        self.assertEqual(self.post(c, "/reset", dict(new, code=code)).status_code, 400)

        # a new code, then let it expire
        with mock.patch("roadsense.auth.sms.send_code") as send, mock.patch("roadsense.auth.RESEND_SECONDS", 0):
            self.post(c, "/forgot", {"email": "juan@example.com"})
        code = send.call_args[0][1]
        with self.app.app_context():
            conn = db.get_db()
            conn.execute("UPDATE password_resets SET expires_at = 0")
            conn.commit()
        self.assertEqual(self.post(c, "/reset", dict(new, code=code)).status_code, 400)

    def test_forgot_password_does_not_reveal_accounts(self):
        from unittest import mock
        self.signup(self.app.test_client())
        c = self.app.test_client()
        with mock.patch("roadsense.auth.sms.send_code") as send:
            r_unknown = self.post(c, "/forgot", {"email": "nobody@example.com"})
            r_known = self.post(c, "/forgot", {"email": "juan@example.com"})
        self.assertEqual(r_unknown.status_code, r_known.status_code)
        self.assertEqual(r_unknown.location, r_known.location)
        self.assertEqual(send.call_count, 1)          # only the real account gets a text

    def test_csrf_required(self):
        c = self.app.test_client()
        self.assertEqual(c.post("/login", data={"email": "a", "password": "b"}).status_code, 400)

    def test_login_lockout(self):
        c = self.app.test_client()
        for _ in range(5):
            self.assertEqual(self.login(c, "admin@example.com", "bad-password").status_code, 401)
        self.assertEqual(self.login(c, "admin@example.com", "adminpass1").status_code, 429)

    def test_ingest_validation(self):
        c = self.app.test_client()
        self.assertEqual(self.api(c, type="flying").status_code, 400)
        self.assertEqual(self.api(c, type="speeding").status_code, 400)  # needs speed
        self.assertEqual(self.api(c, type="speeding", speed_kmh="abc").status_code, 400)
        self.assertEqual(self.api(c, type="speeding", speed_kmh="500").status_code, 400)
        self.assertEqual(self.api(c, type="speeding", speed_kmh="15", detected_at="yesterday").status_code, 400)
        self.assertEqual(self.api(c, type="speeding", speed_kmh="15", image=b"not an image").status_code, 400)
        ok = self.api(c, type="speeding", speed_kmh="15.5", plate="xyz 999", image=JPEG,
                      detected_at="2026-11-05T10:00:00+08:00")
        self.assertEqual(ok.status_code, 201)
        body = ok.get_json()
        self.assertFalse(body["registered"])
        self.assertEqual(body["sms"], "not_registered")
        self.assertTrue(body["record_id"].startswith("RS-20261105-"))

    def test_full_flow_verify_offenses_sms_appeal(self):
        driver = self.app.test_client()
        self.signup(driver)
        api = self.app.test_client()

        # Plate is unverified, so the first violation is not linked to the driver.
        r = self.api(api, type="speeding", speed_kmh="14", plate="ABC1234", image=JPEG,
                     detected_at="2026-11-05T09:00:00+08:00")
        self.assertFalse(r.get_json()["registered"])
        first_id = r.get_json()["id"]

        admin = self.app.test_client()
        self.login(admin, "admin@example.com", "adminpass1")
        with self.app.app_context():
            vid = db.get_db().execute("SELECT id FROM vehicles WHERE plate='ABC1234'").fetchone()["id"]
        self.assertEqual(self.post(admin, f"/admin/vehicles/{vid}/verify").status_code, 302)

        # Verification links the earlier violation and numbers it offense 1.
        with self.app.app_context():
            row = db.get_db().execute("SELECT user_id, offense_no FROM violations WHERE id=?", (first_id,)).fetchone()
            self.assertIsNotNone(row["user_id"])
            self.assertEqual(row["offense_no"], 1)

        # Second violation: linked, offense 2, SMS written to the log (default mode is log).
        r = self.api(api, type="honking", db_level="92", plate="ABC 1234", image=JPEG,
                     detected_at="2026-11-05T09:10:00+08:00")
        body = r.get_json()
        self.assertTrue(body["registered"])
        self.assertEqual(body["offense_no"], 2)
        self.assertEqual(body["sms"], "awaiting_review")     # a horn is held until an administrator confirms it
        second_id = body["id"]
        with self.app.app_context():
            self.assertEqual(db.get_db().execute("SELECT COUNT(*) FROM sms_log").fetchone()[0], 0)
        self.assertIn(b"Confirm Horn", admin.get(f"/admin/violations/{second_id}").data)
        self.post(admin, f"/admin/violations/{second_id}/confirm-horn")
        with self.app.app_context():
            log = db.get_db().execute("SELECT phone, message FROM sms_log").fetchall()
            self.assertEqual(len(log), 1)
            self.assertEqual(log[0]["phone"], "09171234567")
            self.assertIn("Offense #2", log[0]["message"])

        # Same event repeated within 30 seconds is not stored twice.
        dup = self.api(api, type="honking", db_level="92", plate="ABC1234",
                       detected_at="2026-11-05T09:10:10+08:00")
        self.assertTrue(dup.get_json()["duplicate"])

        # Driver sees own violations and photo; admin sees them too.
        self.assertEqual(driver.get(f"/me/violations/{second_id}").status_code, 200)
        self.assertEqual(driver.get(f"/me/evidence/{second_id}").status_code, 200)
        self.assertEqual(admin.get(f"/admin/evidence/{second_id}").status_code, 200)

        # Another driver cannot open it.
        other = self.app.test_client()
        self.signup(other, email="maria@example.com", plate="")
        self.assertEqual(other.get(f"/me/violations/{second_id}").status_code, 404)
        self.assertEqual(other.get(f"/me/evidence/{second_id}").status_code, 404)

        # Admin cannot close a violation as resolved without an appeal (dismissing a false detection is allowed any time).
        r = self.post(admin, f"/admin/violations/{second_id}/decision", {"decision": "resolved"})
        self.assertEqual(r.status_code, 302)
        with self.app.app_context():
            self.assertEqual(db.get_db().execute("SELECT status FROM violations WHERE id=?", (second_id,)).fetchone()[0], "flagged")

        # Driver appeals; the other driver can't appeal someone else's record.
        self.assertEqual(self.post(other, f"/me/violations/{second_id}/appeal",
                                   {"kind": "dispute", "message": "not mine at all really"}).status_code, 404)
        self.post(driver, f"/me/violations/{second_id}/appeal", {"kind": "dispute", "message": "I was not honking, it was a bus."})
        with self.app.app_context():
            self.assertEqual(db.get_db().execute("SELECT status FROM violations WHERE id=?", (second_id,)).fetchone()[0], "under_review")

        # Admin dismisses; the driver's offense count drops.
        self.post(admin, f"/admin/violations/{second_id}/decision", {"decision": "dismissed", "note": "Bus horn"})
        with self.app.app_context():
            conn = db.get_db()
            self.assertEqual(conn.execute("SELECT status, offense_no FROM violations WHERE id=?", (second_id,)).fetchone()[1], None)
            self.assertEqual(conn.execute("SELECT status FROM appeals WHERE violation_id=?", (second_id,)).fetchone()[0], "reviewed")

        # Pages render for both roles.
        for url in ("/admin/", "/admin/violations", f"/admin/violations/{second_id}", "/admin/live",
                    "/admin/reports", "/admin/users", "/admin/vehicles", "/admin/settings",
                    "/admin/violations?type=honking&status=resolved&q=ABC&page=2"):
            self.assertEqual(admin.get(url).status_code, 200, url)
        for url in ("/me/", "/me/violations", "/me/vehicles", "/me/profile", f"/me/violations/{first_id}"):
            self.assertEqual(driver.get(url).status_code, 200, url)
        csv = admin.get("/admin/reports.csv?date_from=2026-11-01&date_to=2026-11-30")
        self.assertEqual(csv.status_code, 200)
        self.assertIn("ABC1234", csv.get_data(as_text=True))

    def test_vehicle_kind_is_stored_and_shown(self):
        c = self.app.test_client()
        r = self.api(c, type="speeding", speed_kmh="22", vehicle_class="Motorcycle", detected_at="2026-11-05T10:00:00+08:00")
        self.assertEqual(r.status_code, 201)
        r = self.api(c, type="speeding", speed_kmh="23", vehicle_class="person", detected_at="2026-11-05T11:00:00+08:00")
        self.assertEqual(r.status_code, 201)           # an unknown kind is ignored, not an error
        with self.app.app_context():
            rows = db.get_db().execute("SELECT vehicle_class FROM violations ORDER BY id").fetchall()
        self.assertEqual([r["vehicle_class"] for r in rows], ["motorcycle", None])

    def test_plates_are_shown_with_a_space_for_cars_only(self):
        from roadsense.utils import format_plate
        self.assertEqual(format_plate("JAC7183"), "JAC 7183")
        self.assertEqual(format_plate("ABC123"), "ABC 123")
        self.assertEqual(format_plate("856KCY"), "856KCY")        # motorcycle and tricycle plates
        self.assertEqual(format_plate("1234AB"), "1234AB")
        self.assertEqual(format_plate("AB12345"), "AB12345")
        self.assertEqual(format_plate("1201401686"), "1201-401686")
        self.assertEqual(format_plate(None), "")

    # ---- SMS delivery and retry ----
    def live_driver(self):
        """A verified vehicle with an owner who has a phone, SMS in live mode with a key."""
        with self.app.app_context():
            conn = db.get_db()
            cur = conn.execute("INSERT INTO users(full_name,email,phone,password_hash,role,created_at) "
                               "VALUES ('Dana','d@example.com','09171234567','x','user',?)", (utils.now_str(),))
            conn.execute("INSERT INTO vehicles(user_id,plate,vehicle_type,verified,created_at) "
                         "VALUES (?, 'ABC1234', 'car', 1, ?)", (cur.lastrowid, utils.now_str()))
            conn.commit()
            db.set_setting("sms_mode", "live")
            db.set_setting("semaphore_api_key", "key")

    def fake_gateway(self, outcome):
        """Replace the network call: outcome is 'ok', 'offline', 'busy' or 'rejected'."""
        from urllib.error import HTTPError, URLError
        from roadsense import sms

        class Resp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return b"[]"

        def fake(req, timeout=10):
            self.calls = getattr(self, "calls", 0) + 1
            if outcome == "offline":
                raise URLError("no internet")
            if outcome == "busy":
                raise HTTPError("u", 503, "busy", {}, None)
            if outcome == "rejected":
                raise HTTPError("u", 401, "bad key", {}, None)
            return Resp()
        sms.urlopen = fake

    def sms_state(self):
        with self.app.app_context():
            row = db.get_db().execute("SELECT status, attempts FROM sms_log").fetchone()
            vstat = db.get_db().execute("SELECT sms_status FROM violations").fetchone()[0]
            return row["status"], row["attempts"], vstat

    def test_sms_is_queued_when_offline_and_sent_when_back(self):
        from roadsense import sms
        original = sms.urlopen
        self.addCleanup(setattr, sms, "urlopen", original)
        self.live_driver()
        self.fake_gateway("offline")
        c = self.app.test_client()
        r = self.api(c, type="speeding", speed_kmh="22", plate="ABC1234", detected_at="2026-11-05T10:00:00+08:00")
        self.assertEqual(r.get_json()["sms"], "queued")
        self.assertEqual(self.sms_state(), ("queued", 1, "queued"))
        with self.app.app_context():
            self.assertEqual(sms.retry_pending(), 0)          # still offline
        self.assertEqual(self.sms_state()[0], "queued")
        self.assertEqual(self.sms_state()[1], 2)
        self.fake_gateway("ok")
        with self.app.app_context():
            self.assertEqual(sms.retry_pending(), 1)
        self.assertEqual(self.sms_state(), ("sent", 3, "sent"))

    def test_a_dead_connection_costs_one_attempt_not_one_per_message(self):
        from roadsense import sms
        original = sms.urlopen
        self.addCleanup(setattr, sms, "urlopen", original)
        self.live_driver()
        self.fake_gateway("offline")
        c = self.app.test_client()
        for i in range(3):
            self.api(c, type="speeding", speed_kmh="22", plate="ABC1234",
                     detected_at=f"2026-11-05T1{i}:00:00+08:00")
        self.calls = 0
        with self.app.app_context():
            sms.retry_pending()
        self.assertEqual(self.calls, 1)

    def test_a_rejected_text_is_not_retried(self):
        from roadsense import sms
        original = sms.urlopen
        self.addCleanup(setattr, sms, "urlopen", original)
        self.live_driver()
        self.fake_gateway("rejected")
        r = self.api(self.app.test_client(), type="speeding", speed_kmh="22", plate="ABC1234",
                     detected_at="2026-11-05T10:00:00+08:00")
        self.assertEqual(r.get_json()["sms"], "failed")
        self.calls = 0
        with self.app.app_context():
            sms.retry_pending()
        self.assertEqual(self.calls, 0)

    def test_gateway_trouble_is_queued_and_gives_up_eventually(self):
        from roadsense import sms
        original = sms.urlopen
        self.addCleanup(setattr, sms, "urlopen", original)
        self.live_driver()
        self.fake_gateway("busy")
        r = self.api(self.app.test_client(), type="speeding", speed_kmh="22", plate="ABC1234",
                     detected_at="2026-11-05T10:00:00+08:00")
        self.assertEqual(r.get_json()["sms"], "queued")
        with self.app.app_context():
            db.get_db().execute("UPDATE sms_log SET attempts = ?", (sms.MAX_ATTEMPTS - 1,))
            db.get_db().commit()
            sms.retry_pending()
        self.assertEqual(self.sms_state()[0], "failed")
        self.assertIn("Gave up", self.detail())

    def detail(self):
        with self.app.app_context():
            return db.get_db().execute("SELECT detail FROM sms_log").fetchone()[0]

    def test_admin_can_resend_a_queued_text(self):
        from roadsense import sms
        original = sms.urlopen
        self.addCleanup(setattr, sms, "urlopen", original)
        self.live_driver()
        self.fake_gateway("offline")
        self.api(self.app.test_client(), type="speeding", speed_kmh="22", plate="ABC1234",
                 detected_at="2026-11-05T10:00:00+08:00")
        self.fake_gateway("ok")
        c = self.app.test_client()
        self.login(c, "admin@example.com", "adminpass1")
        page = c.get("/admin/violations/1").get_data(as_text=True)
        self.assertIn("Resend Text", page)
        self.post(c, "/admin/violations/1/resend-sms", {})
        self.assertEqual(self.sms_state()[0], "sent")

    def test_settings_validation(self):
        admin = self.app.test_client()
        self.login(admin, "admin@example.com", "adminpass1")
        base = dict(speed_limit="10", honk_db="85", honk_min_seconds="1", sms_mode="log",
                    semaphore_sender="", stream_url="")
        self.post(admin, "/admin/settings", dict(base, speed_limit="9999"))
        self.post(admin, "/admin/settings", dict(base, stream_url="javascript:alert(1)"))
        with self.app.app_context():
            self.assertEqual(db.get_setting("speed_limit"), "10")
            self.assertEqual(db.get_setting("stream_url"), "")
        self.post(admin, "/admin/settings", dict(base, speed_limit="12", allow_direct_review="on"))
        with self.app.app_context():
            self.assertEqual(db.get_setting("speed_limit"), "12")
            self.assertEqual(db.get_setting("allow_direct_review"), "1")

    def test_escaping(self):
        driver = self.app.test_client()
        self.signup(driver, full_name="<script>alert(1)</script>")
        html = driver.get("/me/").get_data(as_text=True)
        self.assertNotIn("<script>alert(1)</script>", html)

    def test_online_needs_camera_microphone_and_sms_together(self):
        admin = self.app.test_client()
        self.login(admin, "admin@example.com", "adminpass1")

        def pill():
            html = admin.get("/admin/").get_data(as_text=True)
            return "Online" if 'aria-label="Online.' in html else "Offline"

        def beat(info):
            r = self.app.test_client().post("/api/v1/heartbeat", json={"info": info}, headers={"X-API-Key": self.key})
            self.assertEqual(r.status_code, 200)

        with self.app.app_context():
            db.set_setting("sms_mode", "live"); db.set_setting("semaphore_api_key", "k")
        beat("12 fps, 0 sent, mic on")
        self.assertEqual(pill(), "Online")                       # all three active
        beat("12 fps, 0 sent, mic off")
        self.assertEqual(pill(), "Offline")                      # microphone missing
        beat("12 fps, 0 sent")
        self.assertEqual(pill(), "Offline")                      # an old detector cannot confirm the microphone
        beat("12 fps, 0 sent, mic on")
        with self.app.app_context():
            db.set_setting("sms_mode", "log")
        self.assertEqual(pill(), "Offline")                      # SMS not live
        with self.app.app_context():
            db.set_setting("sms_mode", "live")
            db.set_setting("heartbeat_at", "2000-01-01 00:00:00")
        self.assertEqual(pill(), "Offline")                      # camera went quiet
        self.assertIn("microphone", admin.get("/admin/").get_data(as_text=True))

    # ---- Live feed: camera and microphone status, the stream, the record pills ----
    def test_live_status_says_where_the_camera_and_microphone_stand(self):
        admin = self.app.test_client()
        self.login(admin, "admin@example.com", "adminpass1")

        def beat(camera, mic, info="12 fps, 0 sent"):
            r = self.app.test_client().post("/api/v1/heartbeat", json={"info": info, "camera": camera, "mic": mic},
                                            headers={"X-API-Key": self.key})
            self.assertEqual(r.status_code, 200)
            return admin.get("/admin/live/status").get_json()

        st = beat("offline", "offline")
        self.assertEqual(st["sentence"], "Camera and microphone reconnecting")
        self.assertEqual(st["level"], "bad")
        st = beat("online", "offline")
        self.assertEqual(st["sentence"], "Camera connected, microphone reconnecting")
        self.assertEqual(st["level"], "warn")
        st = beat("offline", "online")
        self.assertEqual(st["sentence"], "Camera reconnecting, microphone connected")
        self.assertEqual(st["level"], "warn")
        st = beat("online", "online")
        self.assertEqual(st["sentence"], "Camera and microphone connected")
        self.assertEqual((st["level"], st["details"]), ("ok", "12 fps \u00b7 No violations sent yet"))
        st = beat("online", "off")
        self.assertEqual(st["sentence"], "Camera connected, microphone off")
        html = admin.get("/admin/live").get_data(as_text=True)
        self.assertIn("Camera connected, microphone off", html)
        self.assertIn("status devstat ok", html)
        with self.app.app_context():
            db.set_setting("heartbeat_at", "2000-01-01 00:00:00")
        st = admin.get("/admin/live/status").get_json()
        self.assertFalse(st["running"])
        self.assertEqual(st["sentence"], "Detector not running")
        # a camera reported offline is not "in use" for the Online pill either
        with self.app.app_context():
            db.set_setting("sms_mode", "live"); db.set_setting("semaphore_api_key", "k")
        beat("offline", "online")
        self.assertIn('aria-label="Offline.', admin.get("/admin/").get_data(as_text=True))
        beat("online", "online")
        self.assertIn('aria-label="Online.', admin.get("/admin/").get_data(as_text=True))
        # the Online/Offline pill changes by itself (status.js asks this every 5 s): the check says the same as the page
        st = beat("offline", "online")
        self.assertIs(st["online"], False)
        self.assertIn("Camera reconnecting", st["online_detail"])
        self.assertIn("Not ready: camera.", st["online_detail"])
        st = beat("online", "online")
        self.assertIs(st["online"], True)
        self.assertEqual(st["online_detail"], "Camera connected. Microphone connected. Texts on. Email in test mode.")
        for page in ("/admin/", "/admin/live"):
            html = admin.get(page).get_data(as_text=True)
            self.assertIn('id="sysstat"', html)
            self.assertIn('data-status="/admin/live/status"', html)
            self.assertIn('title="' + st["online_detail"] + '"', html)
            self.assertIn("status.js", html)
        # unknown values from a detector are ignored
        beat("broken", "<script>")
        with self.app.app_context():
            self.assertEqual((db.get_setting("heartbeat_camera"), db.get_setting("heartbeat_mic")), ("", ""))

    def test_live_feed_page(self):
        admin = self.app.test_client()
        self.login(admin, "admin@example.com", "adminpass1")
        with self.app.app_context():
            db.set_setting("stream_url", "http://localhost:5001/video_feed")     # the older form still works
        html = admin.get("/admin/live").get_data(as_text=True)
        self.assertIn("<title>Live Feed | RoadSense</title>", html)
        self.assertIn("<h1>Live Feed</h1>", html)
        self.assertNotIn("Camera and microphone.", html)                  # no sentence under the title, as Apple
        self.assertNotIn("Live camera", html)
        self.assertNotIn("Detector says", html)
        # through the website, so it plays online too (Tailscale Funnel), not from the detector's own address
        self.assertIn('data-hls="/admin/live/stream/live/live.m3u8"', html)
        self.assertIn('data-mjpeg="/admin/live/stream/video_feed"', html)
        self.assertIn('data-hls-online="/admin/live/stream/live/online/live.m3u8"', html)   # (the lighter copy)
        self.assertNotIn("localhost:5001", html.split('id="live-stage"')[1].split(">")[0])
        self.assertIn("data-live", html)
        with self.app.app_context():
            db.set_setting("stream_url", "http://localhost:5001")
        html = admin.get("/admin/live").get_data(as_text=True)
        self.assertIn('data-hls="/admin/live/stream/live/live.m3u8"', html)
        self.assertEqual(self.app.test_client().get("/admin/live/status").status_code, 302)   # admins only

    def test_the_live_feed_goes_through_the_website(self):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        class Detector(BaseHTTPRequestHandler):
            def do_GET(self):
                files = {"/live/live.m3u8": (b"#EXTM3U\n#EXTINF:1.0,\nseg_7.ts\n", "application/vnd.apple.mpegurl"),
                         "/live/seg_7.ts": (b"\x47" * 188 * 3, "video/mp2t"),
                         "/live/online/live.m3u8": (b"#EXTM3U\n#EXTINF:2.0,\nseg_8.ts\n", "application/vnd.apple.mpegurl"),
                         "/live/online/seg_8.ts": (b"\x47" * 188, "video/mp2t"),
                         "/video_feed": (b"--frame\r\nContent-Type: image/jpeg\r\n\r\n\xff\xd8\xff\xd9\r\n",
                                         "multipart/x-mixed-replace; boundary=frame")}
                if self.path not in files:
                    self.send_error(404)
                    return
                body, ctype = files[self.path]
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Detector)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with self.app.app_context():
                db.set_setting("stream_url", f"http://127.0.0.1:{srv.server_address[1]}")
            self.assertEqual(self.app.test_client().get("/admin/live/stream/live/live.m3u8").status_code, 302)  # signed in only
            admin = self.app.test_client()
            self.login(admin, "admin@example.com", "adminpass1")
            r = admin.get("/admin/live/stream/live/live.m3u8")
            self.assertEqual(r.status_code, 200)
            self.assertIn(b"seg_7.ts", r.get_data())
            self.assertIn("no-cache", r.headers["Cache-Control"])
            r = admin.get("/admin/live/stream/live/seg_7.ts")            # (the playlist's pieces, relative to it)
            self.assertEqual(r.get_data(), b"\x47" * 188 * 3)
            self.assertEqual(r.content_type, "video/mp2t")
            r = admin.get("/admin/live/stream/live/online/live.m3u8")      # the lighter copy, for online viewers
            self.assertIn(b"seg_8.ts", r.get_data())
            self.assertEqual(admin.get("/admin/live/stream/live/online/seg_8.ts").get_data(), b"\x47" * 188)
            r = admin.get("/admin/live/stream/video_feed")
            self.assertTrue(r.content_type.startswith("multipart/x-mixed-replace"))
            self.assertIn(b"\xff\xd8", r.get_data())
            # only the feed's own files: nothing else of the detector, and nowhere else
            for bad in ("live/../secret", "live/x.json", "status", "live/sub/seg_7.ts", "live/online/../seg_7.ts",
                        "live/online/online/seg_8.ts"):
                self.assertEqual(admin.get("/admin/live/stream/" + bad).status_code, 404, bad)
            self.assertEqual(admin.get("/admin/live/stream/live/gone.ts").status_code, 404)
        finally:
            srv.shutdown()
        with self.app.app_context():
            db.set_setting("stream_url", "http://127.0.0.1:9")          # the detector is not running
        self.assertEqual(admin.get("/admin/live/stream/live/live.m3u8").status_code, 502)

    def test_record_pills_have_no_arrow(self):
        c = self.app.test_client()
        c.post("/api/v1/violations", data={"type": "speeding", "speed_kmh": "20", "detected_at": "2026-11-20T10:00:00"},
               headers={"X-API-Key": self.key})
        admin = self.app.test_client()
        self.login(admin, "admin@example.com", "adminpass1")
        html = admin.get("/admin/violations").get_data(as_text=True)
        self.assertIn('class="rec"', html)
        self.assertNotIn("rec-go", html)

    # ---- Sign in with Google (Google itself is replaced by a fake: no network) ----
    def google_on(self):
        with self.app.app_context():
            db.set_setting("google_client_id", "cid.apps.googleusercontent.com")
            db.set_setting("google_client_secret", "shh")

    def google_login(self, client, email="new@example.com", sub="sub-1", verified=True, **over):
        """Walk the whole flow with a fake token endpoint. Returns the callback response."""
        import base64
        import json
        import time
        from unittest import mock
        from roadsense import google
        start = client.get("/auth/google")
        self.assertEqual(start.status_code, 302)
        self.assertIn("accounts.google.com", start.headers["Location"])
        with client.session_transaction() as s:
            state, nonce = s["g_state"], s["g_nonce"]
        claims = {"iss": "https://accounts.google.com", "aud": "cid.apps.googleusercontent.com", "sub": sub,
                  "email": email, "email_verified": verified, "name": "Gina Google", "nonce": nonce,
                  "exp": time.time() + 3600}
        state_sent = over.pop("state", state)
        claims.update(over)
        enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
        token = enc({"alg": "RS256"}) + "." + enc(claims) + ".sig"
        with mock.patch.object(google, "_post_token", return_value={"id_token": token}):
            return client.get("/auth/google/callback?code=abc&state=" + state_sent)

    def test_the_app_opens_like_an_app_launching_after_logging_in(self):
        launch = '<html lang="en" data-launch'                         # (then the section's colour: app.html)
        c = self.app.test_client()
        bad = self.post(c, "/login", {"email": "admin@example.com", "password": "wrong-password"})
        self.assertNotEqual(bad.status_code, 302)                      # a failed login launches nothing
        ok = self.post(c, "/login", {"email": "admin@example.com", "password": "adminpass1"})
        self.assertEqual(ok.status_code, 302)
        self.assertIn(launch, c.get(ok.headers["Location"]).get_data(as_text=True))
        self.assertNotIn(launch, c.get("/admin/").get_data(as_text=True))       # only the first page after it
        # Google: a new driver finishing sign-up, and the same driver coming back
        self.google_on()
        g = self.app.test_client()
        self.google_login(g)
        done = self.post(g, "/signup/google", {"full_name": "Gina Google", "phone": "0917 123 4567",
                                               "plate": "GGG 123", "vehicle_type": "car"})
        self.assertIn(launch, g.get(done.headers["Location"]).get_data(as_text=True))
        again = self.app.test_client()
        r = self.google_login(again)
        self.assertEqual(r.status_code, 302)
        self.assertIn(launch, again.get(r.headers["Location"]).get_data(as_text=True))

    def test_each_section_has_its_colour_and_a_violation_its_photo(self):
        c = self.app.test_client()
        self.post(c, "/login", {"email": "admin@example.com", "password": "adminpass1"})
        c.get("/admin/")                                               # (past the first page's launch)
        page = lambda url: c.get(url).get_data(as_text=True)
        self.assertIn('data-tint="green"', page("/admin/live"))
        self.assertIn('data-tint="purple"', page("/admin/reports"))
        self.assertIn('data-tint="orange"', page("/admin/violations"))
        self.assertIn('class="amb-off"', page("/admin/reports"))      # plain: nothing moving behind it
        dash = page("/admin/")                                         # the Dashboard says how things stand
        self.assertTrue('data-tint="blue"' in dash or 'data-tint="orange"' in dash)

    def test_google_is_off_until_it_is_set_up(self):
        c = self.app.test_client()
        self.assertNotIn("Continue with Google", c.get("/login").get_data(as_text=True))
        self.assertEqual(c.get("/auth/google").status_code, 302)
        self.assertTrue(c.get("/auth/google").headers["Location"].endswith("/login"))
        self.google_on()
        self.assertIn("Continue with Google", self.app.test_client().get("/login").get_data(as_text=True))
        self.assertIn("Continue with Google", self.app.test_client().get("/signup").get_data(as_text=True))

    def test_google_new_driver_adds_a_phone_number_then_is_in(self):
        self.google_on()
        c = self.app.test_client()
        r = self.google_login(c)
        self.assertTrue(r.headers["Location"].endswith("/signup/google"))
        self.assertEqual(c.get("/me/").status_code, 302)                   # not logged in yet
        self.assertIn("new@example.com", c.get("/signup/google").get_data(as_text=True))
        bad = self.post(c, "/signup/google", {"full_name": "Gina Google", "phone": "123"})
        self.assertEqual(bad.status_code, 400)
        ok = self.post(c, "/signup/google", {"full_name": "Gina Google", "phone": "0917 123 4567",
                                             "plate": "GGG 123", "vehicle_type": "car"})
        self.assertEqual(ok.status_code, 302)
        self.assertEqual(c.get("/me/").status_code, 200)
        with self.app.app_context():
            u = db.get_db().execute("SELECT * FROM users WHERE email = 'new@example.com'").fetchone()
            self.assertEqual((u["role"], u["google_sub"]), ("user", "sub-1"))
            self.assertEqual(db.get_db().execute("SELECT verified FROM vehicles WHERE user_id = ?", (u["id"],)).fetchone()[0], 0)

    def test_google_is_for_drivers_only_administrators_log_in_by_password(self):
        self.google_on()
        # the administrator is refused through Google, whatever Google account is used, and nothing is linked
        c = self.app.test_client()
        r = self.google_login(c, email="Admin@Example.com", sub="adm-1")
        self.assertTrue(r.headers["Location"].endswith("/login"))
        self.assertEqual(c.get("/admin/").status_code, 302)
        self.assertIn("email and password", c.get("/login").get_data(as_text=True))
        with self.app.app_context():
            self.assertIsNone(db.get_db().execute("SELECT google_sub FROM users WHERE role='admin'").fetchone()[0])
        # the password still works for the administrator
        c1 = self.app.test_client()
        self.login(c1, "admin@example.com", "adminpass1")
        self.assertEqual(c1.get("/admin/").status_code, 200)
        # an existing driver meets Google for the first time: the account's password is asked once
        d = self.app.test_client()
        self.signup(d, email="juan@example.com")
        d2 = self.app.test_client()
        r = self.google_login(d2, email="juan@example.com", sub="j-1")
        self.assertTrue(r.headers["Location"].endswith("/auth/google/link"))
        self.assertEqual(d2.get("/me/").status_code, 302)                       # not in yet
        self.assertIn("juan@example.com", d2.get("/auth/google/link").get_data(as_text=True))
        self.assertEqual(self.post(d2, "/auth/google/link", {"password": "wrong-pass"}).status_code, 401)
        self.assertEqual(d2.get("/me/").status_code, 302)
        with self.app.app_context():
            self.assertIsNone(db.get_db().execute("SELECT google_sub FROM users WHERE email='juan@example.com'").fetchone()[0])
        self.assertEqual(self.post(d2, "/auth/google/link", {"password": "password1"}).status_code, 302)
        self.assertEqual(d2.get("/me/").status_code, 200)
        with self.app.app_context():
            self.assertEqual(db.get_db().execute("SELECT google_sub FROM users WHERE email='juan@example.com'").fetchone()[0], "j-1")
        # from then on Google signs in straight away, and the password still works
        d4 = self.app.test_client()
        self.assertTrue(self.google_login(d4, email="juan@example.com", sub="j-1").headers["Location"].endswith("/me/"))
        self.assertEqual(self.login(self.app.test_client(), "juan@example.com", "password1").status_code, 302)
        # a different Google account with the same email is refused once linked
        d3 = self.app.test_client()
        self.assertTrue(self.google_login(d3, email="juan@example.com", sub="x-9").headers["Location"].endswith("/login"))
        self.assertEqual(d3.get("/me/").status_code, 302)
        # a brand new email can only ever become a driver
        c3 = self.app.test_client()
        self.google_login(c3, email="boss@example.com", sub="b-1")
        self.post(c3, "/signup/google", {"full_name": "Boss", "phone": "09171234567"})
        self.assertEqual(c3.get("/admin/").status_code, 403)

    def test_google_checks_state_nonce_audience_expiry_and_verified_email(self):
        self.google_on()
        for over in ({"state": "wrong"}, {"nonce": "other"}, {"aud": "someone-elses-app"}, {"exp": 1},
                     {"iss": "https://evil.example"}, {"verified": False}):
            c = self.app.test_client()
            r = self.google_login(c, **over)
            self.assertTrue(r.headers["Location"].endswith("/login"), over)
            self.assertEqual(c.get("/me/").status_code, 302, over)
            with c.session_transaction() as s:
                self.assertNotIn("google_new", s)
        c = self.app.test_client()                                          # a callback nobody asked for
        self.assertTrue(c.get("/auth/google/callback?code=x&state=y").headers["Location"].endswith("/login"))

    def test_google_refuses_a_deactivated_account(self):
        self.google_on()
        with self.app.app_context():
            conn = db.get_db()
            conn.execute("INSERT INTO users(full_name,email,password_hash,role,active,created_at) VALUES (?,?,?,?,0,?)",
                         ("Gone", "gone@example.com", generate_password_hash("x"), "user", utils.now_str()))
            conn.commit()
        c = self.app.test_client()
        self.assertTrue(self.google_login(c, email="gone@example.com").headers["Location"].endswith("/login"))
        self.assertEqual(c.get("/me/").status_code, 302)

    def test_google_settings_keep_the_secret_and_can_turn_it_off(self):
        admin = self.app.test_client()
        self.login(admin, "admin@example.com", "adminpass1")
        base = {"speed_limit": "10", "honk_db": "85", "honk_min_seconds": "1", "sms_mode": "log"}
        self.post(admin, "/admin/settings", dict(base, google_client_id="cid.apps.googleusercontent.com", google_client_secret="s1"))
        with self.app.app_context():
            self.assertEqual(db.get_setting("google_client_secret"), "s1")
        self.post(admin, "/admin/settings", dict(base, google_client_id="cid.apps.googleusercontent.com"))   # blank keeps it
        with self.app.app_context():
            self.assertEqual(db.get_setting("google_client_secret"), "s1")
        page = admin.get("/admin/settings").get_data(as_text=True)
        self.assertNotIn("s1</", page)
        self.assertIn("/auth/google/callback", page)
        self.post(admin, "/admin/settings", dict(base, google_client_id=""))
        with self.app.app_context():
            self.assertEqual(db.get_setting("google_client_secret"), "")

    def test_google_link_page_is_not_open_to_anyone_and_locks_after_wrong_passwords(self):
        self.google_on()
        self.signup(self.app.test_client(), email="juan@example.com")
        self.assertTrue(self.app.test_client().get("/auth/google/link").headers["Location"].endswith("/login"))
        c = self.app.test_client()
        self.google_login(c, email="juan@example.com", sub="j-1")
        for _ in range(5):
            self.assertEqual(self.post(c, "/auth/google/link", {"password": "nope-nope"}).status_code, 401)
        self.assertEqual(self.post(c, "/auth/google/link", {"password": "password1"}).status_code, 429)   # locked, even if right
        self.assertEqual(c.get("/me/").status_code, 302)

    def test_reset_code_goes_to_the_email_as_well_as_the_phone(self):
        from unittest import mock
        self.signup(self.app.test_client())
        c = self.app.test_client()
        with mock.patch("roadsense.auth.sms.send_code") as sms_send, mock.patch("roadsense.auth.mailer.send_code") as mail_send:
            self.assertEqual(self.post(c, "/forgot", {"email": "juan@example.com"}).status_code, 302)
            self.post(self.app.test_client(), "/forgot", {"email": "nobody@example.com"})
        self.assertEqual(sms_send.call_count, 1)
        self.assertEqual(mail_send.call_count, 1)                     # only the real account
        self.assertEqual(mail_send.call_args[0][0], "juan@example.com")
        self.assertEqual(mail_send.call_args[0][1], sms_send.call_args[0][1])      # the same code on both
        code = mail_send.call_args[0][1]
        new = {"password": "newpass123", "confirm": "newpass123"}
        self.assertEqual(self.post(c, "/reset", dict(new, code=code)).status_code, 302)   # the emailed code works

    def test_mailer_sends_through_gmail_and_reports_failures(self):
        import smtplib
        from unittest import mock
        from roadsense import mailer
        with self.app.app_context():
            self.assertEqual(mailer.send_code("a@b.com", "123456"), "skipped")          # not set up: nothing is sent
            db.set_setting("smtp_user", "school@gmail.com"); db.set_setting("smtp_password", "abcd efgh ijkl mnop")
            fake = mock.MagicMock()
            fake.__enter__.return_value = fake
            with mock.patch("roadsense.mailer.smtplib.SMTP", return_value=fake) as smtp:
                self.assertEqual(mailer.send_code("juan@example.com", "123456"), "sent")
            smtp.assert_called_once()
            self.assertEqual(smtp.call_args[0][:2], ("smtp.gmail.com", 587))
            fake.starttls.assert_called_once()
            fake.login.assert_called_once_with("school@gmail.com", "abcdefghijklmnop")   # spaces dropped
            msg = fake.send_message.call_args[0][0]
            self.assertEqual(msg["To"], "juan@example.com")
            self.assertIn("123456", msg.get_content())
            fake.send_message.side_effect = smtplib.SMTPAuthenticationError(535, b"bad")
            with mock.patch("roadsense.mailer.smtplib.SMTP", return_value=fake):
                self.assertEqual(mailer.send_code("juan@example.com", "123456"), "failed")
                status, detail = mailer.send_test("x@y.com")
            self.assertEqual(status, "failed")
            self.assertIn("Gmail refused", detail)
            with mock.patch("roadsense.mailer.smtplib.SMTP", side_effect=OSError("no internet")):
                self.assertEqual(mailer.send_code("juan@example.com", "123456"), "failed")   # never raises

    def test_email_settings_keep_the_password_and_send_a_test(self):
        from unittest import mock
        admin = self.app.test_client()
        self.login(admin, "admin@example.com", "adminpass1")
        base = {"speed_limit": "10", "honk_db": "85", "honk_min_seconds": "1", "sms_mode": "log"}
        self.post(admin, "/admin/settings", dict(base, smtp_user="School@Gmail.com", smtp_password="abcd efgh ijkl mnop"))
        with self.app.app_context():
            self.assertEqual((db.get_setting("smtp_user"), db.get_setting("smtp_password")), ("school@gmail.com", "abcdefghijklmnop"))
        self.post(admin, "/admin/settings", dict(base, smtp_user="school@gmail.com"))          # blank keeps it
        with self.app.app_context():
            self.assertEqual(db.get_setting("smtp_password"), "abcdefghijklmnop")
        page = admin.get("/admin/settings").get_data(as_text=True)
        self.assertNotIn("abcdefghijklmnop", page)
        self.assertIn("Gmail is set up", page)
        with mock.patch("roadsense.admin.mailer.send_test", return_value=("sent", "Sent")) as t:
            r = self.post(admin, "/admin/settings/test-email", {})
        self.assertEqual(t.call_args[0][0], "admin@example.com")
        self.assertEqual(r.status_code, 302)
        self.post(admin, "/admin/settings", dict(base, smtp_user="not an email"))               # refused, nothing changes
        with self.app.app_context():
            self.assertEqual(db.get_setting("smtp_user"), "school@gmail.com")
        self.post(admin, "/admin/settings", dict(base, smtp_user=""))                           # clearing turns it off
        with self.app.app_context():
            self.assertEqual(db.get_setting("smtp_password"), "")
        driver = self.app.test_client()
        self.signup(driver)
        self.assertEqual(self.post(driver, "/admin/settings/test-email", {}).status_code, 403)

    def test_admin_can_delete_a_driver_who_left_and_the_records_stay(self):
        driver = self.app.test_client()
        self.signup(driver)
        admin = self.app.test_client()
        self.login(admin, "admin@example.com", "adminpass1")
        api = self.app.test_client()
        with self.app.app_context():
            vid = db.get_db().execute("SELECT id FROM vehicles WHERE plate='ABC1234'").fetchone()["id"]
            uid = db.get_db().execute("SELECT id FROM users WHERE email='juan@example.com'").fetchone()["id"]
        self.post(admin, f"/admin/vehicles/{vid}/verify")
        ids = [self.api(api, type="speeding", speed_kmh="14", plate="ABC1234", image=JPEG,
                        detected_at=f"2026-11-05T09:0{i}:00+08:00").get_json()["id"] for i in range(2)]
        self.post(driver, f"/me/violations/{ids[0]}/appeal", {"kind": "dispute", "message": "Not my car, it was sold."})
        with self.app.app_context():
            conn = db.get_db()
            conn.execute("INSERT INTO sms_log(violation_id, phone, message, status, attempts, created_at) "
                         "VALUES (?, '09171234567', 'x', 'queued', 1, 'now')", (ids[1],))
            conn.commit()

        page = admin.get("/admin/users").get_data(as_text=True)
        self.assertIn(f"/admin/users/{uid}/delete", page)
        confirm = admin.get(f"/admin/users/{uid}/delete")
        self.assertEqual(confirm.status_code, 200)
        self.assertIn("ABC1234", confirm.get_data(as_text=True))
        # the driver cannot, and without the typed word nothing happens
        self.assertEqual(self.post(driver, f"/admin/users/{uid}/delete", {"confirm": "DELETE"}).status_code, 403)
        self.post(admin, f"/admin/users/{uid}/delete", {"confirm": "delete"})
        with self.app.app_context():
            self.assertIsNotNone(db.get_db().execute("SELECT 1 FROM users WHERE id=?", (uid,)).fetchone())

        self.assertEqual(self.post(admin, f"/admin/users/{uid}/delete", {"confirm": "DELETE"}).status_code, 302)
        with self.app.app_context():
            conn = db.get_db()
            self.assertIsNone(conn.execute("SELECT 1 FROM users WHERE id=?", (uid,)).fetchone())
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM vehicles").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM appeals").fetchone()[0], 0)
            rows = conn.execute("SELECT user_id, vehicle_id, plate, offense_no FROM violations ORDER BY id").fetchall()
            self.assertEqual(len(rows), 2)                                      # the records stay
            self.assertTrue(all(r["user_id"] is None and r["vehicle_id"] is None and r["plate"] == "ABC1234" for r in rows))
            self.assertEqual([r["offense_no"] for r in rows], [1, 2])           # traced by plate again
            self.assertEqual({r["phone"] for r in conn.execute("SELECT phone FROM sms_log")}, {"(deleted driver)"})
            self.assertEqual(conn.execute("SELECT status FROM sms_log WHERE message = 'x'").fetchone()[0], "cancelled")
        self.assertEqual(driver.get("/me/").status_code, 302)                   # their open session ends
        self.assertEqual(self.login(self.app.test_client(), "juan@example.com", "password1").status_code, 401)
        # the plate is free again, and the same person can sign up again
        self.assertEqual(self.signup(self.app.test_client()).status_code, 302)

        # administrators and yourself cannot be deleted here
        with self.app.app_context():
            aid = db.get_db().execute("SELECT id FROM users WHERE role='admin'").fetchone()["id"]
        self.post(admin, f"/admin/users/{aid}/delete", {"confirm": "DELETE"})
        with self.app.app_context():
            self.assertIsNotNone(db.get_db().execute("SELECT 1 FROM users WHERE id=?", (aid,)).fetchone())
        self.assertEqual(admin.get("/admin/users/99999/delete").status_code, 404)

    def test_forgotten_admin_password_is_reset_from_the_terminal(self):
        runner = self.app.test_cli_runner()
        # a lockout from too many wrong tries is lifted too
        c = self.app.test_client()
        for _ in range(5):
            self.login(c, "admin@example.com", "wrong-password")
        self.assertEqual(self.login(c, "admin@example.com", "adminpass1").status_code, 429)
        with self.app.app_context():
            conn = db.get_db()
            uid = conn.execute("SELECT id FROM users WHERE role='admin'").fetchone()["id"]
            conn.execute("INSERT INTO password_resets(user_id, code_hash, expires_at, attempts, sent_at) VALUES (?, 'x', 9999999999, 0, 0)", (uid,))
            conn.commit()
        bad = runner.invoke(args=["reset-password", "--email", "admin@example.com"], input="short\nshort\n")
        self.assertNotEqual(bad.exit_code, 0)
        mismatch = runner.invoke(args=["reset-password", "--email", "admin@example.com"], input="newadminpass\nsomethingelse\n")
        self.assertNotEqual(mismatch.exit_code, 0)
        self.assertNotEqual(runner.invoke(args=["reset-password", "--email", "nobody@example.com"],
                                          input="newadminpass\nnewadminpass\n").exit_code, 0)
        ok = runner.invoke(args=["reset-password", "--email", " Admin@Example.com "], input="newadminpass\nnewadminpass\n")
        self.assertEqual(ok.exit_code, 0, ok.output)
        self.assertIn("administrator", ok.output)
        self.assertNotIn("newadminpass", ok.output)
        self.assertEqual(self.login(self.app.test_client(), "admin@example.com", "adminpass1").status_code, 401)
        self.assertEqual(self.login(self.app.test_client(), "admin@example.com", "newadminpass").status_code, 302)
        with self.app.app_context():
            self.assertEqual(db.get_db().execute("SELECT COUNT(*) FROM password_resets").fetchone()[0], 0)

    def test_each_violation_in_the_list_has_its_own_delete_and_returns_to_the_same_page(self):
        admin = self.app.test_client()
        self.login(admin, "admin@example.com", "adminpass1")
        api = self.app.test_client()
        ids = [self.api(api, type="speeding", speed_kmh="14", plate=f"AB{i}1234"[:7], image=JPEG,
                        detected_at=f"2026-11-05T09:0{i}:00+08:00").get_json()["id"] for i in range(3)]
        page = admin.get("/admin/violations?type=speeding").get_data(as_text=True)
        for i in ids:
            self.assertIn(f'/admin/violations/{i}/delete', page)
        self.assertIn('name="back" value="/admin/violations?type=speeding"', page)
        r = self.post(admin, f"/admin/violations/{ids[0]}/delete", {"back": "/admin/violations?type=speeding"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.headers["Location"], "/admin/violations?type=speeding")
        with self.app.app_context():
            self.assertEqual([r["id"] for r in db.get_db().execute("SELECT id FROM violations ORDER BY id")], ids[1:])   # only that one
        # a "back" address that leaves the violations list is ignored
        for n, evil in enumerate(("//evil.example/x", "https://evil.example", "/admin/users", "/admin/violations\\evil")):
            vid = self.api(api, type="speeding", speed_kmh="14", plate=f"ZZ{n}9999", detected_at=f"2026-11-06T10:0{n}:00+08:00").get_json()["id"]
            r = self.post(admin, f"/admin/violations/{vid}/delete", {"back": evil})
            self.assertEqual(r.status_code, 302, evil)
            self.assertTrue(r.headers["Location"].endswith("/admin/violations"), evil)
        driver = self.app.test_client()
        self.signup(driver)
        self.assertEqual(self.post(driver, f"/admin/violations/{ids[2]}/delete", {}).status_code, 403)


class AdminOnTheWebTest(unittest.TestCase):
    """The administrator's own account page, the closed setup page, and the in-page confirm dialog."""
    setUp, tearDown, token, post, login, signup, api = (AppTest.setUp, AppTest.tearDown, AppTest.token,
                                                         AppTest.post, AppTest.login, AppTest.signup, AppTest.api)

    def test_an_admin_cannot_reset_or_set_another_persons_password(self):
        admin = self.app.test_client()
        self.login(admin, "admin@example.com", "adminpass1")
        self.signup(self.app.test_client())
        with self.app.app_context():
            uid = db.get_db().execute("SELECT id FROM users WHERE email='juan@example.com'").fetchone()["id"]
        page = admin.get("/admin/users").get_data(as_text=True)
        self.assertNotIn("Reset password", page)
        self.assertNotIn("reset-password", page)
        self.assertEqual(self.post(admin, f"/admin/users/{uid}/reset-password").status_code, 404)
        self.assertEqual(admin.get("/recover").status_code, 404)
        self.assertEqual(admin.get("/new-password").status_code, 404)
        self.assertEqual(self.login(self.app.test_client(), "juan@example.com", "password1").status_code, 302)   # untouched

    def test_admin_account_page_saves_phone_and_changes_password(self):
        admin = self.app.test_client()
        self.login(admin, "admin@example.com", "adminpass1")
        self.assertEqual(admin.get("/admin/account").status_code, 200)
        self.post(admin, "/admin/account", {"action": "details", "full_name": "Head Admin", "phone": "0917 555 0101"})
        with self.app.app_context():
            row = db.get_db().execute("SELECT full_name, phone FROM users WHERE role='admin'").fetchone()
        self.assertEqual(row["full_name"], "Head Admin")
        self.assertTrue(row["phone"] and row["phone"].endswith("5550101"))
        self.post(admin, "/admin/account", {"action": "details", "full_name": "Head Admin", "phone": "12"})      # bad number is refused
        with self.app.app_context():
            self.assertTrue(db.get_db().execute("SELECT phone FROM users WHERE role='admin'").fetchone()["phone"])
        self.post(admin, "/admin/account", {"action": "password", "current": "wrong", "new": "brandnew99", "confirm": "brandnew99"})
        self.assertEqual(self.login(self.app.test_client(), "admin@example.com", "brandnew99").status_code, 401)
        self.post(admin, "/admin/account", {"action": "password", "current": "adminpass1", "new": "brandnew99", "confirm": "brandnew99"})
        self.assertEqual(self.login(self.app.test_client(), "admin@example.com", "brandnew99").status_code, 302)
        driver = self.app.test_client()
        self.signup(driver)
        self.assertEqual(driver.get("/admin/account").status_code, 403)

    def test_setup_page_is_closed_once_an_administrator_exists(self):
        c = self.app.test_client()
        self.assertEqual(c.get("/setup").status_code, 302)
        r = self.post(c, "/setup", {"action": "start", "full_name": "Eve", "email": "eve@example.com",
                                    "password": "password1", "confirm": "password1"})
        self.assertEqual(r.status_code, 302)
        self.assertIn("/login", r.headers["Location"])
        with self.app.app_context():
            self.assertIsNone(db.get_db().execute("SELECT 1 FROM users WHERE email='eve@example.com'").fetchone())
        self.assertNotIn("Set up the first administrator", c.get("/login").get_data(as_text=True))

    def test_delete_buttons_ask_in_the_page_not_with_the_browser_popup(self):
        admin = self.app.test_client()
        self.login(admin, "admin@example.com", "adminpass1")
        api = self.app.test_client()
        vid = self.api(api, type="speeding", speed_kmh="14", plate="ABC1234", image=JPEG).get_json()["id"]
        self.signup(self.app.test_client())
        with self.app.app_context():
            uid = db.get_db().execute("SELECT id FROM users WHERE email='juan@example.com'").fetchone()["id"]
        pages = {"list": admin.get("/admin/violations").get_data(as_text=True),
                 "one": admin.get(f"/admin/violations/{vid}").get_data(as_text=True),
                 "driver": admin.get(f"/admin/users/{uid}/delete").get_data(as_text=True)}
        for name, html in pages.items():
            self.assertIn("data-confirm=", html, name)
            self.assertIn('data-confirm-tone="danger"', html, name)
            self.assertNotIn("confirm(", html, name)          # no browser pop-up
            self.assertNotIn("onsubmit=", html, name)
            self.assertIn("confirm.js", html, name)
        self.assertRegex(pages["one"], r"Delete RS-\d{8}-\d{5}\?")
        js = open(os.path.join(os.path.dirname(__file__), "..", "roadsense", "static", "confirm.js"), encoding="utf-8").read()
        self.assertIn("showModal", js)
        self.assertEqual(self.app.test_client().get("/static/confirm.js").status_code, 200)

    def test_delete_questions_name_what_is_being_deleted(self):
        admin = self.app.test_client()
        self.login(admin, "admin@example.com", "adminpass1")
        api = self.app.test_client()
        sp = self.api(api, type="speeding", speed_kmh="14", plate="ABC1234", image=JPEG, detected_at="2026-11-05T09:00:00+08:00").get_json()["id"]
        sp2 = self.api(api, type="speeding", speed_kmh="15", plate="ABC1235", image=JPEG, detected_at="2026-11-05T09:05:00+08:00").get_json()["id"]
        hk = self.api(api, type="honking", plate="XYZ9876", image=JPEG, detected_at="2026-11-05T09:10:00+08:00").get_json()["id"]
        page = admin.get("/admin/violations").get_data(as_text=True)
        self.assertRegex(page, r'data-confirm-title="Delete RS-\d{8}-\d{5}\?"')
        self.assertIn("You can undo for 10 seconds.", page)
        self.assertIn("2 speeding and 1 honking violations. You can undo for 10 seconds.", page)
        self.assertIn('data-confirm-title="Delete these speeding and honking violations?"', page)
        self.assertRegex(admin.get(f"/admin/violations/{hk}").get_data(as_text=True), r'data-confirm-title="Delete RS-\d{8}-\d{5}\?"')
        self.assertRegex(admin.get(f"/admin/violations/{sp}").get_data(as_text=True), r'data-confirm-title="Delete RS-\d{8}-\d{5}\?"')
        only = admin.get("/admin/violations?type=honking").get_data(as_text=True)
        self.assertIn("1 honking violation. You can undo for 10 seconds.", only)
        self.assertIn('data-confirm-title="Delete this honking violation?"', only)
        self.assertNotIn("speeding", only.split('data-confirm="1 honking')[1].split('"')[0])
        only = admin.get("/admin/violations?type=speeding").get_data(as_text=True)
        self.assertIn("2 speeding violations. You can undo for 10 seconds.", only)
        self.assertNotIn("honking", only.split("data-confirm=\"2 speeding")[1].split('"')[0])
        one = admin.get("/admin/violations?q=ABC1234").get_data(as_text=True)          # just one speeding record
        self.assertIn('data-confirm-title="Delete this speeding violation?"', one)
        self.assertIn('data-confirm-title="Delete these speeding violations?"', only)
        r = self.post(admin, "/admin/violations/delete-matching", {"confirm": "DELETE", "type": "speeding"}, follow_redirects=True)
        self.assertIn("Deleted 2 speeding violations.", r.get_data(as_text=True))
        r = self.post(admin, "/admin/violations/delete-matching", {"confirm": "DELETE", "type": "honking"}, follow_redirects=True)
        self.assertIn("Deleted 1 honking violation.", r.get_data(as_text=True))
        # one car caught speeding and honking: one record of each
        self.api(api, type="speeding", speed_kmh="16", plate="BTH1111", image=JPEG, detected_at="2026-11-06T09:00:00+08:00")
        self.api(api, type="honking", plate="BTH1111", image=JPEG, detected_at="2026-11-06T09:00:02+08:00")
        both = admin.get("/admin/violations?q=BTH1111").get_data(as_text=True)
        self.assertIn('data-confirm-title="Delete this speeding and honking violation?"', both)
        self.assertIn("1 speeding and 1 honking violations. You can undo for 10 seconds.", both)


class FirstSetupTest(unittest.TestCase):
    """A brand new install: no administrator. The email (and phone) typed must prove they are the person's."""

    def setUp(self):
        from roadsense import mailer, sms
        self.mailer, self.sms = mailer, sms
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app({"TESTING": True, "DATABASE": os.path.join(self.tmp.name, "t.db"), "EVIDENCE_DIR": self.tmp.name})
        self.sent = []
        self._orig = (mailer.enabled, mailer.send_code, sms.send_code)
        for k in ("ROADSENSE_SMTP_USER", "ROADSENSE_SMTP_PASSWORD"):
            os.environ.pop(k, None)

    def tearDown(self):
        self.mailer.enabled, self.mailer.send_code, self.sms.send_code = self._orig
        self.tmp.cleanup()

    def senders_work(self):
        """Pretend Gmail and SMS are set up; remember what was sent."""
        self.mailer.enabled = lambda: True
        self.mailer.send_code = lambda to, code, purpose="reset": (self.sent.append(("email", to, code, purpose)), "sent")[1]
        self.sms.send_code = lambda phone, code, purpose="reset": (self.sent.append(("sms", phone, code, purpose)), "sent")[1]

    def post(self, c, url, data):
        with c.session_transaction() as s:
            s.setdefault("_csrf", "tok")
            data = dict(data, csrf_token=s["_csrf"])
        return c.post(url, data=data)

    def start(self, c, **over):
        d = {"action": "start", "full_name": "Head Admin", "email": "Head@Example.com", "phone": "",
             "password": "password1", "confirm": "password1"}
        d.update(over)
        return self.post(c, "/setup", d)

    def admins(self):
        with self.app.app_context():
            return db.get_db().execute("SELECT * FROM users WHERE role='admin'").fetchall()

    def test_login_points_to_setup(self):
        c = self.app.test_client()
        self.assertIn("/setup", c.get("/login").get_data(as_text=True))
        page = c.get("/setup").get_data(as_text=True)
        self.assertIn("Send Code", page)
        self.assertNotIn("Setup code", page)                  # no server code to look up

    def test_code_goes_to_the_email_and_the_phone_and_creates_the_admin(self):
        self.senders_work()
        c = self.app.test_client()
        r = self.start(c, phone="0917 555 0101")
        self.assertEqual(r.status_code, 302)
        self.assertEqual([(k, w, p) for k, w, _, p in self.sent], [("email", "head@example.com", "setup"), ("sms", "09175550101", "setup")])
        code = self.sent[0][2]
        self.assertEqual(code, self.sent[1][2])
        self.assertEqual(self.admins(), [])                    # nothing is made before the code is right
        page = c.get("/setup").get_data(as_text=True)
        self.assertIn("he**@example.com", page)
        self.assertIn("0101", page)
        self.assertNotIn(code, page)
        self.assertNotIn("password1", page)
        r = self.post(c, "/setup", {"action": "verify", "code": code})
        self.assertEqual(r.status_code, 302)
        self.assertIn("/admin", r.headers["Location"])
        self.assertEqual(c.get("/admin/").status_code, 200)    # logged in
        (row,) = self.admins()
        self.assertEqual((row["email"], row["phone"], row["full_name"]), ("head@example.com", "09175550101", "Head Admin"))
        self.assertEqual(self.app.test_client().get("/setup").status_code, 302)           # closed again
        self.assertEqual(self.post(self.app.test_client(), "/login", {"email": "head@example.com", "password": "password1"}).status_code, 302)

    def test_when_nothing_can_be_sent_yet_the_code_is_in_the_server_log(self):
        import re
        c = self.app.test_client()
        with self.assertLogs(self.app.logger, "WARNING") as cm:
            self.start(c)
        code = re.search(r": (\d{6})$", cm.output[0]).group(1)
        page = c.get("/setup").get_data(as_text=True)
        self.assertIn("could not be sent to you", page)
        self.assertNotIn(code, page)
        self.assertEqual(self.post(c, "/setup", {"action": "verify", "code": code}).status_code, 302)
        self.assertEqual(len(self.admins()), 1)

    def test_wrong_codes_make_no_account_and_five_start_it_over(self):
        self.senders_work()
        c = self.app.test_client()
        self.start(c)
        right = self.sent[0][2]
        wrong = "000000" if right != "000000" else "111111"
        for _ in range(4):
            self.assertEqual(self.post(c, "/setup", {"action": "verify", "code": wrong}).status_code, 400)
        self.assertEqual(self.post(c, "/setup", {"action": "verify", "code": wrong}).status_code, 302)    # the fifth wipes it
        self.post(c, "/setup", {"action": "verify", "code": right})
        self.assertEqual(self.admins(), [])                    # even the right code is dead now
        self.assertIn("Send Code", c.get("/setup").get_data(as_text=True))

    def test_bad_details_send_nothing(self):
        self.senders_work()
        c = self.app.test_client()
        for bad in ({"full_name": "A"}, {"email": "not-an-email"}, {"phone": "12345"},
                    {"password": "short", "confirm": "short"}, {"confirm": "different1"}):
            self.assertEqual(self.start(c, **bad).status_code, 400, bad)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.admins(), [])

    def test_codes_cannot_be_requested_over_and_over(self):
        self.senders_work()
        c = self.app.test_client()
        self.assertEqual(self.start(c).status_code, 302)
        self.assertEqual(self.start(c, email="other@example.com").status_code, 400)       # same address, within a minute
        self.assertEqual(len(self.sent), 1)
        r = self.post(c, "/setup", {"action": "resend"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(len(self.sent), 1)                                               # resend also waits a minute
        for p in self.app.extensions["pending_setup"].values():
            p["sent_at"] -= 61
        self.post(c, "/setup", {"action": "resend"})
        self.assertEqual(len(self.sent), 2)
        self.assertNotEqual(self.sent[0][2], self.sent[1][2])
        self.assertEqual(self.post(c, "/setup", {"action": "verify", "code": self.sent[0][2]}).status_code, 400)  # the old code is dead
        self.assertEqual(self.post(c, "/setup", {"action": "verify", "code": self.sent[1][2]}).status_code, 302)

    def test_an_expired_code_does_not_work_and_a_code_is_not_shared_between_browsers(self):
        self.senders_work()
        c = self.app.test_client()
        self.start(c)
        code = self.sent[0][2]
        other = self.app.test_client()
        self.assertEqual(self.post(other, "/setup", {"action": "verify", "code": code}).status_code, 302)   # no setup in progress here
        self.assertEqual(self.admins(), [])
        for p in self.app.extensions["pending_setup"].values():
            p["expires"] = 0
        self.post(c, "/setup", {"action": "verify", "code": code})
        self.assertEqual(self.admins(), [])

    def test_change_my_details_goes_back_to_the_form(self):
        self.senders_work()
        c = self.app.test_client()
        self.start(c)
        self.post(c, "/setup", {"action": "cancel"})
        self.assertIn("Send Code", c.get("/setup").get_data(as_text=True))
        self.assertEqual(self.app.extensions["pending_setup"], {})


if __name__ == "__main__":
    unittest.main()


class FriendlyDetailsTest(unittest.TestCase):
    def test_detector_report_in_plain_words(self):
        from roadsense.admin import friendly_details
        self.assertEqual(friendly_details("15 fps, 0 sent, plate camera view not found"),
                         "15 fps \u00b7 No violations sent yet \u00b7 Telephoto camera can\u2019t find its view")
        self.assertEqual(friendly_details("9 fps, 1 sent, camera moved, disk low, 7 uploads waiting"),
                         "9 fps \u00b7 1 violation sent \u00b7 Camera moved since it was set up \u00b7 Storage almost full"
                         " \u00b7 7 records waiting to upload")
        self.assertEqual(friendly_details("12 fps, 3 sent, mic on, picture 2.4 s behind the camera"),
                         "12 fps \u00b7 3 violations sent \u00b7 Catching up, 2.4 s behind")

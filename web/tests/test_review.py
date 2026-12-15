"""Which records go to the driver at once and which wait for an administrator: the detector's sure readings are sent
straight away (nobody has to be at the desk), the doubtful ones wait, with the reason, and the administrators are told.
Run from the web folder:  python -m unittest discover -s tests -v"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from roadsense import db, notify  # noqa: E402

import test_app as base  # noqa: E402

CLEAR_SPEED = dict(type="speeding", speed_kmh="25", speed_low_kmh="21.5", track_frames="14", overlapped="0",
                   plate="ABC1234", plate_confidence="0.97", plate_reads="5", vehicle_class="car")
CLEAR_HORN = dict(type="honking", db_level="92", horn_score="0.93", plate="ABC1234", plate_confidence="0.96",
                  plate_reads="4", vehicle_class="car")


class ReviewTest(base.AppTest):
    # (the tests this class inherits from test_app run as they are; these start from a new installation's settings)
    def fresh(self):
        with self.app.app_context():
            db.set_setting("speed_auto_margin", "5")

    def admin(self):
        a = self.app.test_client()
        self.login(a, "admin@example.com", "adminpass1")
        return a

    def driver_with_plate(self):
        self.signup(self.app.test_client())                    # Juan Dela Cruz, ABC 1234, a car
        with self.app.app_context():
            conn = db.get_db()
            conn.execute("UPDATE vehicles SET verified = 1")
            conn.commit()

    n = [0]

    def send(self, **fields):
        self.n[0] += 1
        fields.setdefault("detected_at", f"2026-11-10T09:{self.n[0]:02d}:00+08:00")
        return self.api(self.app.test_client(), image=base.JPEG, **fields).get_json()

    def record(self, vid):
        with self.app.app_context():
            return dict(db.get_db().execute("SELECT * FROM violations WHERE id = ?", (vid,)).fetchone())

    def held(self, r):
        return r["sms"] == "awaiting_review"

    # ---------- sent at once ----------
    def test_a_clear_speeding_goes_straight_to_the_driver(self):
        self.fresh(); self.driver_with_plate()
        r = self.send(**CLEAR_SPEED)
        self.assertFalse(self.held(r), r)
        self.assertEqual(r["review"], [])
        v = self.record(r["id"])
        self.assertEqual(v["auto_sent"], 1)
        self.assertEqual((v["speed_low_kmh"], v["track_frames"], v["plate_reads"]), (21.5, 14, 5))
        page = self.admin().get(f"/admin/violations/{r['id']}").get_data(as_text=True)
        self.assertIn("plate 97% sure", page)

    def test_a_clear_horn_goes_straight_to_the_driver(self):
        self.fresh(); self.driver_with_plate()
        r = self.send(**CLEAR_HORN)
        self.assertFalse(self.held(r), r)
        self.assertEqual(self.record(r["id"])["horn_score"], 0.93)

    # ---------- speeding that waits ----------
    def test_a_speed_that_may_be_within_the_limit_waits(self):
        self.fresh(); self.driver_with_plate()
        r = self.send(**dict(CLEAR_SPEED, speed_kmh="12", speed_low_kmh="9.5"))     # the limit is 10
        self.assertTrue(self.held(r))
        self.assertIn("as low as 9.5 km/h", " ".join(r["review"]))
        page = self.admin().get(f"/admin/violations/{r['id']}").get_data(as_text=True)
        self.assertIn("Why it needs review", page)

    def test_without_a_range_the_margin_decides(self):
        self.fresh(); self.driver_with_plate()
        near = self.send(type="speeding", speed_kmh="13", plate="ABC1234")
        far = self.send(type="speeding", speed_kmh="16", plate="ABC1234")
        self.assertTrue(self.held(near))
        self.assertIn("Only 3.0 km/h over", " ".join(near["review"]))
        self.assertFalse(self.held(far))

    def test_two_vehicles_crossing_waits(self):
        self.fresh(); self.driver_with_plate()
        r = self.send(**dict(CLEAR_SPEED, overlapped="1"))
        self.assertTrue(self.held(r))
        self.assertIn("Crossed another vehicle", " ".join(r["review"]))

    def test_an_unbelievable_speed_waits(self):
        self.fresh(); self.driver_with_plate()
        r = self.send(**dict(CLEAR_SPEED, speed_kmh="95", speed_low_kmh="80"))
        self.assertTrue(self.held(r))
        self.assertIn("is unlikely", " ".join(r["review"]))

    # ---------- the plate must be right before anyone is texted ----------
    def test_a_doubtful_plate_waits(self):
        self.fresh(); self.driver_with_plate()
        low = self.send(**dict(CLEAR_SPEED, plate_confidence="0.82"))
        once = self.send(**dict(CLEAR_SPEED, plate_reads="1"))
        self.assertIn("Plate 82% sure (90% needed)", " ".join(low["review"]))
        self.assertIn("read on one frame only", " ".join(once["review"]))

    def test_a_plate_on_the_wrong_kind_of_vehicle_waits(self):
        self.fresh(); self.driver_with_plate()
        r = self.send(**dict(CLEAR_SPEED, vehicle_class="motorcycle"))
        self.assertTrue(self.held(r))
        self.assertIn("Looks like a motorcycle, but ABC1234 is registered as a car", " ".join(r["review"]))
        tricycle = self.send(**dict(CLEAR_SPEED, vehicle_class="other"))     # a tricycle: not compared
        self.assertEqual(tricycle["review"], [])

    def test_an_unregistered_plate_is_not_held_for_its_plate(self):
        self.fresh()
        r = self.send(**dict(CLEAR_SPEED, plate="ZZZ9999", plate_confidence="0.70"))
        self.assertEqual(r["review"], [])                       # nobody would be texted
        self.assertEqual(r["sms"], "not_registered")

    # ---------- horns that wait ----------
    def test_horns_the_detector_cannot_pin_on_one_vehicle_wait(self):
        self.fresh(); self.driver_with_plate()
        unscored = self.send(**{k: v for k, v in CLEAR_HORN.items() if k != "horn_score"})
        siren = self.send(**dict(CLEAR_HORN, sound_note="Siren 0.61; Vehicle horn 0.55"))
        unseen = self.send(type="honking", db_level="90", horn_score="0.95", horn_source="none")
        entering = self.send(**dict(CLEAR_HORN, horn_source="entering"))
        for r, words in ((unscored, "No horn score"), (siren, "emergency vehicle"), (unseen, "No vehicle in view"),
                         (entering, "before coming into view")):
            self.assertTrue(self.held(r), words)
            self.assertIn(words, " ".join(r["review"]))
        with self.app.app_context():
            db.set_setting("horn_min_score", "0.95")
        low = self.send(**CLEAR_HORN)
        self.assertIn("Horn score 93%, below 95%", " ".join(low["review"]))

    def test_several_vehicles_wait_with_the_nearest_shown(self):
        self.fresh(); self.driver_with_plate()
        r = self.send(type="honking", db_level="93", horn_score="0.94", horn_source="several",
                      nearest_plate="ABC1234", nearest_confidence="0.95", nearest_class="car")
        self.assertTrue(self.held(r))
        self.assertIn("Unclear which one honked", " ".join(r["review"]))
        v = self.record(r["id"])
        self.assertEqual((v["plate"], v["nearest_plate"]), (None, "ABC1234"))
        page = self.admin().get(f"/admin/violations/{r['id']}").get_data(as_text=True)
        self.assertIn("nearest was ABC 1234", page)
        self.assertIn('value="ABC 1234"', page)                 # ready in the plate box, one click to use it

    def test_the_nearest_can_be_taken_as_the_honker(self):
        self.fresh(); self.driver_with_plate()
        with self.app.app_context():
            db.set_setting("horn_blame_nearest", "1")
        r = self.send(type="honking", db_level="93", horn_score="0.94", horn_source="several",
                      nearest_plate="ABC1234", nearest_confidence="0.95", nearest_class="car")
        self.assertFalse(self.held(r), r)
        v = self.record(r["id"])
        self.assertEqual((v["plate"], v["horn_source"], v["auto_sent"]), ("ABC1234", "nearest", 1))

    # ---------- the settings ----------
    def test_every_record_can_be_checked(self):
        self.fresh(); self.driver_with_plate()
        with self.app.app_context():
            db.set_setting("review_mode", "all")
        r = self.send(**CLEAR_SPEED)
        self.assertTrue(self.held(r))
        self.assertIn("review of every record", " ".join(r["review"]))

    def test_a_new_installation(self):
        d = db.DEFAULT_SETTINGS
        self.assertEqual((d["review_mode"], d["plate_min_conf"], d["horn_min_score"], d["speed_auto_margin"],
                          d["speed_max_plausible"], d["horn_blame_nearest"], d["review_alerts"]),
                         ("auto", "0.90", "", "5", "60", "0", "1"))

    def test_the_settings_page(self):
        a = self.admin()
        page = a.get("/admin/settings").get_data(as_text=True)
        self.assertIn("Unsure Records Only (Recommended)", page)
        self.assertIn('name="plate_min_pct"', page)                      # confidences are typed as percentages
        self.assertIn('value="90"', page)
        with self.app.app_context():
            keep = {k: db.get_setting(k) for k in ("speed_limit", "honk_db", "honk_min_seconds", "sms_mode",
                                                     "email_mode", "public_url", "semaphore_sender", "stream_url")}
        self.post(a, "/admin/settings", dict(keep, review_mode="all", plate_min_conf="0.95", horn_min_score="",
                                             speed_auto_margin="4", speed_max_plausible="50", review_alerts="on"))
        with self.app.app_context():
            got = {k: db.get_setting(k) for k in ("review_mode", "plate_min_conf", "horn_min_score", "speed_auto_margin",
                                                  "speed_max_plausible", "horn_blame_nearest", "review_alerts")}
        self.assertEqual(got, {"review_mode": "all", "plate_min_conf": "0.95", "horn_min_score": "",
                               "speed_auto_margin": "4", "speed_max_plausible": "50", "horn_blame_nearest": "0",
                               "review_alerts": "1"})
        r = self.post(a, "/admin/settings", dict(keep, review_mode="auto", plate_min_conf="2"), follow_redirects=True)
        self.assertIn("must be between 0.5 and 1", r.get_data(as_text=True))
        self.post(a, "/admin/settings", keep)                   # a form without them keeps them
        with self.app.app_context():
            self.assertEqual(db.get_setting("plate_min_conf"), "0.95")
        # the page's own fields are percentages; the detector still gets 0..1
        self.post(a, "/admin/settings", dict(keep, review_mode="auto", plate_min_pct="85", horn_min_pct="70"))
        with self.app.app_context():
            self.assertEqual((db.get_setting("plate_min_conf"), db.get_setting("horn_min_score")), ("0.85", "0.7"))
        page = a.get("/admin/settings").get_data(as_text=True)
        self.assertIn('id="plate_min_pct" name="plate_min_pct" type="number" step="1" min="50" max="100" value="85"', page)
        self.assertIn('value="70"', page)
        r = self.post(a, "/admin/settings", dict(keep, plate_min_pct="40"), follow_redirects=True)
        self.assertIn("Plate confidence must be between 50% and 100%.", r.get_data(as_text=True))
        self.post(a, "/admin/settings", dict(keep, horn_min_pct=""))
        with self.app.app_context():
            self.assertEqual(db.get_setting("horn_min_score"), "")

    def test_horn_confidence_starts_at_the_detectors_own_number(self):
        # No "blank": the field shows the number the detector itself works to (its sound model's bar, sent with each
        # heartbeat). Left there (or 0), it keeps following the detector; a higher number holds weaker horns for review.
        a = self.admin()
        page = a.get("/admin/settings").get_data(as_text=True)
        self.assertNotIn("Blank", page)
        self.assertIn('id="horn_min_pct" name="horn_min_pct" type="number" step="1" min="0" max="100" value="30"', page)
        r = self.app.test_client().post("/api/v1/heartbeat", json={"info": "12 fps", "horn_min_score": 0.62},
                                        headers={"X-API-Key": self.key})
        self.assertEqual(r.status_code, 200)
        page = a.get("/admin/settings").get_data(as_text=True)
        self.assertIn('value="62"', page)
        self.assertIn("Detector: 62%", page)
        with self.app.app_context():
            keep = {k: db.get_setting(k) for k in ("speed_limit", "honk_db", "honk_min_seconds", "sms_mode",
                                                     "email_mode", "public_url", "semaphore_sender", "stream_url")}
        for typed, kept in (("62", ""), ("0", ""), ("80", "0.8"), ("62", "")):
            self.post(a, "/admin/settings", dict(keep, horn_min_pct=typed))
            with self.app.app_context():
                self.assertEqual(db.get_setting("horn_min_score"), kept, typed)
        # an older detector says nothing about it: what was said last stays
        self.app.test_client().post("/api/v1/heartbeat", json={"info": "12 fps"}, headers={"X-API-Key": self.key})
        with self.app.app_context():
            self.assertEqual(db.get_setting("detector_horn_min_score"), "0.62")

    # ---------- confirming, dismissing, and telling the administrators ----------
    def test_confirming_a_waiting_record_tells_the_driver(self):
        self.fresh(); self.driver_with_plate()
        a = self.admin()
        r = self.send(**dict(CLEAR_SPEED, overlapped="1"))
        self.assertIn("speeding record to confirm", a.get("/admin/").get_data(as_text=True))
        page = self.post(a, f"/admin/violations/{r['id']}/confirm-horn", follow_redirects=True).get_data(as_text=True)
        self.assertIn("Record confirmed.", page)
        self.assertNotEqual(self.record(r["id"])["sms_status"], "awaiting_review")

    def test_a_dismissed_one_tells_no_one(self):
        self.fresh(); self.driver_with_plate()
        a = self.admin()
        r = self.send(**dict(CLEAR_SPEED, overlapped="1"))
        self.post(a, f"/admin/violations/{r['id']}/decision", {"decision": "dismissed", "note": "Two cars"})
        v = self.record(r["id"])
        self.assertEqual((v["sms_status"], v["status"]), ("cancelled", "dismissed"))

    def test_the_administrators_are_told_at_most_every_10_minutes(self):
        from roadsense import sms, mailer
        sent = []
        self.addCleanup(setattr, sms, "_deliver", sms._deliver)
        self.addCleanup(setattr, mailer, "_deliver", mailer._deliver)
        sms._deliver = lambda phone, text: sent.append(("sms", phone, text)) or ("sent", "")
        mailer._deliver = lambda to, subject, body: sent.append(("email", to, body)) or ("sent", "")
        self.fresh(); self.driver_with_plate()
        with self.app.app_context():
            db.set_setting("sms_mode", "live")
            db.set_setting("email_mode", "live")
            db.set_setting("public_url", "http://192.168.1.5:5000")
            db.get_db().execute("UPDATE users SET phone = '09171234567' WHERE role = 'admin'")
            db.get_db().commit()
        r = self.send(**dict(CLEAR_SPEED, overlapped="1"))
        sent.clear()                                            # (the driver's own messages are not counted here)
        with self.app.app_context():
            self.assertEqual(notify.review_digest(), 1)
            self.assertEqual(notify.review_digest(), 0)         # nothing new
        kinds = sorted(k for k, _, _ in sent)
        self.assertEqual(kinds, ["email", "sms"])
        text = sent[0][2]
        self.assertIn("needs review: Crossed another vehicle", text)
        self.assertIn(f"http://192.168.1.5:5000/admin/violations/{r['id']}", text)
        sent.clear()
        self.send(**dict(CLEAR_SPEED, overlapped="1", plate="ABC1234"))
        with self.app.app_context():
            self.assertEqual(notify.review_digest(), 0)         # told a moment ago: the next one waits
            db.set_setting("review_alert_at", "2020-01-01 00:00:00")
            self.assertEqual(notify.review_digest(), 1)
        self.assertEqual(len(sent), 2)


if __name__ == "__main__":
    unittest.main()

"""Notifications: page messages as banners, and live alerts of new violations.
Run from the web folder:  python -m unittest discover -s tests -v"""
import json
import os
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from roadsense import db  # noqa: E402

import test_app as base  # noqa: E402


class AlertsTest(base.AppTest):
    def admin(self):
        a = self.app.test_client()
        self.login(a, "admin@example.com", "adminpass1")
        return a

    def driver(self):
        d = self.app.test_client()
        self.signup(d)
        a = self.admin()
        with self.app.app_context():
            vid = db.get_db().execute("SELECT id FROM vehicles").fetchone()[0]
        self.post(a, f"/admin/vehicles/{vid}/verify")
        return d

    def record(self, **kw):
        kw.setdefault("type", "speeding")
        return self.api(self.app.test_client(), **kw).get_json()["id"]

    def test_the_office_hears_of_every_new_violation(self):
        a = self.admin()
        first = self.record(speed_kmh="18", detected_at="2026-11-28T08:00:00+08:00")
        page = a.get("/admin/").get_data(as_text=True)
        self.assertIn(f'data-alerts="/alerts/poll" data-alerts-last="{first}"', page)
        second = self.record(speed_kmh="23.4", plate="ABC1234", detected_at="2026-11-28T08:05:00+08:00")
        d = a.get(f"/alerts/poll?after={first}").get_json()
        self.assertEqual(d["last"], second)
        self.assertEqual([i["id"] for i in d["items"]], [second])
        item = d["items"][0]
        self.assertEqual(item["title"], "Speeding detected")
        self.assertEqual(item["text"], "ABC 1234 · 23.4 km/h (limit 10)")
        self.assertEqual(item["url"], f"/admin/violations/{second}")
        self.assertEqual(a.get(f"/alerts/poll?after={second}").get_json()["items"], [])

    def test_a_driver_hears_only_of_their_own(self):
        d = self.driver()
        start = self.record(speed_kmh="18", plate="XYZ9876", detected_at="2026-11-28T08:00:00+08:00")
        mine = self.record(speed_kmh="19", plate="ABC1234", detected_at="2026-11-28T08:05:00+08:00")
        self.record(speed_kmh="30", plate="XYZ9876", detected_at="2026-11-28T08:09:00+08:00")
        horn = self.record(type="honking", db_level="95", plate="ABC1234", detected_at="2026-11-28T08:10:00+08:00")
        got = d.get(f"/alerts/poll?after={start}").get_json()
        self.assertEqual([i["id"] for i in got["items"]], [mine])                 # not others', not a horn under review
        self.assertEqual(got["items"][0]["url"], f"/me/violations/{mine}")
        self.assertEqual(got["last"], horn)                                     # but the place moves on past them

    def test_many_at_once_are_summed_up(self):
        a = self.admin()
        ids = [self.record(speed_kmh=str(15 + i), detected_at=f"2026-11-28T08:0{i}:00+08:00") for i in range(8)]
        got = a.get(f"/alerts/poll?after={ids[0]}").get_json()
        self.assertEqual(len(got["items"]), 5)
        self.assertEqual(got["more"], 2)
        self.assertEqual(got["items"][-1]["id"], ids[-1])                       # the newest comes last (on top)

    def stream(self, client, after):
        env = {"wsgi.multithread": True, "SERVER_SOFTWARE": "Werkzeug/3.1"}
        return client.get(f"/alerts/stream?after={after}", environ_overrides=env, buffered=False)

    def test_the_stream_tells_at_once(self):
        a = self.admin()
        first = self.record(speed_kmh="18", detected_at="2026-11-28T08:00:00+08:00")
        second = self.record(speed_kmh="24", plate="ABC1234", detected_at="2026-11-28T08:05:00+08:00")
        r = self.stream(a, first)
        self.assertEqual(r.mimetype, "text/event-stream")
        chunks = iter(r.response)
        self.assertEqual(next(chunks), b"retry: 2000\n\n")
        event = next(chunks).decode()
        r.close()
        self.assertTrue(event.startswith(f"id: {second}\ndata: "))
        data = json.loads(event.split("data: ", 1)[1])
        self.assertEqual([i["id"] for i in data["items"]], [second])

    def test_a_new_record_wakes_the_stream(self):
        from roadsense import alerts
        a = self.admin()
        first = self.record(speed_kmh="18", detected_at="2026-11-28T08:00:00+08:00")
        got = []

        def read():                                        # a server answers and writes a stream in one thread
            r = self.stream(a, first)
            chunks = iter(r.response)
            next(chunks)                                   # retry
            got.append(next(chunks))
            r.close()
        t = threading.Thread(target=read)
        t.start()
        time.sleep(0.4)
        started = time.monotonic()
        second = self.record(speed_kmh="24", detected_at="2026-11-28T08:05:00+08:00")
        t.join(timeout=5)
        self.assertTrue(got and got[0].decode().startswith(f"id: {second}"))
        self.assertLess(time.monotonic() - started, 2, "woken at once, not at the next keep-alive")
        self.assertEqual(alerts._open[0], 0)                # the stream let go of its place

    def test_streams_are_refused_when_the_server_cannot_hold_them(self):
        a = self.admin()
        r = a.get("/alerts/stream?after=0")                 # a server with no spare threads
        self.assertEqual(r.status_code, 503)
        self.assertEqual(self.app.test_client().get("/alerts/stream", environ_overrides={"wsgi.multithread": True}).status_code, 401)

    def test_signed_out_gets_nothing(self):
        self.record(speed_kmh="18", detected_at="2026-11-28T08:00:00+08:00")
        r = self.app.test_client().get("/alerts/poll?after=0")
        self.assertEqual(r.status_code, 401)

    def test_messages_are_banners_at_the_top_of_every_page(self):
        a = self.admin()
        page = self.post(a, "/admin/account", {"full_name": "Office Admin", "email": "admin@example.com",
                                                "phone": "09171234567"}, follow_redirects=True).get_data(as_text=True)
        body = page.split("<body>")[1]
        self.assertTrue(body.lstrip().startswith('<div class="banners" id="banners" aria-live="polite">'))   # outside the page's glass
        self.assertIn('<div class="banner banner-ok" role="status" data-stay="4.5">', body)
        bad = self.login(self.app.test_client(), "admin@example.com", "wrong-password").get_data(as_text=True)
        self.assertIn('<div class="banner banner-error" role="alert" data-stay="8">', bad)


for name in [n for n in dir(base.AppTest) if n.startswith("test_")]:
    if getattr(AlertsTest, name) is getattr(base.AppTest, name):
        setattr(AlertsTest, name, None)

if __name__ == "__main__":
    unittest.main()

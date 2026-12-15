"""A clip of both cameras side by side (the detector's live_layout "side") is shown across the whole record page, under
the photo and the details; a clip of one camera stays in the photo's column. The size comes from the MP4 file's own
track header (media.py), so the page is laid out before the video loads and nothing moves.
Run from the web folder:  python -m unittest discover -s tests -v"""
import os
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from roadsense import db, media  # noqa: E402

import test_app as base  # noqa: E402


def box(kind, payload=b""):
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def tkhd(w, h, version=0):
    times = b"\x00" * (32 if version else 20)                 # creation, modification, track, reserved, duration
    rest = b"\x00" * 8 + b"\x00" * 8 + b"\x00" * 36            # reserved; layer, group, volume; the matrix
    return box(b"tkhd", bytes([version, 0, 0, 7]) + times + rest + struct.pack(">II", w << 16, h << 16))


def mp4(w, h, moov_last=True, version=0, big_mdat=False):
    """A small MP4 as ffmpeg writes one: the sound's track (0 x 0) and the picture's, the video data in mdat."""
    moov = box(b"moov", box(b"mvhd", b"\x00" * 100) + box(b"trak", tkhd(0, 0)) +
               box(b"trak", tkhd(w, h, version) + box(b"mdia", b"\x00" * 40)))
    data = b"\x01" * 3000
    mdat = (struct.pack(">I4sQ", 1, b"mdat", 16 + len(data)) + data) if big_mdat else box(b"mdat", data)
    head = box(b"ftyp", b"isom\x00\x00\x02\x00isomiso2avc1mp41")
    return head + (mdat + moov if moov_last else moov + mdat)


class SizeFromTheFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, name, data):
        path = os.path.join(self.tmp.name, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def test_the_pictures_size_wherever_the_file_keeps_it(self):
        self.assertEqual(media.mp4_size(self.put("a.mp4", mp4(3248, 932))), (3248, 932))
        self.assertEqual(media.mp4_size(self.put("b.mp4", mp4(1280, 720, moov_last=False))), (1280, 720))
        self.assertEqual(media.mp4_size(self.put("c.mp4", mp4(2304, 1296, version=1))), (2304, 1296))
        self.assertEqual(media.mp4_size(self.put("d.mp4", mp4(3248, 932, big_mdat=True))), (3248, 932))

    def test_anything_else_says_nothing(self):
        self.assertIsNone(media.mp4_size(self.put("e.jpg", b"\xff\xd8\xff\xe0" + b"\x00" * 50)))
        self.assertIsNone(media.mp4_size(self.put("f.mp4", mp4(3248, 932)[:60])))         # cut short
        self.assertIsNone(media.mp4_size(os.path.join(self.tmp.name, "missing.mp4")))
        self.assertIsNone(media.mp4_size(None))


class LiveFeedWidth(unittest.TestCase):
    def test_a_side_by_side_picture_may_use_the_whole_width(self):
        # (the Live Feed's own width is set by live.js; a violation's page by its Video panel, .clip-wide)
        root = os.path.join(os.path.dirname(__file__), "..", "roadsense", "static")
        with open(os.path.join(root, "live.js"), encoding="utf-8") as f:
            js = f.read()
        shape = js[js.index("function shape(r)"):js.index("function fromVideo()")]
        self.assertIn('document.documentElement.classList.toggle("live-wide", r > 2.2);', shape)
        with open(os.path.join(root, "style.css"), encoding="utf-8") as f:
            css = f.read()
        # on the Live Feed, and on a violation's page whose recording is both cameras side by side
        self.assertIn("html.live-wide .main, .main:has(.clip-wide) { max-width: 2000px; }", css)
        self.assertIn(".main { padding: 18px clamp(1rem, 2.4vw, 2rem) 5rem; max-width: 1180px;", css)   # other pages


class CameraPicker(base.AppTest):
    """Both cameras side by side on the Live Feed: All in One (the wide camera across the frame, every plate on it,
    as the violations are recorded), Side by Side, or Plate (the telephoto camera), from the same video
    (object-view-box). Only this browser's picture changes; the picker has the sidebar's glass lens, and the view
    moves on a spring."""
    def page(self):
        with self.app.app_context():
            db.set_setting("stream_url", "http://localhost:5001")
        admin = self.app.test_client()
        self.login(admin, "admin@example.com", "adminpass1")
        return admin.get("/admin/live").get_data(as_text=True)

    @staticmethod
    def static(name):
        root = os.path.join(os.path.dirname(__file__), "..", "roadsense", "static")
        with open(os.path.join(root, name), encoding="utf-8") as f:
            return f.read()

    def test_the_live_feed_has_the_picker(self):
        page = self.page()
        self.assertIn('<div class="camview" id="camview" role="radiogroup" aria-label="View" hidden>', page)
        labels = [("all", "All in One"), ("both", "Side by Side"), ("plate", "Plate")]
        for view, label in labels:
            self.assertIn(f'data-view="{view}"', page)
            self.assertIn(f">{label}</button>", page)
        self.assertLess(page.index(">All in One<"), page.index(">Side by Side<"))
        self.assertNotIn('data-view="main"', page)
        self.assertIn('aria-label="Telephoto Camera, for plates">Plate</button>', page)
        self.assertNotIn("Speed and Vehicle", page)
        # the lens and the view's spring load before the page's own script
        self.assertLess(page.index("segment.js"), page.index("camview.js"))
        self.assertLess(page.index("camview.js"), page.index("live.js"))

    def test_it_shows_one_camera_from_the_same_video(self):
        js = self.static("camview.js")
        self.assertIn('var KEY = "roadsense-camera-view", VIEWS = ["all", "both", "plate"], DEFAULT = "all";', js)
        self.assertIn('if (first === "main") return "all";', js)                     # the first picker's choice
        self.assertIn('src.style.objectViewBox = "inset(" +', js)
        self.assertIn("var tw = (2 * W / 3 - H) * 48 / 37, g = (W - 2 * tw) / 3, th = H - 2 * g;", js)
        self.assertIn("if (picker) picker.hidden = !b;", js)                        # only with both cameras
        self.assertIn('CSS.supports("object-view-box"', js)                         # elsewhere: side by side
        self.assertIn("window.RSSegment.attach(picker", js)
        live = self.static("live.js")
        self.assertIn('RSCamView.attach(video, document.getElementById("camview"), { onFrame: frame })', live)
        self.assertIn("if (cam) cam.setShape(r);", live)
        css = self.static("style.css")
        self.assertIn(".appearance .ap-lens, .camview .cv-lens {", css)               # the same glass lens
        self.assertIn(".camview[hidden] { display: none; }", css)
        self.assertIn("html.live-wide .live-stage { transition: none; }", css)         # the spring sizes it

    def test_the_picker_has_the_sidebars_glass(self):
        glass = self.static("glass.js")
        self.assertIn('var RIPPLE = BUTTONS + ", .side nav a, .appearance button, .camview button";', glass)
        self.assertIn(".appearance, .camview, .side nav a", glass)                     # the light under the pointer
        seg = self.static("segment.js")
        for part in ("LIFT.to = 1", "swallowClick", "ResizeObserver", "prefers-reduced-motion"):
            self.assertIn(part, seg)
        # dragged across choices of different widths, the lens's width goes with where it is (it took the nearest
        # one's width at once, and jumped or rattled halfway from "Plate" to "Side by Side"), on a spring of its own
        self.assertIn("if (dragging) WD.to = widthAt(X.v);", seg)
        self.assertIn("return a.w + (b.w - a.w) * ((x - a.x) / ((b.x - a.x) || 1));", seg)
        self.assertNotIn("width = seg(nearest(", seg)
        # it lands under the finger, and the choice under the finger is lit while dragging
        self.assertIn("i = wasDrag ? nearest(X.to) : start.i;", seg)
        self.assertIn("light(nearest(X.to));", seg)
        self.assertIn(".camview.dragging button[data-under] { color: var(--ink); }", self.static("style.css"))
        css = self.static("style.css")
        self.assertIn(".appearance:hover::after, .camview:hover::after", css)
        self.assertIn(".appearance button, .camview button { isolation: isolate; }", css)

    def test_the_geometry_finds_each_camera(self):
        # the same sums as camview.js, on the detector's side-by-side picture (1600 a tile, 16 px gaps) and a scaled copy
        def tiles(W, H):
            tw = (2 * W / 3 - H) * 48 / 37
            g = (W - 2 * tw) / 3
            return round(tw, 1), round(g, 1), round(H - 2 * g, 1)
        self.assertEqual(tiles(3248, 932), (1600.0, 16.0, 900.0))
        tw, g, th = tiles(960, 932 * 960 / 3248)
        self.assertAlmostEqual(tw, 1600 * 960 / 3248, delta=0.5)
        self.assertAlmostEqual(g, 16 * 960 / 3248, delta=0.5)


class RecordPage(base.AppTest):
    def admin(self):
        a = self.app.test_client()
        self.login(a, "admin@example.com", "adminpass1")
        return a

    def clip(self, w, h, plate="ABC1234"):
        r = self.api(self.app.test_client(), type="speeding", plate=plate, speed_kmh="30", image=base.JPEG,
                     video=mp4(w, h), detected_at=f"2026-11-10T10:{w % 60:02d}:00")
        return r.get_json()["id"]

    def test_both_cameras_go_across_the_page(self):
        admin = self.admin()
        wide, one = self.clip(3248, 932), self.clip(2304, 1296, plate="XYZ9876")
        page = admin.get(f"/admin/violations/{wide}").get_data(as_text=True)
        self.assertIn('<section class="panel evidence clip-wide">', page)
        self.assertEqual(page.count('id="clip"'), 1)
        self.assertLess(page.index('<section class="panel">\n    <h2>Details</h2>'), page.index("clip-wide"))
        self.assertIn("from both cameras", page)
        page = admin.get(f"/admin/violations/{one}").get_data(as_text=True)
        self.assertNotIn("clip-wide", page)
        self.assertEqual(page.count('id="clip"'), 1)
        self.assertLess(page.index('id="clip"'), page.index("<h2>Details</h2>"))      # in the photo's column

    def test_the_drivers_page_too(self):
        self.signup(self.app.test_client())                        # Juan Dela Cruz, ABC 1234
        with self.app.app_context():
            conn = db.get_db()
            conn.execute("UPDATE vehicles SET verified = 1")
            conn.commit()
        wide = self.clip(3248, 932)
        juan = self.app.test_client()
        self.login(juan, "juan@example.com", "password1")
        page = juan.get(f"/me/violations/{wide}").get_data(as_text=True)
        self.assertIn('<section class="panel evidence clip-wide">', page)
        self.assertEqual(page.count('id="clip"'), 1)

    def test_no_clip_or_an_unreadable_one_changes_nothing(self):
        with self.app.app_context():
            self.assertFalse(media.clip_wide(None))
            self.assertFalse(media.clip_wide(""))
            self.assertFalse(media.clip_wide("../../etc/passwd"))
            self.assertFalse(media.clip_wide("missing.mp4"))


if __name__ == "__main__":
    unittest.main()


class TelephotoCameraWording(base.AppTest):
    """The second camera is the telephoto one (it reads the plates): the status line names it so, as the pictures do.
    The detector still reports it as "plate camera"."""
    def test_the_status_line_names_the_telephoto_camera(self):
        from roadsense.admin import _device_status, friendly_details
        from roadsense import utils
        with self.app.app_context():
            db.set_setting("heartbeat_at", utils.now_str())
            db.set_setting("heartbeat_info", "15 fps, 0 sent, plate camera offline")
            db.set_setting("heartbeat_camera", "online")
            db.set_setting("heartbeat_mic", "online")
            status = _device_status()
        self.assertEqual(status["sentence"], "Camera and microphone connected; telephoto camera reconnecting")
        self.assertEqual(status["level"], "warn")
        self.assertEqual(friendly_details("15 fps, plate camera view not found"),
                         "15 fps · Telephoto camera can’t find its view")


class FullScreenShowsTheChosenCamera(unittest.TestCase):
    """Going into full screen and out, the player holds a still of the video while the window changes size and flies
    it back into place: it was drawn from the whole frame, so in All in One and Plate both cameras showed for a
    moment. The stills (and the tone sampled under the controls) now take the part of the picture on screen."""
    def test_the_stills_take_the_part_on_screen(self):
        root = os.path.join(os.path.dirname(__file__), "..", "roadsense", "static")
        with open(os.path.join(root, "player.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertIn("function shownPart(media) {", js)
        self.assertIn("getComputedStyle(media).objectViewBox", js)
        self.assertIn("g.drawImage(media, part.x, part.y, part.w, part.h, (c.width - w) / 2, (c.height - h) / 2, w, h)", js)
        self.assertIn('c.getContext("2d").drawImage(media, part.x, part.y, part.w, part.h, 0, 0, c.width, c.height)', js)
        self.assertIn("cx.drawImage(media, part.x, part.y, part.w, part.h, 0, 0, 64, 36)", js)
        self.assertNotIn("drawImage(media, 0, 0,", js)

"""Field problems, part 2: the camera stream, uploads, clips, the live view and plates (run with pytest)."""
import collections
import json
import logging
import os
import sys
import tempfile
import threading
import time
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from detector import resilience  # noqa: E402
from detector.video import FrameSource, StreamClock  # noqa: E402

FPS = 15.0


def feed(clock, frames):
    """frames: [(arrival, pts)] -> [t or None]"""
    return [clock.stamp(a, p) for a, p in frames]


class FrameTimesFromTheCamerasOwnClock(unittest.TestCase):
    def test_a_steady_stream_keeps_its_spacing(self):
        c = StreamClock()
        frames = [(100 + 0.25 + k / FPS + 0.004 * ((k * 7) % 5), 1 + k / FPS) for k in range(60)]   # some jitter
        t = [x for x in feed(c, frames) if x is not None]
        # once the quickest frame has been seen (within the first few), the spacing is exact; before that it is
        # off by no more than the jitter itself, as arrival times always are
        self.assertTrue(np.allclose(np.diff(t[8:]), 1 / FPS, atol=1e-6))
        self.assertTrue(np.allclose(np.diff(t), 1 / FPS, atol=0.017))
        self.assertTrue(all(ti <= a + 1e-9 for ti, (a, _) in zip(t, frames[1:])))

    def test_frames_that_waited_in_the_network_get_their_true_times(self):
        """The laptop was busy for 1.2 s; 18 frames then arrive within 70 ms. Measured that way a car doing
        20 km/h would seem to do far more; with the camera's times the spacing stays 1/15 s."""
        c = StreamClock()
        frames = [(100 + k / FPS, 1 + k / FPS) for k in range(40)]
        stall_end = frames[-1][0] + 1.2
        frames += [(stall_end + 0.004 * j, 1 + (40 + j) / FPS) for j in range(18)]
        frames += [(stall_end + 0.07 + j / FPS, 1 + (58 + j) / FPS) for j in range(20)]
        t = np.array([x for x in feed(c, frames) if x is not None])
        self.assertTrue(np.allclose(np.diff(t), 1 / FPS, atol=1e-6), np.diff(t).min())
        self.assertTrue(c.use_pts)

    def test_the_old_burst_at_the_start_of_a_connection_is_dropped(self):
        c = StreamClock()
        frames = [(50 + 0.005 * k, 0.3 + k / FPS) for k in range(30)]              # 2 s of old frames at once
        frames += [(frames[-1][0] + (k + 1) / FPS, 0.3 + (30 + k) / FPS) for k in range(30)]
        out = feed(c, frames)
        self.assertTrue(all(x is None for x in out[:30]))
        kept = np.array([x for x in out if x is not None])
        self.assertGreaterEqual(len(kept), 29)
        self.assertTrue(np.allclose(np.diff(kept), 1 / FPS, atol=1e-6))

    def test_no_timestamps_means_arrival_times_as_before(self):
        c = StreamClock()
        arrivals = [10 + k / FPS for k in range(80)]
        t = feed(c, [(a, 0.0) for a in arrivals])
        self.assertEqual(t, arrivals)
        self.assertFalse(c.use_pts)

    def test_timestamps_that_restart_do_not_break_anything(self):
        c = StreamClock()
        frames = [(100 + k / FPS, 50 + k / FPS) for k in range(30)]
        frames += [(102 + k / FPS, 0.1 + k / FPS) for k in range(30)]               # the camera restarted its count
        t = [x for x in feed(c, frames) if x is not None]
        self.assertTrue(all(b > a for a, b in zip(t, t[1:])))
        self.assertTrue(all(ti <= a + 1e-9 for ti, (a, _) in zip(t, frames[1:])))

    def test_a_camera_clock_running_at_the_wrong_rate_is_not_trusted(self):
        c = StreamClock()
        frames = [(100 + k / FPS, 1 + 1.03 * k / FPS) for k in range(int(FPS * 300))]   # 3 % fast
        feed(c, frames)
        self.assertFalse(c.use_pts)

    def test_a_minute_of_slow_network_is_not_mistaken_for_a_bad_clock(self):
        c = StreamClock()
        frames = []
        for k in range(int(FPS * 400)):
            late = 0.8 if 100 <= k / FPS <= 170 else 0.0                       # 70 s of an extra 0.8 s delay
            frames.append((100 + k / FPS + late, 1 + k / FPS))
        feed(c, frames)
        self.assertTrue(c.use_pts)


class FakeCap:
    def __init__(self, script):
        self.script = script      # list of "ok" / "fail" / "boom"
        self.i, self.pts = 0, 0.0

    def isOpened(self):
        return True

    def read(self):
        step = self.script[self.i] if self.i < len(self.script) else "stop"
        self.i += 1
        if step == "boom":
            raise RuntimeError("driver hiccup")
        if step in ("fail", "stop"):
            time.sleep(0.005)
            return False, None
        time.sleep(1 / 200)
        self.pts += 1 / FPS
        return True, np.zeros((4, 4, 3), np.uint8)

    def get(self, prop):
        return self.pts * 1000.0

    def set(self, *a):
        return True

    def release(self):
        pass


class CameraReconnects(unittest.TestCase):
    def test_lost_stream_is_reconnected_and_a_reader_error_does_not_kill_it(self):
        caps = [FakeCap(["ok"] * 5 + ["boom"]), FakeCap(["ok"] * 5 + ["fail"]), FakeCap(["ok"] * 400)]
        opened = []

        def opener():
            opened.append(1)
            return caps[min(len(opened), len(caps)) - 1]
        src = FrameSource("rtsp://cam/stream1", reconnect_delay=0.05, opener=opener)
        src.clock = None                       # arrival times: this test is about reconnecting
        buf = collections.deque()
        th = threading.Thread(target=src._reader, args=(buf,), daemon=True)
        th.start()
        deadline = time.monotonic() + 5
        while len(opened) < 3 and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.2)
        src.close()
        th.join(2)
        self.assertEqual(len(opened), 3)
        self.assertGreater(len(buf), 10)
        self.assertTrue(src.connected)
        # the moment it got the camera back counts as activity, and only gets older while connected
        self.assertIsNotNone(src.retry_activity())
        self.assertLess(src.retry_activity(), time.monotonic())

    def test_while_the_camera_is_away_the_reader_shows_it_is_still_trying(self):
        src = FrameSource("rtsp://cam/stream1", reconnect_delay=0.05, opener=lambda: FakeCap(["fail"] * 1000))
        buf = collections.deque()
        th = threading.Thread(target=src._reader, args=(buf,), daemon=True)
        th.start()
        time.sleep(0.4)
        tried = src.retry_activity()
        src.close()
        th.join(2)
        self.assertFalse(src.connected)
        self.assertIsNotNone(tried)
        self.assertLess(time.monotonic() - tried, 0.4)


class WatchdogKnowsTheCameraIsAway(unittest.TestCase):
    def test_a_reader_that_keeps_trying_is_not_restarted_and_the_web_is_told(self):
        exited, quiet = [], []
        tried = [time.monotonic()]

        def alive():
            tried[0] = time.monotonic()        # the reader keeps trying
            return tried[0]
        dog = resilience.FrameWatchdog(0.5, exit=exited.append, alive=alive, on_quiet=quiet.append,
                                       quiet_after_s=0.2, quiet_every_s=0.3, poll_s=0.05)
        time.sleep(1.2)
        dog.stop()
        self.assertEqual(exited, [])
        self.assertGreaterEqual(len(quiet), 2)

    def test_a_stuck_reader_is_restarted_and_a_stuck_clean_up_cannot_stop_that(self):
        exited = []
        dog = resilience.FrameWatchdog(0.3, on_stall=lambda: time.sleep(30), exit=exited.append,
                                       alive=lambda: None, finish_s=0.3, poll_s=0.05)
        time.sleep(1.2)
        dog.stop()
        self.assertEqual(exited, [3])


class OnlyOneDetector(unittest.TestCase):
    def test_a_second_detector_does_not_start(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "logs", "detector.lock")
            first, second = resilience.SingleInstance(path), resilience.SingleInstance(path)
            self.assertTrue(first.acquire())
            self.assertFalse(second.acquire())
            first.release()
            self.assertTrue(second.acquire())
            second.release()

    def test_the_supervisor_does_not_keep_starting_a_second_one(self):
        with tempfile.TemporaryDirectory() as d:
            script = os.path.join(d, "s.py")
            with open(script, "w") as fh:
                fh.write(f"import sys; sys.exit({resilience.ALREADY_RUNNING})")
            code = resilience.supervise([], script, log_folder=os.path.join(d, "logs"), min_wait_s=0.01)
            self.assertEqual(code, resilience.ALREADY_RUNNING)


class NoGraphicsCard(unittest.TestCase):
    def test_runs_on_the_processor_instead_of_failing_every_frame(self):
        self.assertEqual(resilience.pick_device("0", cuda_available=False), "cpu")
        self.assertEqual(resilience.pick_device("0", cuda_available=True), "0")
        self.assertEqual(resilience.pick_device("cpu", cuda_available=False), "cpu")


class Response:
    def __init__(self, code, body=None, text=""):
        self.status_code, self._body, self.text = code, body, text
        self.ok = 200 <= code < 300

    def json(self):
        if self._body is None:
            raise ValueError("not json")
        return self._body


class Outbox(unittest.TestCase):
    def client(self, d):
        from detector.api_client import ApiClient
        return ApiClient("http://127.0.0.1:9", "k", outbox_dir=os.path.join(d, "out"))

    def test_a_damaged_record_is_set_aside_and_the_rest_still_go(self):
        with tempfile.TemporaryDirectory() as d:
            c = self.client(d)
            c._enqueue({"type": "speeding", "n": 1}, b"\xff\xd8\xff")
            time.sleep(0.02)
            with open(os.path.join(c.outbox, "00000000-broken.json"), "w") as fh:
                fh.write('{"type": "speed')              # the power went off while it was written
            time.sleep(0.02)
            c._enqueue({"type": "speeding", "n": 2}, None)
            sent = []
            c._post_violation = lambda fields, *a: sent.append(fields["n"]) or Response(201)
            self.assertEqual(c.flush_outbox(), 2)
            self.assertEqual(sent, [1, 2])                 # oldest first
            self.assertEqual(c.pending(), [])
            self.assertIn("00000000-broken.json", os.listdir(c.rejected_dir))

    def test_records_are_written_whole_or_not_at_all(self):
        with tempfile.TemporaryDirectory() as d:
            c = self.client(d)
            with open(os.path.join(c.outbox, "x.json.part"), "w") as fh:
                fh.write("{")
            c._enqueue({"type": "honking"}, b"\xff\xd8\xff", video=b"....ftyp", audio=b"RIFF")
            names = os.listdir(c.outbox)
            self.assertEqual(len(c.pending()), 1)
            self.assertFalse(any(n.endswith(".part") and n != "x.json.part" for n in names))

    def test_a_full_disk_keeps_the_record_in_the_log(self):
        with tempfile.TemporaryDirectory() as d:
            c = self.client(d)
            c.outbox = os.path.join(d, "missing", "folder")
            with self.assertLogs("roadsense.api", logging.ERROR) as logs:
                self.assertIsNone(c._stash({"type": "speeding", "speed_kmh": "31.0"}, b"x", c.outbox))
            self.assertIn("31.0", "\n".join(logs.output))

    def test_a_page_that_is_not_the_web_system_is_not_a_crash(self):
        import requests
        with tempfile.TemporaryDirectory() as d:
            c = self.client(d)
            orig = requests.get
            try:
                requests.get = lambda *a, **k: Response(200, None, "<html>Wi-Fi login</html>")
                self.assertIsNone(c.config())
                self.assertIsNone(c.plates())
                requests.get = lambda *a, **k: Response(200, {"something": "else"})
                self.assertIsNone(c.config())
                self.assertIsNone(c.plates())
            finally:
                requests.get = orig


class Clips(unittest.TestCase):
    def test_a_resolution_change_in_the_middle_of_a_clip_still_makes_a_video(self):
        from detector.clips import ClipRecorder
        rec = ClipRecorder(before_s=2, after_s=1, width=640)
        if not rec.ready:
            self.skipTest("ffmpeg not available")
        got = []
        for k in range(30):
            shape = (360, 640, 3) if k < 15 else (270, 480, 3)     # the camera was switched to a smaller stream
            rec.add(np.full(shape, k * 8, np.uint8), 1000 + k / 15)
        rec.request(1000 + 1.5, got.append)
        for k in range(30, 50):
            rec.add(np.full((270, 480, 3), 50, np.uint8), 1000 + k / 15)
        rec.close()
        self.assertTrue(got and got[0] and got[0][4:8] == b"ftyp")

    def test_the_clock_going_back_finishes_waiting_clips_and_frees_memory(self):
        from detector.clips import ClipRecorder
        rec = ClipRecorder(before_s=2, after_s=3)
        rec.audio_on = True
        got = []
        for k in range(30):
            rec.add(np.zeros((90, 160, 3), np.uint8), 5000 + k / 12)
            rec.add_audio(np.zeros(1600), 5000 + k * 0.1)
        rec.request(5002.0, lambda v, a: got.append((v, a)), with_audio=True)
        rec.add(np.zeros((90, 160, 3), np.uint8), 4000.0)            # the clock went back 1000 s
        rec.add_audio(np.zeros(1600), 4000.0)
        rec.close()
        self.assertEqual(len(got), 1)
        self.assertLessEqual(len(rec._frames), 1)
        self.assertEqual(len(rec._audio), 1)


class LiveFeedLetsGoOfStalledViewers(unittest.TestCase):
    def test_a_viewer_that_stops_reading_is_timed_out(self):
        from detector.live import LiveFeed
        feed = LiveFeed(port=0)
        try:
            handler = feed.server.RequestHandlerClass
            self.assertTrue(handler.timeout and handler.timeout <= 30)
            self.assertEqual(feed.server.allow_reuse_address, os.name != "nt")
        finally:
            feed.close()


class PlateTroubleNeverStopsSpeeds(unittest.TestCase):
    def test_a_failing_plate_reader_only_skips_the_reading(self):
        from detector.plates.reader import PlateReader

        class Broken:
            def candidates(self, image, max_n=3):
                raise RuntimeError("CUDA error: an illegal memory access")
        r = PlateReader(Broken(), ocr=None, every_n_frames=1)
        img = np.zeros((720, 1280, 3), np.uint8)
        logging.getLogger("roadsense.plates").disabled = True
        try:
            for _ in range(3):
                r.observe(1, img, (100, 100, 500, 400))       # must not raise
        finally:
            logging.getLogger("roadsense.plates").disabled = False
        self.assertEqual(r.result(1), (None, None))


class PhotoTroubleNeverLosesTheViolation(unittest.TestCase):
    def test_sent_without_a_photo(self):
        from detector.pipeline import Pipeline
        from detector.speed import SpeedReading
        sent = []

        class Sender:
            def send_violation(self, fields, jpeg, video=None, audio=None):
                sent.append((fields, jpeg))
                return "sent"
        p = Pipeline(tracker=None, estimator=None, sender=Sender(), speed_limit_kmh=10)

        def broken(*a, **k):
            raise MemoryError("no memory for the picture")
        p._evidence = broken
        from datetime import datetime
        logging.getLogger("roadsense").disabled = True
        try:
            p._report(SpeedReading(7, True, "ok", speed_kmh=23.0), datetime(2026, 11, 27, 9, 0))
        finally:
            logging.getLogger("roadsense").disabled = False
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0]["speed_kmh"], "23.0")
        self.assertIsNone(sent[0][1])


class OnlyTheExternalMicrophone(unittest.TestCase):
    """The AT2020USB-X at the gate is the only microphone used. The laptop's own one never is."""

    def setUp(self):
        from test_field import FakeSD
        self.sd = FakeSD()
        self._saved = sys.modules.get("sounddevice")
        sys.modules["sounddevice"] = self.sd
        self.listener = None

    def tearDown(self):
        if self.listener:
            self.listener.stop()
        if self._saved is not None:
            sys.modules["sounddevice"] = self._saved
        else:
            sys.modules.pop("sounddevice", None)

    def wait_for(self, cond, timeout=6.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return True
            time.sleep(0.05)
        return False

    def test_unplugged_at_start_the_laptop_microphone_is_not_used_and_it_waits(self):
        from detector.audio import AudioListener, HornDetector
        self.sd.devices[1]["present"] = False         # the AT2020USB-X is not plugged in
        self.sd.default_index = 0                      # so Windows' default is the laptop's microphone
        self.listener = AudioListener(HornDetector(16000))
        with self.assertLogs("roadsense.audio", "WARNING") as logs:
            self.listener.start()                      # does not fail: it waits for the microphone
        self.assertIn("not plugged in", "\n".join(logs.output))
        time.sleep(1.5)
        self.assertEqual(self.sd.opened, [])           # nothing was opened, least of all the laptop microphone
        self.assertFalse(self.listener.active)
        self.sd.devices[1]["present"] = True           # plugged in
        self.assertTrue(self.wait_for(lambda: self.listener.active))
        self.assertTrue(all(s.device == 1 for s in self.sd.opened))

    def test_the_laptop_microphone_is_refused_even_when_chosen_by_number(self):
        from detector.audio import external_microphone
        self.sd.devices[0]["name"] = "Microphone Array (Intel\u00ae Smart Sound Technology)"
        with self.assertRaises(RuntimeError):
            external_microphone(self.sd, 0)
        self.assertEqual(external_microphone(self.sd, None), (1, "AT2020USB-X"))
        self.assertEqual(external_microphone(self.sd, 1), (1, "AT2020USB-X"))

    def test_laptop_and_webcam_microphones_are_recognised(self):
        from detector.audio import is_built_in_microphone
        for name in ("Microphone Array (Realtek(R) Audio)", "Microphone Array (Intel\u00ae Smart Sound Technology "
                     "for Digital Microphones)", "Microphone (HD Webcam)", "Stereo Mix (Realtek(R) Audio)"):
            self.assertTrue(is_built_in_microphone(name), name)
        self.assertFalse(is_built_in_microphone("Microphone (AT2020USB-X)"))


class LiveFeedWithSound(unittest.TestCase):
    def test_picture_and_sound_are_recorded_together_and_can_be_rewound(self):
        from detector.livestream import LiveStream
        with tempfile.TemporaryDirectory() as d:
            ls = LiveStream(folder=d, fps=12, size=(320, 180), audio_lag_s=0.0, dvr_minutes=0.1, segment_s=1)
            if not ls.ready:
                self.skipTest("ffmpeg not available")
            ls.start()
            t0 = time.monotonic()
            while time.monotonic() - t0 < 6.5:
                ls.add_frame(np.full((360, 640, 3), 90, np.uint8))
                ls.add_audio(np.zeros(533, np.float32), time.time())
                time.sleep(1 / 30)
            ls.stop()
            with open(os.path.join(d, "live.m3u8")) as fh:
                playlist = fh.read()
            self.assertIn("#EXT-X-PROGRAM-DATE-TIME", playlist)          # the clock time shown while rewinding
            segments = [f for f in os.listdir(d) if f.endswith(".ts")]
            self.assertTrue(3 <= len(segments) <= 8, segments)             # old pieces are deleted
            import subprocess
            from detector.clips import ffmpeg_path
            # (the one before the last: the last can be cut short when the feed is stopped on a busy computer)
            probe = subprocess.run([ffmpeg_path(), "-hide_banner", "-i", os.path.join(d, sorted(segments)[-2])],
                                   capture_output=True, text=True).stderr
            self.assertIn("Video: h264", probe)
            self.assertIn("Audio: aac", probe)

    def test_the_last_runs_stream_is_never_served(self):
        # Starting, the detector's video server is up at once but its new stream only once the models are loaded:
        # a page opened meanwhile played the last run's minutes, came to their end and stood still, "connected".
        import urllib.error
        import urllib.request
        from detector.live import LiveFeed
        from detector.livestream import LiveStream
        with tempfile.TemporaryDirectory() as d:
            for name in ("live.m3u8", "seg_100.ts"):
                with open(os.path.join(d, name), "w") as fh:
                    fh.write("#EXTM3U\n#EXT-X-ENDLIST\n" if name.endswith("m3u8") else "old")
            ls = LiveStream(folder=d, size=None)
            if not ls.ready:
                self.skipTest("ffmpeg not available")
            ls.start()
            try:
                self.assertEqual(sorted(os.listdir(d)), [], "the last run's files are taken away at once")
                feed = LiveFeed(port=0, stream_folder=d)
                feed.stream_ready = lambda: ls.running
                with open(os.path.join(d, "live.m3u8"), "w") as fh:
                    fh.write("#EXTM3U\n")
                with self.assertRaises(urllib.error.HTTPError) as caught:   # no playlist until the stream runs
                    urllib.request.urlopen(f"http://127.0.0.1:{feed.server.server_port}/live/live.m3u8", timeout=5)
                self.assertEqual(caught.exception.code, 404)
                ls.running = True
                body = urllib.request.urlopen(f"http://127.0.0.1:{feed.server.server_port}/live/live.m3u8", timeout=5).read()
                self.assertEqual(body, b"#EXTM3U\n")
                feed.server.shutdown()
            finally:
                ls.running = False
                ls.stop()

    def test_a_lighter_copy_for_online_viewers(self):
        # the laptop gets the camera's own picture in 1-second pieces; online viewers a smaller copy in 2-second
        # pieces (fewer, lighter trips through the internet), made by the same ffmpeg so both stay in step
        import glob
        import subprocess
        from detector.livestream import LiveStream
        with tempfile.TemporaryDirectory() as d:
            ls = LiveStream(folder=d, fps=12, size=(640, 360), dvr_minutes=0.5, segment_s=1, encoder="cpu",
                            online_width=320, online_crf=30, online_segment_s=2)
            if not ls.ready:
                self.skipTest("ffmpeg not available")
            ls.start()
            t0, w0, n = time.monotonic(), time.time(), 0
            rng = np.random.default_rng(1)
            while time.monotonic() - t0 < 6.5:
                ls.add_frame(rng.integers(0, 255, (360, 640, 3), dtype=np.uint8), time.monotonic())
                while n / 16000 < time.monotonic() - t0:
                    ls.add_audio(np.zeros(512, np.float32), w0 + n / 16000)
                    n += 512
                time.sleep(1 / 15)
            ls.stop()
            for sub, width, piece in (("", 640, 1.0), ("online", 320, 2.0)):
                folder = os.path.join(d, sub)
                self.assertTrue(os.path.exists(os.path.join(folder, "live.m3u8")), sub)
                segs = sorted(glob.glob(os.path.join(folder, "seg_*.ts")))
                self.assertGreaterEqual(len(segs), 2, sub)
                probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries",
                                        "stream=width:format=duration", "-of", "csv=p=0", segs[0]],
                                       capture_output=True, text=True)
                if probe.returncode:
                    continue
                vals = probe.stdout.split()
                self.assertEqual(int(vals[0]), width, sub)
                self.assertAlmostEqual(float(vals[-1]), piece, delta=0.2)

    def test_the_sound_waits_for_the_camera_and_starts_with_the_picture(self):
        # The camera's picture of a clap arrives 1.5 s after the microphone heard it. With video_lag_s 1.5 the feed
        # has them together, and its sound track starts with the picture (Chrome refused a feed whose sound started
        # seconds after its picture, and then the page showed the picture without sound).
        import subprocess
        from detector.livestream import LiveStream
        from detector.clips import ffmpeg_path
        lag, claps = 1.5, (2.5, 4.5)
        with tempfile.TemporaryDirectory() as d:
            ls = LiveStream(folder=d, fps=12, size=(320, 180), audio_lag_s=lag, dvr_minutes=0.5, segment_s=1, encoder="cpu")
            if not ls.ready:
                self.skipTest("ffmpeg not available")
            t0, w0, n, rate, blk = time.monotonic(), time.time(), 0, 16000, 512
            ls.start()
            while time.monotonic() - t0 < 9.0:
                el = time.monotonic() - t0
                white = any(c <= el - lag < c + 0.25 for c in claps)
                ls.add_frame(np.full((180, 320, 3), 255 if white else 0, np.uint8), time.monotonic())
                while (n + blk) / rate <= el:
                    s = np.zeros(blk, np.float32)
                    for c in claps:
                        a, b = max(int(c * rate) - n, 0), min(int((c + 0.1) * rate) - n, blk)
                        if a < b:
                            s[a:b] = 0.8
                    ls.add_audio(s, w0 + n / rate)
                    n += blk
                time.sleep(1 / 30)
            ls.stop()
            segs = sorted((f for f in os.listdir(d) if f.endswith(".ts")), key=lambda f: int(f[4:-3]))
            whole = os.path.join(d, "whole.ts")
            with open(whole, "wb") as out:
                for f in segs:
                    with open(os.path.join(d, f), "rb") as fh:
                        out.write(fh.read())
            exe = ffmpeg_path()
            info = subprocess.run([exe, "-hide_banner", "-i", whole], capture_output=True, text=True).stderr
            start = float(info.split("start: ")[1].split(",")[0])
            pic = np.frombuffer(subprocess.run([exe, "-v", "error", "-i", whole, "-f", "rawvideo", "-pix_fmt", "gray",
                                                "-s", "32x18", "-"], capture_output=True).stdout, np.uint8)
            bright = pic.reshape(-1, 32 * 18).mean(1) > 128
            fps = len(bright) / (len(bright) / 12.0)
            flashes = [i / fps for i in range(1, len(bright)) if bright[i] and not bright[i - 1]]
            snd = np.abs(np.frombuffer(subprocess.run([exe, "-v", "error", "-i", whole, "-map", "0:a", "-f", "s16le",
                                                       "-ac", "1", "-ar", "16000", "-"], capture_output=True).stdout,
                                       np.int16).astype(float))
            loud = np.where(snd > 8000)[0] / 16000.0
            clicks = [x for i, x in enumerate(loud) if i == 0 or x - loud[i - 1] > 1.0]
            self.assertEqual(len(flashes), 2, (flashes, clicks))
            self.assertEqual(len(clicks), 2, (flashes, clicks))
            for f, c in zip(flashes, clicks):
                self.assertLess(abs(f - c), 0.2, (flashes, clicks))       # the clap heard as it is seen
            streams = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,start_time",
                                      "-of", "csv=p=0", whole], capture_output=True, text=True)
            if streams.returncode == 0:
                times = [float(x.split(",")[1]) for x in streams.stdout.split() if x.count(",") == 1]
                self.assertLess(max(times) - min(times), 0.2, (start, streams.stdout))   # sound starts with picture

    def test_a_camera_that_is_away_shows_a_card_and_the_sound_never_stops(self):
        from detector.livestream import LiveStream
        ls = LiveStream(folder=tempfile.mkdtemp(), fps=12, size=(320, 180), exe="ffmpeg")
        card = ls.as_bgr(ls._picture(time.monotonic()))
        self.assertLess(int(card.max()), 40)                                 # a dark frame, no words written into it
        ls.add_frame(np.full((360, 640, 3), 200, np.uint8), time.monotonic() - 10)
        ls._added -= 10                                                      # and nothing since, for 10 s
        dimmed = ls.as_bgr(ls._picture(time.monotonic()))
        self.assertEqual(int(dimmed.max()), int(dimmed.min()))               # the last picture, evenly dimmed
        self.assertLess(int(dimmed.max()), 80)
        start, pos = time.monotonic() - 2.0, [0]
        out = ls._take_sound(start, pos)                                     # no microphone for 2 s: silence
        self.assertGreater(len(out), 16000 * 1.5)
        self.assertEqual(int(np.abs(out).max()), 0)

    def test_a_detector_running_behind_the_camera_still_shows_a_clear_picture(self):
        # At about 5 pictures a second the detector can fall seconds behind the camera. Its pictures still come, so
        # they are shown as they are (a little later), never dimmed as if the camera were away.
        from detector.livestream import LiveStream
        ls = LiveStream(folder=tempfile.mkdtemp(), fps=12, size=(320, 180), exe="ffmpeg")
        for n in range(20):
            ls.add_frame(np.full((360, 640, 3), 200, np.uint8), time.monotonic() - 4.0 + n * 0.01)
        shown = ls.as_bgr(ls._picture(time.monotonic() - ls.render_delay_s))
        self.assertLessEqual(abs(int(shown.min()) - 200), 1)                # (kept as YUV: within a step)
        self.assertGreater(ls._behind, 3.0)
        # the sound waits for the picture: a block heard now goes out about 4 s later, at the clock's pace
        start, pos = time.monotonic(), [0]
        ls.add_audio(np.full(1600, 0.5, np.float32))
        first = ls._take_sound(start, pos)
        self.assertTrue(first is None or int(np.abs(first).max()) == 0)     # not yet
        self.assertEqual(len(ls._sound), 1)
        ls._sound.clear()
        ls.add_audio(np.full(1600, 0.5, np.float32), time.time() - 6.0)     # heard 6 s ago: its turn has come
        out = ls._take_sound(time.monotonic() - 8.0, [0])
        self.assertGreater(int(np.abs(out).max()), 0)
        self.assertEqual(len(ls._sound), 0)

    def test_the_stream_is_served_only_to_the_roadsense_page(self):
        import urllib.request
        from detector.live import LiveFeed, origin_allowed
        self.assertTrue(origin_allowed("http://127.0.0.1:5000", "localhost:5001"))
        self.assertTrue(origin_allowed("http://localhost:5000", "localhost:5001"))
        self.assertTrue(origin_allowed("http://gate-laptop:5000", "gate-laptop:5001"))
        self.assertFalse(origin_allowed("https://evil.example", "localhost:5001"))
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "live.m3u8"), "w") as fh:
                fh.write("#EXTM3U\n")
            feed = LiveFeed(port=0, stream_folder=d)
            port = feed.server.server_port
            try:
                req = urllib.request.Request(f"http://127.0.0.1:{port}/live/live.m3u8",
                                             headers={"Origin": "http://127.0.0.1:5000"})
                with urllib.request.urlopen(req) as r:
                    self.assertEqual(r.headers["Access-Control-Allow-Origin"], "http://127.0.0.1:5000")
                    self.assertIn("mpegurl", r.headers["Content-Type"])
                req = urllib.request.Request(f"http://127.0.0.1:{port}/live/live.m3u8",
                                             headers={"Origin": "https://evil.example"})
                with urllib.request.urlopen(req) as r:
                    self.assertIsNone(r.headers["Access-Control-Allow-Origin"])
                for bad in ("/live/../detector_config.json", "/live/x.json", "/live/%2e%2e/a.ts"):
                    with self.assertRaises(Exception):
                        urllib.request.urlopen(f"http://127.0.0.1:{port}{bad}")
            finally:
                feed.close()


class StatusReport(unittest.TestCase):
    def test_camera_and_microphone_go_to_the_web_system_separately(self):
        got = []

        class Client:
            def heartbeat(self, info, camera=None, mic=None):
                got.append((info, camera, mic))
        net = resilience.BackgroundClient(Client())
        net.heartbeat("12 fps, 0 sent", camera="online", mic="offline")
        net.drain(2)
        self.assertEqual(got, [("12 fps, 0 sent", "online", "offline")])

    def test_the_client_sends_them(self):
        import requests
        from detector.api_client import ApiClient
        sent = []
        orig = requests.post
        try:
            requests.post = lambda url, json=None, **k: sent.append(json) or Response(200, {})
            with tempfile.TemporaryDirectory() as d:
                ApiClient("http://127.0.0.1:9", "k", os.path.join(d, "o")).heartbeat("x", camera="offline", mic="off")
        finally:
            requests.post = orig
        self.assertEqual(sent, [{"info": "x", "camera": "offline", "mic": "off"}])

    def test_the_horn_models_own_bar_goes_with_it(self):
        # (Settings shows it as the Horn Confidence it starts from, instead of a blank)
        got = []

        class Client:
            def heartbeat(self, info, camera=None, mic=None, horn_min_score=None):
                got.append((info, horn_min_score))
        net = resilience.BackgroundClient(Client())
        net.heartbeat("12 fps", camera="online", mic="online", horn_min_score=0.62)
        net.drain(2)
        net.heartbeat("12 fps", camera="online", mic="online")          # no sound model: nothing about it
        net.drain(2)
        self.assertEqual(got, [("12 fps", 0.62), ("12 fps", None)])
        import requests
        from detector.api_client import ApiClient
        sent, orig = [], requests.post
        try:
            requests.post = lambda url, json=None, **k: sent.append(json) or Response(200, {})
            with tempfile.TemporaryDirectory() as d:
                ApiClient("http://127.0.0.1:9", "k", os.path.join(d, "o")).heartbeat("x", camera="online", mic="online",
                                                                                     horn_min_score=0.6234)
        finally:
            requests.post = orig
        self.assertEqual(sent[0]["horn_min_score"], 0.623)


class HeartbeatsNeverWaitForUploads(unittest.TestCase):
    """A violation's video taking minutes to upload must not make the website think the detector stopped."""
    def test_a_heartbeat_goes_out_while_a_slow_upload_runs(self):
        import threading
        got, release = [], threading.Event()

        class Client:
            def send_violation(self, fields, jpeg, video=None, audio=None):
                release.wait(5)                     # a long upload
                return "sent"

            def heartbeat(self, info, camera=None, mic=None):
                got.append((info, camera))
        net = resilience.BackgroundClient(Client())
        net.send_violation({"type": "speeding"}, b"jpeg", video=b"v")
        time.sleep(0.1)
        net.heartbeat("12 fps", camera="online", mic="online")
        deadline = time.monotonic() + 2
        while not got and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(got, [("12 fps", "online")])     # while the upload is still running
        release.set()
        self.assertTrue(net.drain(5))

    def test_the_reader_knows_when_the_camera_last_sent_a_picture(self):
        from detector.video import FrameSource
        src = FrameSource("rtsp://example/stream")
        self.assertIsNone(src.picture_age())
        src._last_picture = time.monotonic() - 3
        self.assertAlmostEqual(src.picture_age(), 3, delta=0.5)


class CameraBackAfterALongOutage(unittest.TestCase):
    def test_the_watchdog_does_not_restart_the_detector_just_as_the_picture_returns(self):
        """The camera was away for a minute; the reader reconnects; the first picture is still on its way to
        the main loop. That moment must not look like a stuck program."""
        exited = []
        src = FrameSource("rtsp://cam/stream1")
        dog = resilience.FrameWatchdog(0.6, exit=exited.append, alive=src.retry_activity, poll_s=0.05)
        dog._last = time.monotonic() - 60                  # the main loop's last picture: a minute ago
        src._retrying_at = time.monotonic()                # the reader just got the camera back
        src.connected = True
        time.sleep(0.3)
        self.assertEqual(exited, [])
        time.sleep(0.8)                                     # and then nothing reached the main loop: stuck
        dog.stop()
        self.assertEqual(exited, [3])


if __name__ == "__main__":
    unittest.main()


class TheGraphicsCardIsNamedInTheLog(unittest.TestCase):
    """At start-up the log says which graphics card the models run on (the RTX, with the laptop in Optimus mode)."""

    class FakeTorch:
        class cuda:
            @staticmethod
            def get_device_name(i):
                return ["NVIDIA GeForce RTX 4050 Laptop GPU"][i]

    def test_the_card_for_device_0(self):
        from detector import resilience
        self.assertEqual(resilience.gpu_name("0", self.FakeTorch), "NVIDIA GeForce RTX 4050 Laptop GPU")
        self.assertEqual(resilience.gpu_name("cuda:0", self.FakeTorch), "NVIDIA GeForce RTX 4050 Laptop GPU")

    def test_none_on_the_processor_or_when_it_cannot_tell(self):
        from detector import resilience
        self.assertIsNone(resilience.gpu_name("cpu", self.FakeTorch))
        self.assertIsNone(resilience.gpu_name("5", self.FakeTorch))       # (no such card: nothing, no crash)


class TheLiveFeedIsEncodedOffTheProcessorWhenItCan(unittest.TestCase):
    """The live feed is encoded on Intel Quick Sync when it works ("auto"), on NVENC only when asked for, and
    otherwise, or after an encoder stops mid-run, on the processor as before."""

    def setUp(self):
        from detector import livestream
        self.L = livestream
        self.saved = dict(livestream._WORKS)

    def tearDown(self):
        self.L._WORKS.clear()
        self.L._WORKS.update(self.saved)

    def works(self, qsv, nvenc):
        self.L._WORKS[("fake-ffmpeg", "qsv")] = qsv
        self.L._WORKS[("fake-ffmpeg", "nvenc")] = nvenc

    def test_auto_is_quick_sync_and_never_nvenc(self):
        self.works(True, True)
        args = self.L.LiveStream("live", exe="fake-ffmpeg")._video_args(24)
        self.assertEqual(args[:2], ["-c:v", "h264_qsv"])
        self.assertIn("-forced_idr", args)                        # a key picture starts every piece of the feed
        self.works(False, True)
        self.assertEqual(self.L.LiveStream("live", exe="fake-ffmpeg")._video_args(24)[:2], ["-c:v", "libx264"])

    def test_nvenc_only_when_asked_for(self):
        self.works(True, True)
        self.assertEqual(self.L.LiveStream("live", exe="fake-ffmpeg", encoder="nvenc")._video_args(24)[:2], ["-c:v", "h264_nvenc"])

    def test_the_processor_when_told_or_after_a_failure(self):
        self.works(True, True)
        self.assertEqual(self.L.LiveStream("live", exe="fake-ffmpeg", encoder="cpu")._video_args(24)[:2], ["-c:v", "libx264"])
        s = self.L.LiveStream("live", exe="fake-ffmpeg")
        s._failed.add("qsv")                                       # it stopped mid-run: the processor from then on
        self.assertEqual(s._video_args(24)[:2], ["-c:v", "libx264"])

    def test_an_ffmpeg_that_cannot_run_means_the_processor(self):
        self.assertFalse(self.L.encoder_works("/no/such/ffmpeg", "qsv"))
        self.assertFalse(self.L.nvenc_works("/no/such/ffmpeg"))


class TheModelsTakeTheirGraphicsMemoryFirst(unittest.TestCase):
    """At start-up every model warms up on a blank picture before the live feed's encoder (NVENC) starts, so they
    never run out of graphics memory; one that cannot warm up is logged, and the detector carries on."""

    def test_each_model_warms_once_and_a_failure_is_only_logged(self):
        from detector import resilience
        warmed = []

        class Good:
            def warm(self):
                warmed.append("good")

        class Bad:
            def warm(self):
                raise RuntimeError("CUDA error: out of memory")

        with self.assertLogs("roadsense", level="WARNING") as logs:
            resilience.warm_models([Good(), None, Bad(), Good()])
        self.assertEqual(warmed, ["good", "good"])
        self.assertIn("out of memory", "\\n".join(logs.output))

    def test_the_memory_on_the_card(self):
        from detector import resilience

        class FakeTorch:
            class cuda:
                @staticmethod
                def mem_get_info(i):
                    return 2 * 1024 ** 3, 6 * 1024 ** 3
        used, free = resilience.gpu_memory("0", FakeTorch)
        self.assertAlmostEqual(used, 4.0)
        self.assertAlmostEqual(free, 2.0)
        self.assertIsNone(resilience.gpu_memory("cpu", FakeTorch))


class TheDetectorStaysLiveWhenItFallsBehind(unittest.TestCase):
    """When the detector is slower than the camera, frames that waited more than max_frame_lag_s are skipped while
    a newer one is ready, so it (and the live feed drawn from it) stays close to what the camera sees now, instead
    of working through a queue seconds old. The newest frame is never skipped."""

    def _source(self, waiting):
        import collections
        from detector.video import FrameSource
        src = FrameSource("rtsp://example.invalid/stream", opener=lambda: None)
        src._reader = lambda buf: buf.extend(waiting)          # (the camera's frames, already waiting)
        return src

    def test_old_frames_are_skipped_but_never_the_newest(self):
        import time
        now = time.monotonic()
        src = self._source([(now - 3.0, "old1"), (now - 2.0, "old2"), (now - 0.2, "new1"), (now - 2.5, "newest")])
        gen = src._live_frames()
        got = [next(gen), next(gen)]
        src.close()
        self.assertEqual(got, ["new1", "newest"])     # (the last one is old too, but nothing newer is waiting)
        self.assertEqual(src.skipped, 2)

    def test_nothing_is_skipped_when_it_is_turned_off(self):
        import time
        now = time.monotonic()
        src = self._source([(now - 3.0, "a"), (now - 2.0, "b")])
        src.max_lag_s = 0
        gen = src._live_frames()
        got = [next(gen), next(gen)]
        src.close()
        self.assertEqual(got, ["a", "b"])


class RunDetectorOnlyCallsWhatTheLiveStreamHas(unittest.TestCase):
    """Every method run_detector.py calls on the live stream exists (a mismatch stopped the detector once)."""

    def test_every_stream_method_used_exists(self):
        import os
        import re
        from detector.livestream import LiveStream
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(here, "run_detector.py"), encoding="utf-8") as fh:
            used = set(re.findall(r"\bstream\.([a-z_]+)\(", fh.read()))
        self.assertTrue(used)
        for name in used:
            self.assertTrue(hasattr(LiveStream, name), f"LiveStream has no {name}()")

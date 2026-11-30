"""Field failures: what goes wrong at a real gate, simulated. Run:  python -m unittest tests.test_field -v

A microphone pulled out and plugged back in (and renumbered by Windows), a microphone that only runs at 48 kHz,
a muted microphone, a clipping one, a camera that was bumped, the computer clock jumping back, a crashing
detector that has to be started again, and camera passwords in the log."""
import logging
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from datetime import datetime, timedelta, timezone

import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from detector import resilience  # noqa: E402
from detector.audio import AudioListener, HornDetector, Resampler  # noqa: E402

SR = 16000
TZ = timezone(timedelta(hours=8))


def peak_hz(x, sr):
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    return float(np.fft.rfftfreq(len(x), 1.0 / sr)[int(np.argmax(spec))])


class ResamplingFromTheMicrophonesOwnRate(unittest.TestCase):
    def check(self, rate):
        t = np.arange(int(rate * 2)) / rate
        tone = (0.5 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
        r = Resampler(rate, SR)
        block = int(rate * 0.032)
        out = np.concatenate([r(tone[i:i + block]) for i in range(0, len(tone), block)])
        self.assertAlmostEqual(len(out), 2 * SR, delta=3)            # the same two seconds
        self.assertAlmostEqual(peak_hz(out[SR // 2:], SR), 440, delta=4)  # the same pitch
        # no clicks at the block joins: the converted tone is as smooth as a tone made at 16 kHz
        mid = out[SR // 2: SR + SR // 2]
        self.assertLess(float(np.max(np.abs(np.diff(mid)))), 0.5 * 2 * np.pi * 440 / SR * 1.15)
        whole = Resampler(rate, SR)(tone)
        n = min(len(whole), len(out))
        self.assertLess(float(np.max(np.abs(whole[100:n - 100] - out[100:n - 100]))), 1e-3)

    def test_48000(self):
        self.check(48000)

    def test_44100(self):
        self.check(44100)

    def test_a_horn_is_still_found_after_conversion(self):
        rate = 48000
        rng = np.random.default_rng(2)
        t = np.arange(int(rate * 6)) / rate
        sound = 0.003 * rng.standard_normal(len(t))
        on = (t > 2.0) & (t < 2.8)
        sound[on] += 0.3 * (np.sin(2 * np.pi * 420 * t[on]) + 0.5 * np.sin(2 * np.pi * 840 * t[on]))
        r, det, events = Resampler(rate, SR), HornDetector(SR), []
        block = int(rate * 0.032)
        for i in range(0, len(sound), block):
            out = r(sound[i:i + block].astype(np.float32))
            events += det.feed(out, i / rate)
        self.assertEqual(len(events), 1)
        self.assertAlmostEqual(events[0].start, 2.0, delta=0.15)


# -- a pretend sounddevice module: devices, streams, unplugging -----------------------------------------------

class FakeStream:
    def __init__(self, sd, samplerate, channels, dtype, blocksize, device, callback):
        dev = sd.devices[device if device is not None else sd.default_index]
        if dev is None or not dev["present"]:
            raise RuntimeError("PortAudioError: device unavailable")
        if dev["only_rate"] and samplerate != dev["only_rate"]:
            raise RuntimeError("PortAudioError: Invalid sample rate [PaErrorCode -9997]")
        self.sd, self.samplerate, self.blocksize, self.device, self.callback = sd, samplerate, blocksize, device, callback
        self.running = False
        sd.opened.append(self)

    def start(self):
        self.running = True
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        ti = types.SimpleNamespace(currentTime=0.0, inputBufferAdcTime=0.0)
        while self.running:
            dev = self.sd.devices[self.device if self.device is not None else self.sd.default_index]
            if not dev["present"]:            # unplugged: the driver simply stops calling back
                time.sleep(0.01)
                continue
            n = self.blocksize
            block = np.full((n, 1), self.sd.level, np.float32)
            self.callback(block, n, ti, None)
            time.sleep(n / self.samplerate)

    def stop(self):
        self.running = False

    def close(self):
        self.running = False


class FakeSD:
    def __init__(self):
        self.devices = [{"name": "Laptop microphone", "max_input_channels": 2, "default_samplerate": 48000,
                         "present": True, "only_rate": None},
                        {"name": "AT2020USB-X", "max_input_channels": 1, "default_samplerate": 48000,
                         "present": True, "only_rate": None}]
        self.default_index = 1
        self.opened = []
        self.level = 0.01

    def InputStream(self, **kw):  # noqa: N802 - same name as sounddevice
        return FakeStream(self, **kw)

    def query_devices(self, device=None, kind=None):
        if device is None and kind is None:     # like sounddevice: the position in the list is the device number
            return [d if d is not None and d["present"] else {"name": "", "max_input_channels": 0}
                    for d in self.devices]
        if device is None:
            device = self.default_index
        if isinstance(device, str):
            for d in self.devices:
                if d and d["name"] == device:
                    return d
            raise ValueError("no such device")
        d = self.devices[device]
        if d is None or not d["present"]:
            raise ValueError("no such device")
        return d

    def _terminate(self):
        pass

    def _initialize(self):
        pass


class MicrophoneInTheField(unittest.TestCase):
    def setUp(self):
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

    def make(self):
        self.listener = AudioListener(HornDetector(SR))
        self.listener.RECONNECT_AFTER_S = 0.5
        return self.listener

    def test_a_microphone_that_only_runs_at_48_khz_is_converted(self):
        self.sd.devices[1]["only_rate"] = 48000
        with self.assertLogs("roadsense.audio", "INFO") as logs:
            self.make().start()
            self.assertTrue(self.wait_for(lambda: self.listener.active))
        self.assertEqual(self.sd.opened[-1].samplerate, 48000)
        self.assertIsNotNone(self.listener._resampler)
        self.assertTrue(any("converted to 16000 Hz" in m for m in logs.output))

    def test_unplugged_and_plugged_back_in_with_a_new_number_reconnects(self):
        listener = self.make()
        listener.start()
        self.assertTrue(self.wait_for(lambda: listener.active))
        with self.assertLogs("roadsense.audio", "WARNING") as logs:
            self.sd.devices[1]["present"] = False                  # pulled out
            self.assertTrue(self.wait_for(lambda: not listener.active))
            # plugged into another port: Windows lists it under a new number
            mic = dict(self.sd.devices[1], present=True)
            self.sd.devices[1] = None
            self.sd.devices.append(mic)
            self.assertTrue(self.wait_for(lambda: listener.active))
        self.assertEqual(self.sd.opened[-1].device, 2)             # the same microphone, found by its name
        self.assertTrue(any("stopped sending sound" in m for m in logs.output))
        self.assertTrue(any("reconnected" in m for m in logs.output))

    def test_it_never_switches_to_another_microphone(self):
        listener = self.make()
        listener.start()
        self.assertTrue(self.wait_for(lambda: listener.active))
        self.sd.devices[1]["present"] = False
        time.sleep(1.5)
        self.assertFalse(listener.active)
        self.assertTrue(all(s.device != 0 for s in self.sd.opened))   # the laptop's own microphone is never used

    def test_a_muted_microphone_counts_as_off(self):
        listener = self.make()
        listener.SILENT_AFTER_S = 0.6
        listener.start()
        self.assertTrue(self.wait_for(lambda: listener.active))
        with self.assertLogs("roadsense.audio", "WARNING") as logs:
            self.sd.level = 0.0                                     # the touch mute: only zeros arrive
            self.assertTrue(self.wait_for(lambda: not listener.active))
            time.sleep(0.4)
        self.assertTrue(any("sends only silence" in m for m in logs.output))
        self.sd.level = 0.01
        self.assertTrue(self.wait_for(lambda: listener.active))

    def test_clipping_is_reported(self):
        listener = self.make()
        with self.assertLogs("roadsense.audio", "WARNING") as logs:
            listener._check_level(np.ones(512, np.float32))
        self.assertTrue(any("clipping" in m for m in logs.output))


# -- the camera was bumped ----------------------------------------------------------------------------------------

def scene(seed=4, w=1280, h=720):
    rng = np.random.default_rng(seed)
    img = np.full((h, w, 3), 120, np.uint8)
    for _ in range(260):                     # fence posts, windows, kerb stones: lots of fixed corners
        x, y = int(rng.integers(0, w - 60)), int(rng.integers(0, h - 60))
        cw, ch = int(rng.integers(10, 60)), int(rng.integers(10, 60))
        cv2.rectangle(img, (x, y), (x + cw, y + ch), tuple(int(c) for c in rng.integers(0, 255, 3)), -1)
    return img


def shifted(img, dx, dy):
    m = np.float32([[1, 0, dx], [0, 1, dy]])
    return cv2.warpAffine(img, m, (img.shape[1], img.shape[0]), borderMode=cv2.BORDER_REPLICATE)


class CameraMoved(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.cal = os.path.join(self.dir.name, "calibration.json")
        with open(self.cal, "w") as fh:
            fh.write("{}")

    def tearDown(self):
        self.dir.cleanup()

    def monitor(self):
        return resilience.CameraShiftMonitor(self.cal, every_s=0, need=3)

    def test_same_view_is_fine_and_a_reference_is_saved(self):
        m, img = self.monitor(), scene()
        for _ in range(5):
            m.check(img)
        self.assertFalse(m.moved)
        self.assertTrue(os.path.exists(m.ref_path))
        self.assertLess(m.last_shift, 0.005)

    def test_a_small_wobble_is_not_a_move(self):
        m, img = self.monitor(), scene()
        m.check(img)
        for _ in range(5):
            m.check(shifted(img, 4, 2))
        self.assertFalse(m.moved)

    def test_a_bumped_camera_is_noticed_after_a_few_checks_and_cleared_when_put_back(self):
        m, img = self.monitor(), scene()
        m.check(img)
        moved = shifted(img, 60, 25)
        m.check(moved)
        m.check(moved)
        self.assertFalse(m.moved)                  # one or two odd checks decide nothing
        with self.assertLogs("roadsense.resilience", "ERROR"):
            m.check(moved)
        self.assertTrue(m.moved)
        m.check(img)
        m.check(img)
        self.assertFalse(m.moved)

    def test_the_reference_is_kept_between_runs_and_renewed_after_a_recalibration(self):
        img = scene()
        self.monitor().check(img)
        later = self.monitor()                     # the next day: compares with yesterday's view
        for _ in range(3):
            later.check(shifted(img, 60, 25))
        self.assertTrue(later.moved)
        future = time.time() + 30
        os.utime(self.cal, (future, future))       # calibrated again with the camera where it is now
        again = self.monitor()
        for _ in range(4):
            again.check(shifted(img, 60, 25))
        self.assertFalse(again.moved)

    def test_a_picture_with_nothing_to_compare_decides_nothing(self):
        m = self.monitor()
        m.check(scene())
        for _ in range(4):
            m.check(np.zeros((720, 1280, 3), np.uint8))   # lens covered, or pitch dark
        self.assertFalse(m.moved)


# -- the clock and memory --------------------------------------------------------------------------------------

class _Det:
    def __init__(self, tid, box):
        self.track_id, self.box, self.conf, self.cls, self.name = tid, box, 0.9, 2, "car"


class _Tracker:
    def track(self, image):
        return [_Det(1, (100, 100, 400, 300))]


class _Estimator:
    def is_done(self, tid):
        return False

    def update(self, *a):
        return None

    def expire(self, t):
        return []

    def finalize_all(self):
        return []

    def live_speed(self, tid):
        return None


class _Sender:
    def send_violation(self, fields, jpeg, video=None, audio=None):
        return "sent"


class ClockAndMemory(unittest.TestCase):
    def pipeline(self):
        from detector.pipeline import Pipeline
        return Pipeline(_Tracker(), _Estimator(), _Sender(), parked_after_s=0)

    def test_only_a_few_frames_a_second_are_kept_for_horn_matching(self):
        p, img = self.pipeline(), np.zeros((40, 60, 3), np.uint8)
        start = datetime(2026, 11, 27, 8, 0, 0, tzinfo=TZ)
        for i in range(25 * 20):                       # 20 seconds at 25 frames a second
            p.process(img, i / 25.0, start + timedelta(seconds=i / 25.0))
        self.assertLessEqual(len(p._history), 90)      # about 11 s at 7 a second, not 275 frames
        self.assertGreaterEqual(len(p._history), 60)

    def test_the_clock_going_back_does_not_leave_old_pictures_forever(self):
        p, img = self.pipeline(), np.zeros((40, 60, 3), np.uint8)
        start = datetime(2026, 11, 27, 8, 0, 0, tzinfo=TZ)
        for i in range(100):
            p.process(img, i / 10.0, start + timedelta(seconds=i / 10.0))
        back = start - timedelta(minutes=5)            # Windows corrected the time
        with self.assertLogs("roadsense.pipeline", "WARNING"):
            p.process(img, 10.0, back)
        for i in range(1, 200):
            p.process(img, 10.0 + i / 10.0, back + timedelta(seconds=i / 10.0))
        self.assertLessEqual(len(p._history), 90)
        self.assertTrue(all(s <= (back + timedelta(seconds=20)).timestamp() for s, _, _ in p._history))


# -- the web system is slow or down ------------------------------------------------------------------------------

class SlowClient:
    """A web system that takes `delay` seconds per call (a dead Wi-Fi link times out like this)."""

    def __init__(self, delay=0.0):
        self.delay, self.calls, self.beats = delay, [], []

    def send_violation(self, fields, jpeg, video=None, audio=None):
        time.sleep(self.delay)
        self.calls.append(fields["n"])
        return "queued"

    def heartbeat(self, text):
        time.sleep(self.delay)
        self.beats.append(text)

    def flush_outbox(self):
        time.sleep(self.delay)
        return 0

    def config(self):
        return {"speed_limit_kmh": 15.0}

    def plates(self):
        return ["ABC 1234"]

    def pending(self):
        return []


class NetworkNeverHoldsUpTheCamera(unittest.TestCase):
    def test_sending_returns_at_once_and_keeps_the_order(self):
        slow = SlowClient(delay=0.3)
        net = resilience.BackgroundClient(slow)
        t0 = time.monotonic()
        for n in range(5):
            net.send_violation({"n": n}, b"jpeg")
        self.assertLess(time.monotonic() - t0, 0.1)          # the camera loop did not wait 1.5 s
        self.assertTrue(net.drain(5))
        self.assertEqual(slow.calls, [0, 1, 2, 3, 4])

    def test_heartbeats_do_not_pile_up_while_the_web_system_is_away(self):
        slow = SlowClient(delay=0.4)
        net = resilience.BackgroundClient(slow)
        for k in range(20):
            net.heartbeat(f"beat {k}")
            time.sleep(0.01)
        self.assertTrue(net.drain(5))
        self.assertLessEqual(len(slow.beats), 3)             # not 20 queued time-outs
        self.assertEqual(slow.beats[-1], "beat 19")          # the latest news is what arrives

    def test_settings_arrive_later_without_waiting(self):
        net = resilience.BackgroundClient(SlowClient(delay=0.2))
        net.refresh(True)
        self.assertIsNone(net.take_refresh())
        self.assertTrue(net.drain(5))
        self.assertEqual(net.take_refresh(), ({"speed_limit_kmh": 15.0}, ["ABC 1234"]))

    def test_a_failing_call_does_not_stop_the_uploader(self):
        class Broken(SlowClient):
            def send_violation(self, fields, jpeg, video=None, audio=None):
                if fields["n"] == 1:
                    raise ConnectionError("portal restarting")
                return super().send_violation(fields, jpeg)
        broken = Broken()
        net = resilience.BackgroundClient(broken)
        for n in range(3):
            net.send_violation({"n": n}, None)
        self.assertTrue(net.drain(5))
        self.assertEqual(broken.calls, [0, 2])


class FrozenCamera(unittest.TestCase):
    def test_no_pictures_means_finish_the_work_and_exit_for_a_restart(self):
        done, exited = [], []
        dog = resilience.FrameWatchdog(1.2, on_stall=lambda: done.append(1), exit=exited.append)
        for _ in range(8):                                    # pictures keep coming: nothing happens
            dog.beat()
            time.sleep(0.2)
        self.assertEqual(exited, [])
        time.sleep(2.6)                                       # then the stream freezes
        self.assertEqual(done, [1])
        self.assertEqual(exited, [3])

    def test_off_for_video_files(self):
        exited = []
        resilience.FrameWatchdog(0, exit=exited.append)
        time.sleep(1.2)
        self.assertEqual(exited, [])


class SpeedingHeldWhileTheCameraIsOff(unittest.TestCase):
    def test_measured_but_not_reported(self):
        from detector.pipeline import Pipeline
        sent = []

        class Sender:
            def send_violation(self, fields, jpeg, video=None, audio=None):
                sent.append(fields)
                return "sent"
        reading = types.SimpleNamespace(track_id=7, valid=True, speed_kmh=30.0, n_samples=10, distance_m=8.0, reason="")
        p = Pipeline(_Tracker(), _Estimator(), Sender(), speed_limit_kmh=10.0, parked_after_s=0)
        p.speed_hold_reason = "the camera has moved since it was calibrated"
        with self.assertLogs("roadsense.pipeline", "WARNING") as logs:
            p._handle(reading, datetime(2026, 11, 27, 8, 0, tzinfo=TZ), [])
        self.assertEqual(sent, [])
        self.assertEqual(p.stats["held"], 1)
        self.assertTrue(any("NOT reported" in m for m in logs.output))
        p.speed_hold_reason = None
        p._handle(reading, datetime(2026, 11, 27, 8, 0, tzinfo=TZ), [])
        self.assertEqual(len(sent), 1)


# -- keeping it running ----------------------------------------------------------------------------------------------

class KeepingItRunning(unittest.TestCase):
    def test_passwords_never_reach_the_log(self):
        self.assertEqual(resilience.hide_secrets("rtsp://admin:S3cret!@192.168.1.20:554/stream1"),
                         "rtsp://admin:***@192.168.1.20:554/stream1")
        rec = logging.LogRecord("x", logging.INFO, __file__, 1, "Opening %s", ("rtsp://u:p4ss@cam/stream1",), None)
        resilience.SecretFilter().filter(rec)
        self.assertNotIn("p4ss", rec.getMessage())

    def test_a_crashing_detector_is_started_again_and_a_normal_stop_ends_it(self):
        with tempfile.TemporaryDirectory() as d:
            counter = os.path.join(d, "runs.txt")
            script = os.path.join(d, "fake_detector.py")
            with open(script, "w") as fh:
                fh.write("import sys\n"
                         f"p = {counter!r}\n"
                         "n = int(open(p).read()) if __import__('os').path.exists(p) else 0\n"
                         "open(p, 'w').write(str(n + 1))\n"
                         "sys.exit(1 if n < 2 else 0)\n")    # crashes twice, then stops normally
            code = resilience.supervise([], script, log_folder=os.path.join(d, "logs"), min_wait_s=0.05, max_wait_s=0.1)
            self.assertEqual(code, 0)
            self.assertEqual(open(counter).read(), "3")

    def test_a_mistake_in_the_settings_is_not_restarted_forever(self):
        with tempfile.TemporaryDirectory() as d:
            script = os.path.join(d, "fake_detector.py")
            with open(script, "w") as fh:
                fh.write(f"import sys\nsys.exit({resilience.CONFIG_ERROR})\n")
            code = resilience.supervise([], script, log_folder=os.path.join(d, "logs"), min_wait_s=0.05, max_wait_s=0.1)
            self.assertEqual(code, resilience.CONFIG_ERROR)

    def test_disk_space_is_measured(self):
        self.assertGreater(resilience.disk_free_gb("."), 0)


if __name__ == "__main__":
    unittest.main()

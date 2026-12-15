"""Ctrl+C at the gate: one alone (a terminal can send one by itself) must not stop the detector; two do."""
import os
import signal
import subprocess
import sys
import textwrap
import time
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from detector import resilience  # noqa: E402
from detector.ctrlc import TwiceToStop  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class TwiceToStopTest(unittest.TestCase):
    def setUp(self):
        self.clock, self.said = Clock(), []
        self.h = TwiceToStop(clock=self.clock, say=self.said.append)

    def test_one_alone_is_ignored_and_says_how(self):
        self.h()
        self.assertEqual(len(self.said), 1)
        self.assertIn("again within 3 seconds", self.said[0])
        self.assertEqual(self.h.ignored, 1)

    def test_a_second_within_three_seconds_stops(self):
        self.h()
        self.clock.t += 1.2
        with self.assertRaises(KeyboardInterrupt):
            self.h()

    def test_too_late_starts_over(self):
        self.h()
        self.clock.t += 5.0
        self.h()                                   # counts as a first one again
        self.assertEqual(self.h.ignored, 2)
        self.clock.t += 0.8
        with self.assertRaises(KeyboardInterrupt):
            self.h()

    def test_the_same_instant_twice_is_one_press(self):
        self.h()
        self.clock.t += 0.01
        self.h()                                   # a stray signal twice over: still waiting for a second press
        self.assertEqual(self.h.ignored, 1)
        self.clock.t += 0.5
        with self.assertRaises(KeyboardInterrupt):
            self.h()

    def test_after_stopping_it_asks_twice_again(self):
        self.h()
        self.clock.t += 1.0
        with self.assertRaises(KeyboardInterrupt):
            self.h()
        self.clock.t += 1.0
        self.h()                                   # a new first press


class FakeChild:
    def __init__(self, runs_for=3, code=0):
        self.left, self.code, self.returncode = runs_for, code, None
        self.signals, self.killed = [], False

    def poll(self):
        if self.left <= 0:
            self.returncode = self.code
            return self.code
        self.left -= 1
        return None

    def send_signal(self, sig):
        self.signals.append(sig)

    def wait(self, timeout=None):
        self.returncode = 1
        return 1

    def kill(self):
        self.killed = True


class Log:
    def __init__(self):
        self.lines = []

    def info(self, text, *a):
        self.lines.append(text % a if a else text)

    warning = error = info


class WaitOrStopTest(unittest.TestCase):
    def test_returns_the_detectors_own_exit_code(self):
        child = FakeChild(runs_for=3, code=1)
        self.assertEqual(resilience.wait_or_stop(child, Log(), nap=lambda s: None), 1)
        self.assertEqual(child.signals, [])

    def test_ctrl_c_stops_it_gently(self):
        child, log = FakeChild(runs_for=50), Log()

        def nap(s):
            raise KeyboardInterrupt

        self.assertIsNone(resilience.wait_or_stop(child, log, nap=nap))
        self.assertEqual(len(child.signals), 1)          # asked to stop (Ctrl+Break on Windows, SIGINT here)
        self.assertFalse(child.killed)                    # it stopped by itself
        self.assertIn("Stopping (Ctrl+C).", log.lines)

    def test_stray_press_is_written_in_the_log(self):
        child, log = FakeChild(runs_for=4, code=0), Log()
        h = TwiceToStop(say=lambda t: None)
        old = signal.signal(signal.SIGINT, h)
        try:
            naps = []

            def nap(s):
                naps.append(s)
                if len(naps) == 2:
                    h()                                   # one press, alone
            self.assertEqual(resilience.wait_or_stop(child, log, nap=nap), 0)
        finally:
            signal.signal(signal.SIGINT, old)
        self.assertTrue(any("ignored" in line for line in log.lines))


@unittest.skipIf(os.name == "nt", "process groups are checked the POSIX way here")
class RealProcessTest(unittest.TestCase):
    def test_detector_runs_in_its_own_group(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"], **resilience.child_options())
        try:
            self.assertNotEqual(os.getpgid(child.pid), os.getpgid(0))   # a terminal's Ctrl+C does not reach it
        finally:
            child.kill()
            child.wait()

    def test_stop_child_ends_it_as_after_ctrl_c(self):
        code = "import time\ntry:\n    time.sleep(30)\nexcept KeyboardInterrupt:\n    print('stopped cleanly')\n"
        child = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True,
                                 **resilience.child_options())
        time.sleep(0.5)
        started = time.monotonic()
        resilience.stop_child(child, timeout_s=10)
        self.assertLess(time.monotonic() - started, 5)
        self.assertIn("stopped cleanly", child.stdout.read())

    def test_one_ctrl_c_keeps_it_running_two_stop_it(self):
        script = textwrap.dedent(f"""
            import os, signal, sys, time
            sys.path.insert(0, {HERE!r})
            from detector.ctrlc import ask_twice
            ask_twice()
            os.kill(os.getpid(), signal.SIGINT)        # a stray one
            time.sleep(0.4)
            print("still running", flush=True)
            try:
                os.kill(os.getpid(), signal.SIGINT)    # the second, 0.4 s later
                time.sleep(2)
                print("not stopped", flush=True)
            except KeyboardInterrupt:
                print("stopped", flush=True)
        """)
        done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=30)
        self.assertIn("still running", done.stdout)
        self.assertIn("stopped", done.stdout)
        self.assertNotIn("not stopped", done.stdout)
        self.assertIn("press it again", done.stderr)


if __name__ == "__main__":
    unittest.main()

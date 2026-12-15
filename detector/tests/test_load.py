"""The processor's load in the log: the laptop's, and the detector's own share of it (with its ffmpeg)."""
import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from detector import resilience  # noqa: E402


class FakePsutil:
    """20 threads; the detector uses 2 of them flat out, its ffmpeg 1, the laptop is 99% busy."""

    def __init__(self):
        self.t = 0.0
        self.encoder = SimpleNamespace(pid=7, cpu_times=lambda: SimpleNamespace(user=1.0 * self.t, system=0.0))
        me = SimpleNamespace(cpu_times=lambda: SimpleNamespace(user=1.5 * self.t, system=0.5 * self.t),
                             children=lambda recursive=True: [self.encoder], threads=lambda: [])
        self.Process = lambda: me

    def cpu_count(self):
        return 20

    def cpu_percent(self, interval=None):
        return 99.0


class LoadTest(unittest.TestCase):
    def test_shares_of_the_whole_processor(self):
        ps = FakePsutil()
        load = resilience.ProcessorLoad(psutil_module=ps, clock=lambda: ps.t)
        self.assertIsNone(load.sample())                 # the first call only starts the count
        ps.t += 10.0
        laptop, detector, helpers = load.sample()
        self.assertEqual(laptop, 99.0)
        self.assertAlmostEqual(detector, 15.0)           # 3 of 20 threads
        self.assertAlmostEqual(helpers, 5.0)             # 1 of 20

    def test_the_log_line_points_at_other_programs_when_they_are_the_load(self):
        text = resilience.load_text(99, 15, 5)
        self.assertIn("the laptop is 99% busy; the detector uses 15% of it", text)
        self.assertIn("Most of it is other programs", text)
        self.assertIn("Most of it is the detector", resilience.load_text(95, 80, 10))
        self.assertNotIn("Most of it", resilience.load_text(40, 12, 2))

    def test_the_busiest_threads_are_named(self):
        import threading
        ps = FakePsutil()
        main_id = threading.main_thread().native_id
        ps.Process().threads = lambda: [SimpleNamespace(id=main_id, user_time=0.6 * ps.t, system_time=0.0),
                                        SimpleNamespace(id=1, user_time=0.9 * ps.t, system_time=0.0),
                                        SimpleNamespace(id=2, user_time=0.5 * ps.t, system_time=0.0),
                                        SimpleNamespace(id=3, user_time=0.01 * ps.t, system_time=0.0)]
        load = resilience.ProcessorLoad(psutil_module=ps, clock=lambda: ps.t)
        self.assertEqual(load.threads_text(), "")
        ps.t += 10.0
        self.assertEqual(load.threads_text(), "Busiest threads (% of one processor thread): MainThread 60%, "
                                              "2 library threads 140% in all.")

    def test_without_psutil_it_stays_quiet(self):
        class Broken:
            def Process(self):
                raise RuntimeError("no psutil")
        self.assertIsNone(resilience.ProcessorLoad(psutil_module=Broken()).sample())



class Threads(unittest.TestCase):
    def test_numpys_maths_library_keeps_to_one_thread(self):
        # set before NumPy is first imported (OpenCV imports it), or it has no effect
        src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "run_detector.py")).read()
        self.assertLess(src.index('os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")'), src.index("import cv2"))

    def test_the_glass_names_do_not_call_the_maths_library(self):
        import inspect
        from detector import stamp
        self.assertNotIn(" @ ", inspect.getsource(stamp.glass_tag))

    def test_the_small_models_use_two_quiet_threads(self):
        from detector.horn_classifier import light_session_options
        so = light_session_options()
        self.assertEqual((so.intra_op_num_threads, so.inter_op_num_threads), (2, 1))
        self.assertEqual(so.get_session_config_entry("session.intra_op.allow_spinning"), "0")


if __name__ == "__main__":
    unittest.main()

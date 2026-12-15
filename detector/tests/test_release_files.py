"""An update unpacked only in part is named at start, and the load line in the log can never stop the detector.

(An update zip that was not unpacked once left run_detector.py newer than detector/resilience.py: the detector called
ProcessorLoad.threads_text, which the older file did not have, and stopped a few seconds after every start.)"""
import logging
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import run_detector  # noqa: E402


class ReleaseFiles(unittest.TestCase):
    def test_the_list_matches_the_files(self):
        # every update carries the list of the files it brings: written with
        #   python -c "import run_detector as r; r.write_release_files('.')"   (in the detector folder)
        self.assertEqual(run_detector.files_not_from_update(ROOT), [],
                         "release_files.json is out of date: write it again (see the comment above)")
        with open(os.path.join(ROOT, run_detector.RELEASE_FILES), encoding="utf-8") as f:
            listed = f.read()
        for name in ("run_detector.py", "run_forever.py", "detector/resilience.py", "detector/plates/reader.py"):
            self.assertIn(f'"{name}"', listed)

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        for name, text in (("run_detector.py", "a\n"), ("run_forever.py", "b\nc\n"), ("detector/resilience.py", "new\n"),
                           ("detector/plates/reader.py", "d\n"), ("detector/__pycache__/x.py", "skip\n")):
            path = os.path.join(self.dir, *name.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
        run_detector.write_release_files(self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def put(self, name, data):
        with open(os.path.join(self.dir, *name.split("/")), "wb") as f:
            f.write(data)

    def test_an_older_file_and_a_missing_one_are_named(self):
        self.assertEqual(run_detector.files_not_from_update(self.dir), [])
        self.put("detector/resilience.py", b"old\n")                 # from an update before the latest
        os.remove(os.path.join(self.dir, "detector", "plates", "reader.py"))
        self.assertEqual(run_detector.files_not_from_update(self.dir),
                         ["detector/plates/reader.py (missing)", "detector/resilience.py"])

    def test_line_endings_and_its_own_cache_do_not_count(self):
        self.put("run_forever.py", b"b\r\nc\r\n")                    # as Git on Windows may check it out
        self.assertEqual(run_detector.files_not_from_update(self.dir), [])
        self.assertNotIn("detector/__pycache__/x.py", run_detector.release_names(self.dir))

    def test_without_a_list_it_says_nothing(self):
        os.remove(os.path.join(self.dir, run_detector.RELEASE_FILES))
        self.assertEqual(run_detector.files_not_from_update(self.dir), [])
        self.put(run_detector.RELEASE_FILES, b"not json")
        self.assertEqual(run_detector.files_not_from_update(self.dir), [])


class LoadLine(unittest.TestCase):
    def setUp(self):
        self.log = logging.getLogger("roadsense-test-load")

    def test_an_older_processor_load_without_threads_text_is_fine(self):
        class Older:                                   # resilience.ProcessorLoad before threads_text was added
            def sample(self):
                return (40.0, 12.0, 2.0)
        self.assertEqual(run_detector.log_load(Older(), self.log, first=True), "")
        line = run_detector.log_load(Older(), self.log)
        self.assertIn("the laptop is 40% busy; the detector uses 12% of it", line)

    def test_a_failure_costs_the_line_not_the_detector(self):
        class Broken:
            def sample(self):
                raise AttributeError("'ProcessorLoad' object has no attribute 'threads_text'")
        with self.assertLogs(self.log, level="WARNING") as said:
            self.assertEqual(run_detector.log_load(Broken(), self.log), "")
        self.assertIn("Detection is not affected", said.output[0])
        self.assertEqual(run_detector.log_load(None, self.log), "")

    def test_main_only_reaches_the_load_through_the_guard(self):
        with open(os.path.join(ROOT, "run_detector.py"), encoding="utf-8") as f:
            src = f.read()
        main = src[src.index("def main():"):]
        self.assertNotIn("load.threads_text()", main)
        self.assertNotIn("load.sample()", main)
        self.assertIn("log_load(load, log, first=True)", main)


if __name__ == "__main__":
    unittest.main()

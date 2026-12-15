"""Run the detector and keep it running at the gate.

    python run_forever.py --config detector_config.json

It starts run_detector.py and starts it again whenever it stops with an error: a crash, a camera that froze
(the detector exits on purpose when no picture arrives for a while), a graphics driver reset. Stopping it
normally (Ctrl+C twice, or Q in the preview window) ends it. One Ctrl+C alone is ignored: a terminal can send
one by itself while it starts (detector/ctrlc.py). Its own log is logs/supervisor.log; the detector's is
logs/detector.log. To start it when Windows starts, see start_detector.bat.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from detector.ctrlc import ask_twice  # noqa: E402

ask_twice()          # first, before the slow imports below: a stray Ctrl+C can come while they load

from detector.resilience import no_quick_edit, supervise  # noqa: E402

if __name__ == "__main__":
    os.chdir(HERE)
    no_quick_edit()      # a click in this window must not pause the detector
    sys.exit(supervise(sys.argv[1:], os.path.join(HERE, "run_detector.py")))

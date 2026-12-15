"""Ctrl+C in the window that runs the detector (run_forever.py): press it twice to stop.

A terminal can send a Ctrl+C by itself. VS Code's does it while it sets up a terminal (it activates the Python
environment by typing into it), and the first start after Windows starts is slow enough to be caught by it:
PyTorch and the graphics driver are read from disk and scanned by the antivirus. That stray Ctrl+C used to stop
the detector with a KeyboardInterrupt nobody asked for. Now one alone only says how to stop; a second one within
3 seconds stops it, as before.

Only stdlib here: run_forever.py sets this up first thing, before the slow imports (OpenCV, NumPy).
"""
import os
import signal
import time

AGAIN_S = 3.0      # the second Ctrl+C must come within this many seconds of the first...
APART_S = 0.15     # ...and not in the same instant: one stray signal can arrive twice over


def _say(text):
    # straight to the window: a signal handler must not go through Python's buffered stderr (or logging), which
    # may be in the middle of a write of its own when the signal arrives
    try:
        os.write(2, (text + "\n").encode("ascii", "replace"))
    except OSError:
        pass


class TwiceToStop:
    """The Ctrl+C handler: raises KeyboardInterrupt only for the second press within `again_s` seconds."""

    def __init__(self, again_s=AGAIN_S, apart_s=APART_S, clock=time.monotonic, say=_say):
        self.again_s, self.apart_s, self.clock, self.say = again_s, apart_s, clock, say
        self.first = None          # when the press that is waiting for a second one came
        self.ignored = 0           # presses that came alone (the supervisor writes them in its log)

    def __call__(self, signum=None, frame=None):
        now = self.clock()
        if self.first is not None:
            gap = now - self.first
            if gap < self.apart_s:
                return                             # the same press, twice over
            if gap <= self.again_s:
                self.first = None
                raise KeyboardInterrupt
        self.first = now
        self.ignored += 1
        self.say(f"Ctrl+C: press it again within {self.again_s:.0f} seconds to stop the detector. "
                 "(One alone is ignored: a terminal can send one by itself while it starts.)")


def ask_twice(**kw):
    """Make Ctrl+C ask twice in this program. Call it from the main thread, first thing. Returns the handler, or
    None where it cannot be set."""
    try:
        handler = TwiceToStop(**kw)
        signal.signal(signal.SIGINT, handler)
        return handler
    except (ValueError, OSError):      # not the main thread
        return None

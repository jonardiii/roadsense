"""Keeping the detector running unattended at the gate.

Things that go wrong in the field, and what this module does about each:
  - The laptop goes to sleep (lid, power plan): keep_awake() tells Windows the system is in use.
  - Something fails once (a bad frame, a GPU hiccup): the main loop logs it and carries on; only a fault that
    keeps repeating ends the program, and run_forever.py starts it again.
  - Nobody is watching the console: log_to_file() keeps a rotating log in logs/, with camera passwords hidden.
  - The disk fills up with clips and queued records: disk_free_gb() lets the main loop warn in time.
  - A click in the console window pauses Windows programs (QuickEdit): no_quick_edit() turns that off.
  - Two detectors started at once would report everything twice: SingleInstance allows only one.
  - The camera is bumped or turned: CameraShiftMonitor notices that the view no longer matches the one the speed
    calibration was made on, warns, and (by default) holds back speeding reports until it is recalibrated.
"""
import logging
import logging.handlers
import os
import re
import shutil
import sys
import time

import cv2
import numpy as np

log = logging.getLogger("roadsense.resilience")


# -- the laptop must not sleep --------------------------------------------------------------------------------

def keep_awake():
    """Ask Windows not to sleep while the detector runs (the screen may still turn off). Returns True if set.
    The request lasts as long as the calling thread, so call it from the main thread."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_AWAYMODE_REQUIRED = 0x80000000, 0x00000001, 0x00000040
        ok = ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_AWAYMODE_REQUIRED)
        if not ok:   # away mode is refused on some laptops; system-required alone still stops sleep
            ok = ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
        return bool(ok)
    except Exception:  # noqa: BLE001
        return False


# -- logging to a file, without passwords ---------------------------------------------------------------------

_SECRET = re.compile(r"(rtsps?://[^:/@\s]+:)([^@\s]+)(@)", re.IGNORECASE)


def hide_secrets(text):
    """rtsp://user:password@camera -> rtsp://user:***@camera"""
    return _SECRET.sub(r"\1***\3", str(text))


class SecretFilter(logging.Filter):
    def filter(self, record):
        try:
            msg = record.getMessage()
        except Exception:  # noqa: BLE001
            return True
        clean = hide_secrets(msg)
        if clean != msg:
            record.msg, record.args = clean, None
        return True


def log_to_file(folder="logs", name="detector.log", max_mb=5, keep=10):
    """Also write the log to logs/detector.log (rotated at 5 MB, the last 10 kept), so what happened at the gate
    can be read afterwards. Camera passwords are hidden in the console and in the file."""
    os.makedirs(folder, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(os.path.join(folder, name), maxBytes=max_mb * 1024 * 1024,
                                                   backupCount=keep, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    for h in root.handlers:
        h.addFilter(SecretFilter())
    return os.path.join(folder, name)


# -- the graphics card ----------------------------------------------------------------------------------------

def pick_device(device, cuda_available=None):
    """The device to run the models on. When the config asks for the graphics card but CUDA is not available
    (a Windows update replaced the NVIDIA driver, the card is switched off to save power), every frame would
    fail and the detector would restart over and over. Run on the processor instead, and say so loudly: it is
    much slower, so fewer vehicles get a speed, but horns, photos and the live view keep working."""
    d = str(device).strip().lower()
    if d in ("cpu", "mps"):
        return device
    if cuda_available is None:
        try:
            import torch
            cuda_available = torch.cuda.is_available()
        except Exception:  # noqa: BLE001 - let ultralytics report it
            return device
    if cuda_available:
        return device
    log.error("THE GRAPHICS CARD IS NOT AVAILABLE (CUDA). Running on the processor, which is much slower: fewer "
              "vehicles will get a speed. Plug the laptop in, update or reinstall the NVIDIA driver, and restart.")
    return "cpu"


def gpu_name(device, torch_module=None):
    """The name of the graphics card the models run on, for the log at start-up (None on the processor, or when
    it cannot be told). With the laptop in its hybrid (Optimus) graphics mode, CUDA only sees the NVIDIA card, so
    this is the RTX; the screen and the browser stay on the built-in graphics (gpu_setup.ps1)."""
    d = str(device).strip().lower()
    if d in ("cpu", "mps", ""):
        return None
    d = d.replace("cuda:", "").split(",")[0].strip()
    try:
        torch = torch_module
        if torch is None:
            import torch
        return str(torch.cuda.get_device_name(int(d) if d.isdigit() else 0))
    except Exception:  # noqa: BLE001 - only for the log
        return None


class ProcessorLoad:
    """How busy the laptop's processor is, and how much of that is the detector itself (with the ffmpeg it runs
    for the live feed), for the log: so a busy laptop can be told apart from a busy detector. Uses psutil
    (installed with ultralytics); without it, sample() returns None."""

    def __init__(self, psutil_module=None, clock=time.monotonic):
        self.clock = clock
        try:
            self.ps = psutil_module
            if self.ps is None:
                import psutil
                self.ps = psutil
            self.me = self.ps.Process()
            self.threads = self.ps.cpu_count() or 1
            self.ps.cpu_percent(None)                     # starts the laptop's own count
        except Exception:  # noqa: BLE001 - only for the log
            self.ps = None
        self._last = None
        self._threads = None

    def threads_text(self):
        """Which of the detector's threads used the processor since the last call, for the log: the busiest named ones
        and, together, the unnamed ones (the libraries' own: the models' runtimes, the video decoder). '' when it
        cannot be told."""
        if self.ps is None:
            return ""
        try:
            import threading
            now = self.clock()
            seen = {t.id: t.user_time + t.system_time for t in self.me.threads()}
            names = {getattr(t, "native_id", None): t.name for t in threading.enumerate()}
        except Exception:  # noqa: BLE001 - only for the log
            return ""
        last, self._threads = self._threads, (now, seen)
        if last is None or now - last[0] <= 0:
            return ""
        span = now - last[0]
        used = [((seen[k] - last[1][k]) / span * 100.0, names.get(k)) for k in seen if k in last[1]]
        named = sorted((u, n) for u, n in used if n)[::-1][:4]
        others = [u for u, n in used if not n and u >= 5.0]
        parts = [f"{n} {u:.0f}%" for u, n in named if u >= 5.0]
        if others:
            parts.append(f"{len(others)} library threads {sum(others):.0f}% in all")
        return ("Busiest threads (% of one processor thread): " + ", ".join(parts) + ".") if parts else ""

    def _times(self):
        t = self.me.cpu_times()
        mine = t.user + t.system
        helpers = {}
        for child in self.me.children(recursive=True):
            try:
                c = child.cpu_times()
                helpers[child.pid] = c.user + c.system
            except Exception:  # noqa: BLE001 - it ended meanwhile
                pass
        return mine, helpers

    def sample(self):
        """(laptop %, detector %, of which its helpers %) since the last call, each a share of the whole processor
        (all its threads); None the first time, or without psutil."""
        if self.ps is None:
            return None
        try:
            now, (mine, helpers) = self.clock(), self._times()
            laptop = float(self.ps.cpu_percent(None))
        except Exception:  # noqa: BLE001
            return None
        last, self._last = self._last, (now, mine, helpers)
        if last is None or now - last[0] <= 0:
            return None
        span = (now - last[0]) * self.threads / 100.0       # processor-seconds in 1% of the whole
        extra = sum(v - last[2].get(pid, 0.0) for pid, v in helpers.items())
        return laptop, (mine - last[1] + extra) / span, extra / span


def load_text(laptop, detector, helpers):
    """The log line for ProcessorLoad.sample()."""
    text = (f"Processor: the laptop is {laptop:.0f}% busy; the detector uses {detector:.0f}% of it "
            f"(the live feed's encoder {helpers:.0f}%).")
    if laptop >= 85 and detector < laptop * 0.5:
        text += (" Most of it is other programs: Task Manager > Processes, sorted by CPU, shows which "
                 "(a browser with many tabs, VS Code indexing, Windows Defender scanning).")
    elif laptop >= 85:
        text += " Most of it is the detector: a smaller imgsz or live_width would ease it."
    return text


def gpu_memory(device, torch_module=None):
    """(used GB, free GB) on the graphics card the models run on, for the log; None on the processor or when it
    cannot be told."""
    d = str(device).strip().lower()
    if d in ("cpu", "mps", ""):
        return None
    d = d.replace("cuda:", "").split(",")[0].strip()
    try:
        torch = torch_module
        if torch is None:
            import torch
        free, total = torch.cuda.mem_get_info(int(d) if d.isdigit() else 0)
        return (total - free) / 1024 ** 3, free / 1024 ** 3
    except Exception:  # noqa: BLE001 - only for the log
        return None


def warm_models(models, log_=None):
    """Each model looks once at a blank picture, so all of them take their graphics memory before the live feed's
    video encoder starts on the same card (run_detector). A model that cannot warm up is only logged: the first
    real picture tries again, and the detector's own error handling takes it from there."""
    lg = log_ or log
    for m in models:
        if m is None or not hasattr(m, "warm"):
            continue
        try:
            m.warm()
        except Exception as exc:  # noqa: BLE001
            lg.warning("A model could not warm up on the graphics card (%s). Carrying on.", str(exc).splitlines()[0][:160])


# -- disk space -----------------------------------------------------------------------------------------------

def disk_free_gb(path="."):
    try:
        return shutil.disk_usage(os.path.abspath(path)).free / 1024 ** 3
    except OSError:
        return None


# -- the camera moved -----------------------------------------------------------------------------------------

class CameraShiftMonitor:
    """Notices that the camera no longer looks at the scene it was calibrated on (bumped, turned, the mount
    sagged). Speed is measured from where pixels fall on the road, so after such a move every speed is wrong.

    A reference picture is kept next to the calibration file. Every `every_s` seconds the current picture is
    compared with it: matching corner points on things that do not move (the fence, the kerb, buildings) give
    the shift of the whole view; moving vehicles and swaying leaves are left out by RANSAC. The camera counts
    as moved when the shift is above `max_shift` (a share of the picture width) `need` checks in a row. When a
    comparison is not possible (night against a daytime reference, rain on the lens), nothing is decided.
    A new reference is taken automatically after the calibration file changes (a recalibration)."""

    def __init__(self, calibration_path, every_s=30.0, max_shift=0.02, need=3, width=640):
        self.calibration_path = calibration_path
        base = os.path.splitext(calibration_path)[0]
        self.ref_path = base + "_reference.png"
        self.every_s, self.max_shift, self.need, self.width = every_s, max_shift, need, width
        self.orb = cv2.ORB_create(nfeatures=1500)
        self.matcher = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)
        self.ref = None          # (keypoints, descriptors, brightness)
        self.moved = False
        self.last_shift = None   # share of the picture width, at the last successful comparison
        self._strikes = 0
        self._oks = 0
        self._next = 0.0
        self._load()

    def _small_gray(self, image):
        g = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
        h, w = g.shape[:2]
        return cv2.resize(g, (self.width, int(h * self.width / w)), interpolation=cv2.INTER_AREA)

    def _features(self, gray):
        eq = cv2.equalizeHist(gray)                   # day and IR-night pictures compare better equalized
        kp, des = self.orb.detectAndCompute(eq, None)
        return kp, des, float(gray.mean())

    def _load(self):
        try:
            if not os.path.exists(self.ref_path):
                return
            if os.path.exists(self.calibration_path) and \
                    os.path.getmtime(self.calibration_path) > os.path.getmtime(self.ref_path) + 1:
                log.info("The speed calibration changed: a new reference picture of the view will be taken.")
                return
            gray = cv2.imread(self.ref_path, cv2.IMREAD_GRAYSCALE)
            if gray is not None:
                self.ref = self._features(gray)
        except (OSError, cv2.error):
            self.ref = None

    def _save_reference(self, gray):
        try:
            cv2.imwrite(self.ref_path, gray)
            self.ref = self._features(gray)
            log.info("Saved %s: the view the speed calibration belongs to. If the camera is moved, "
                     "the detector will notice.", self.ref_path)
        except (OSError, cv2.error):
            pass

    def shift(self, image):
        """Shift of the view against the reference, as a share of the picture width; None if unknown."""
        gray = self._small_gray(image)
        if self.ref is None:
            self._save_reference(gray)
            return 0.0
        kp, des, _ = self._features(gray)
        rkp, rdes, _ = self.ref
        if des is None or rdes is None or len(kp) < 30 or len(rkp) < 30:
            return None
        matches = self.matcher.match(rdes, des)
        if len(matches) < 30:
            return None
        src = np.float32([rkp[m.queryIdx].pt for m in matches])
        dst = np.float32([kp[m.trainIdx].pt for m in matches])
        m, inliers = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=3.0)
        if m is None or inliers is None or int(inliers.sum()) < 25:
            return None
        # how far the middle of the picture moved (covers a shift and a turn)
        h = gray.shape[0]
        cx, cy = self.width / 2.0, h / 2.0
        nx, ny = m[0, 0] * cx + m[0, 1] * cy + m[0, 2], m[1, 0] * cx + m[1, 1] * cy + m[1, 2]
        scale = float(np.hypot(m[0, 0], m[1, 0]))
        moved_px = float(np.hypot(nx - cx, ny - cy)) + abs(scale - 1.0) * self.width / 2.0
        return moved_px / self.width

    def check(self, image, now=None):
        """Call with frames; it only works every `every_s` seconds. Returns True when the 'moved' state changed."""
        now = time.monotonic() if now is None else now
        if now < self._next:
            return False
        self._next = now + self.every_s
        try:
            s = self.shift(image)
        except cv2.error:
            return False
        if s is None:
            return False
        self.last_shift = s
        was = self.moved
        if s > self.max_shift:
            self._strikes, self._oks = self._strikes + 1, 0
            if self._strikes >= self.need:
                self.moved = True
        else:
            self._oks, self._strikes = self._oks + 1, 0
            if self._oks >= 2:
                self.moved = False
        if self.moved != was:
            if self.moved:
                log.error("THE CAMERA HAS MOVED: its view is %.1f%% of the picture width away from where it was "
                          "calibrated. Speeds measured now are wrong. Put it back, or run the calibration again "
                          "(and delete %s).", 100 * s, self.ref_path)
            else:
                log.warning("The camera view matches its calibration again.")
            return True
        return False


# -- the network never holds up the camera -----------------------------------------------------------------------

class BackgroundClient:
    """Wraps the web-system client so every network call happens in one background thread, in order.

    In the main loop a slow or unreachable web system (Wi-Fi drop, the portal restarting, the laptop's firewall)
    used to stop the camera for the length of each time-out: frames piled up, vehicles were tracked badly and the
    horn timing drifted. Now the main loop only hands the job over and goes on. Violations keep their order and
    still go through the client's own outbox when the web system is down. Anything not wrapped here (config(),
    plates(), pending() at start-up and shut-down) goes straight to the real client."""

    def __init__(self, client):
        import queue
        import threading
        self.client = client
        self._jobs = queue.Queue()
        self._results = queue.Queue()
        self._waiting = set()              # jobs of a kind that are only needed once (heartbeat, flush, refresh)
        self._lock = threading.Lock()
        self._beat_text = ("", None, None, None)
        self.sent = 0
        threading.Thread(target=self._run, name="roadsense-network", daemon=True).start()
        # Heartbeats have a sender of their own: a violation uploading its video clip, or a backlog going out after
        # the Wi-Fi came back, can take minutes, and a heartbeat waiting behind it made the website say the
        # detector had stopped (or the camera was still reconnecting) while all was well. Only the latest report
        # is sent.
        self._beat_due = threading.Event()
        self._beat_busy = False
        threading.Thread(target=self._beats, name="roadsense-heartbeat", daemon=True).start()

    def __getattr__(self, name):
        return getattr(self.client, name)

    def _put(self, kind, job):
        if kind:
            with self._lock:
                if kind in self._waiting:
                    return
                self._waiting.add(kind)
        self._jobs.put((kind, job))

    def _run(self):
        while True:
            kind, job = self._jobs.get()
            if kind:
                with self._lock:
                    self._waiting.discard(kind)
            try:
                job()
            except Exception:  # noqa: BLE001 - a network fault must never end the program
                log.warning("Network job failed; it will be tried again later.", exc_info=True)
            finally:
                self._jobs.task_done()

    def send_violation(self, fields, jpeg, video=None, audio=None):
        def job():
            if video is None and audio is None:
                status = self.client.send_violation(fields, jpeg)
            else:
                status = self.client.send_violation(fields, jpeg, video=video, audio=audio)
            self.sent += 1
            what = str(fields.get("type", "")).capitalize()
            if status == "sent":
                log.info("%s violation delivered to the web system.", what)
            elif status == "queued":
                log.info("%s violation kept in the outbox: it is sent as soon as the web system answers.", what)
            else:
                log.warning("%s violation was not accepted by the web system (%s): see outbox/rejected.", what, status)
        self._put(None, job)
        return "handed to the uploader"

    def heartbeat(self, text, camera=None, mic=None, horn_min_score=None):
        self._beat_text = (text, camera, mic, horn_min_score)       # the latest report is the one that goes out
        self._beat_due.set()

    def _beats(self):
        while True:
            self._beat_due.wait()
            self._beat_busy = True
            self._beat_due.clear()
            text_, camera_, mic_, horn_ = self._beat_text
            kw = {} if camera_ is None and mic_ is None else {"camera": camera_, "mic": mic_}
            if horn_ is not None:
                kw["horn_min_score"] = horn_
            try:
                self.client.heartbeat(text_, **kw)
            except Exception:  # noqa: BLE001 - a network fault must never end the program
                log.warning("Heartbeat failed; the next one is tried in a moment.", exc_info=True)
            finally:
                self._beat_busy = False

    def flush_outbox(self):
        self._put("flush", self.client.flush_outbox)
        return 0

    def refresh(self, want_plates):
        """Fetch the settings (and verified plates) in the background; take_refresh() returns them later."""
        def job():
            cfg = self.client.config()
            plates = self.client.plates() if want_plates else None
            self._results.put((cfg, plates))
        self._put("refresh", job)

    def take_refresh(self):
        import queue
        try:
            return self._results.get_nowait()
        except queue.Empty:
            return None

    def backlog(self):
        return self._jobs.unfinished_tasks

    def drain(self, timeout_s=30.0):
        """Wait until the jobs handed over so far are done (at shut-down). Returns True if they all are."""
        end = time.monotonic() + timeout_s
        busy = lambda: self._jobs.unfinished_tasks or self._beat_due.is_set() or self._beat_busy
        while busy() and time.monotonic() < end:
            time.sleep(0.05)
        return not busy()


# -- a camera that stopped sending pictures ---------------------------------------------------------------------

class FrameWatchdog:
    """If no picture arrives for `stall_s` seconds, the camera connection is stuck (OpenCV waiting forever on a
    dead stream, the main loop hung on a driver call). Then `on_stall` runs (to deliver what is still waiting,
    for at most `finish_s` seconds) and the program exits with code 3, so run_forever.py starts it again.
    The main loop calls beat() for every picture.

    `alive()` (optional) tells when the camera reader last tried to reconnect while the camera is away. A reader
    that keeps trying is working: the camera is off or unplugged, and restarting the program would not bring it
    back, it would only throw away the horn detection and uploads that are still running. So that does not count
    as stuck. `on_quiet(seconds)` (optional) is called every `quiet_every_s` seconds while no picture arrives,
    so the web system can show that the camera is down."""

    def __init__(self, stall_s, on_stall=None, exit=None, alive=None, on_quiet=None, quiet_after_s=10.0,
                 quiet_every_s=30.0, finish_s=60.0, poll_s=1.0):
        import threading
        self.stall_s = stall_s
        self.on_stall = on_stall
        self.alive, self.on_quiet = alive, on_quiet
        self.quiet_after_s, self.quiet_every_s, self.finish_s = quiet_after_s, quiet_every_s, finish_s
        self.poll_s = poll_s
        self._exit = exit or os._exit
        self._last = time.monotonic()
        self._told = 0.0
        self._stop = threading.Event()
        if stall_s and stall_s > 0:
            threading.Thread(target=self._run, name="roadsense-watchdog", daemon=True).start()

    def beat(self):
        self._last = time.monotonic()

    def stop(self):
        self._stop.set()

    def _run(self):
        import threading
        while not self._stop.wait(self.poll_s):
            now = time.monotonic()
            quiet = now - self._last
            if self.on_quiet and quiet >= self.quiet_after_s and now - self._told >= self.quiet_every_s:
                self._told = now
                try:
                    self.on_quiet(quiet)
                except Exception:  # noqa: BLE001
                    pass
            active = self._last
            if self.alive:
                try:
                    tried = self.alive()
                except Exception:  # noqa: BLE001
                    tried = None
                if tried is not None:
                    active = max(active, tried)
            if now - active < self.stall_s:
                continue
            log.error("No picture from the camera for %.0f s and the camera reader is not answering. "
                      "Restarting the detector.", quiet)
            if self.on_stall:
                # whatever is stuck may also hold up the clean-up: give it a limited time
                worker = threading.Thread(target=self._finish, daemon=True)
                worker.start()
                worker.join(self.finish_s)
                if worker.is_alive():
                    log.error("Finishing the waiting work took too long. Restarting anyway; queued records "
                              "are safe in the outbox.")
            logging.shutdown()
            self._exit(3)
            return

    def _finish(self):
        try:
            self.on_stall()
        except Exception:  # noqa: BLE001
            log.exception("Could not finish the waiting work before restarting")


# -- only one detector at a time -------------------------------------------------------------------------------

ALREADY_RUNNING = 75     # exit code: another detector is running on this laptop


class SingleInstance:
    """Holds a lock file while the detector runs. Two detectors at once (start_detector.bat double-clicked, or
    started by hand next to run_forever.py) would both report every vehicle and fight over the camera, whose
    RTSP server takes only a couple of viewers. The lock goes away by itself when the process ends, even after
    a crash, so a stale lock never blocks a restart."""

    def __init__(self, path):
        self.path = path
        self._fh = None

    def acquire(self):
        folder = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(folder, exist_ok=True)
        fh = open(self.path, "a+")
        try:
            if os.name == "nt":
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        try:
            fh.seek(0)
            fh.truncate()
            fh.write(str(os.getpid()))
            fh.flush()
        except OSError:
            pass
        self._fh = fh
        return True

    def release(self):
        if self._fh is not None:
            try:
                self._fh.close()
            except OSError:
                pass
            self._fh = None


# -- a click in the console window must not freeze the detector ------------------------------------------------

def no_quick_edit():
    """Windows consoles have "QuickEdit": one click in the black window starts selecting text, and from then on
    every line the program prints waits until someone presses Enter or Esc. At an unattended gate that freezes the
    whole detector. This turns QuickEdit off for this console window. Returns True if it did."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        k = ctypes.windll.kernel32
        handle = k.GetStdHandle(-10)                    # the console's input
        mode = ctypes.c_uint32()
        if not k.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        ENABLE_QUICK_EDIT_MODE, ENABLE_EXTENDED_FLAGS = 0x0040, 0x0080
        return bool(k.SetConsoleMode(handle, (mode.value & ~ENABLE_QUICK_EDIT_MODE) | ENABLE_EXTENDED_FLAGS))
    except Exception:  # noqa: BLE001
        return False


# -- a program that keeps itself running ------------------------------------------------------------------------

CONFIG_ERROR = 78        # exit code for a mistake in the settings: starting again would not help


def child_options():
    """How the detector is started: in a process group of its own, so a Ctrl+C in the window reaches only this
    supervisor, which decides what it means (run_forever.py: twice to stop, see ctrlc.py)."""
    import subprocess
    if os.name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)}
    return {"start_new_session": True}


def stop_child(child, timeout_s=20.0, out=None):
    """Ask the detector to stop as after Ctrl+C (it finishes what it is sending and lets go of the camera), and end
    it if it has not stopped within `timeout_s` seconds, or at once when asked to stop again meanwhile."""
    import signal
    import subprocess
    try:
        child.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
    except Exception:  # noqa: BLE001 - already gone
        pass
    try:
        child.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        child.kill()
    except KeyboardInterrupt:
        if out is not None:
            out.info("Stopping it now.")
        child.kill()
    try:
        child.wait(timeout=5)
    except Exception:  # noqa: BLE001
        pass


def wait_or_stop(child, out, nap=time.sleep):
    """Wait until the detector stops by itself and return its exit code, or stop it and return None on Ctrl+C
    (with run_forever.py, Ctrl+C twice: one alone, which a terminal can send by itself, is only written down)."""
    import signal
    handler = signal.getsignal(signal.SIGINT)
    noted = getattr(handler, "ignored", 0)
    try:
        while child.poll() is None:
            nap(0.25)
            seen = getattr(handler, "ignored", 0)
            if seen != noted:
                noted = seen
                out.info("A Ctrl+C came in by itself and was ignored (press it twice to stop).")
        return child.returncode
    except KeyboardInterrupt:
        out.info("Stopping (Ctrl+C).")
        stop_child(child, out=out)
        return None


def supervise(argv, script, log_folder="logs", min_wait_s=5.0, max_wait_s=60.0, healthy_after_s=600.0):
    """Run `script` with `argv` and start it again whenever it stops with an error (a crash, a frozen camera, a
    driver fault). A normal stop (exit code 0, or Q in the preview window) ends it. Waits a little longer after
    each quick failure so a missing camera does not make it spin."""
    import subprocess
    os.makedirs(log_folder, exist_ok=True)
    out = logging.getLogger("roadsense.supervisor")
    if not out.handlers:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
        fh = logging.handlers.RotatingFileHandler(os.path.join(log_folder, "supervisor.log"),
                                                  maxBytes=1024 * 1024, backupCount=3, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        out.addHandler(fh)
    wait = min_wait_s
    while True:
        started = time.monotonic()
        out.info("Starting the detector.")
        child = subprocess.Popen([sys.executable, script] + list(argv), **child_options())
        code = wait_or_stop(child, out)
        if code is None:
            return 0
        ran = time.monotonic() - started
        if code == 0:
            out.info("The detector stopped normally.")
            return 0
        if code == CONFIG_ERROR:
            out.error("The detector cannot start because of its settings (see its message above). Fix "
                      "detector_config.json, then start it again.")
            return code
        if code == ALREADY_RUNNING:
            out.error("Another detector is already running on this laptop. Not starting a second one.")
            return code
        if ran >= healthy_after_s:
            wait = min_wait_s
        out.warning("The detector stopped with code %s after %.0f s. Starting it again in %.0f s. (Ctrl+C to stop.)",
                    code, ran, wait)
        try:
            time.sleep(wait)
        except KeyboardInterrupt:
            out.info("Stopping (Ctrl+C).")     # (nothing is running now: once is enough)
            return 0
        wait = min(max_wait_s, wait * 2)

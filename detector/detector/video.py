"""Frames with timestamps, from an RTSP camera, a webcam or a video file."""
import collections
import logging
import math
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import cv2
import numpy as np

log = logging.getLogger("roadsense.video")
PH_TZ = timezone(timedelta(hours=8))


@dataclass
class Frame:
    index: int
    t: float            # seconds on a steady clock; use differences only
    wall: datetime      # real time, for the violation record
    image: np.ndarray


def parse_source(source):
    source = str(source).strip()
    return int(source) if source.isdigit() else source


def is_network_stream(source):
    return isinstance(source, str) and source.lower().startswith(("rtsp://", "rtsps://", "http://", "https://"))


class StreamClock:
    """When was each frame of a network stream taken?

    Stamping a frame with the moment it arrives is right only while frames arrive evenly. They do not always:
    when the laptop is busy for a moment (Windows Update, a virus scan, the GPU loading a model) the frames of
    that moment wait in the network buffer and then arrive all at once, a few milliseconds apart. A vehicle
    that moved 1.5 m in that second would seem to have moved it in a few milliseconds: a false speeding record.
    On a fresh connection the camera may also start with a second or two of older frames, sent in one burst.

    The camera puts its own timestamp on every frame (the stream's PTS), with the true spacing. This turns
    those into times on the laptop's steady clock: time = PTS + offset, where the offset is the smallest
    (arrival - PTS) seen in the last `window_s` seconds, i.e. the delay of the frames that came through
    fastest. Frames that waited get their true, earlier time. The burst of old frames at the start of a
    connection is dropped (it shows the past, and the offset is not known yet).

    It falls back to arrival times, as before, when the camera gives no usable timestamps, or when its
    clock runs at the wrong rate."""

    def __init__(self, window_s=30.0, max_backlog_s=6.0, max_rate_error=0.01, check_every_s=60.0):
        self.window_s, self.max_backlog_s = window_s, max_backlog_s
        self.max_rate_error, self.check_every_s = max_rate_error, check_every_s
        self.use_pts = True          # False after the camera's timestamps proved unusable
        self.dropped = 0             # old frames dropped at connection starts
        self._last_t = -math.inf
        self.reset()

    def reset(self):
        """A new connection: its timestamps start over."""
        self._win = collections.deque()      # (arrival, offset), offsets increasing (a running minimum)
        self._prev = None                    # (arrival, pts) of the previous frame
        self._catching_up = True
        self._backlog = 0.0
        self._check = None                   # (arrival, offset) at the start of the clock-rate check
        self._strikes = 0                    # clock-rate checks in a row that failed
        self._bad = 0

    def _segment(self):
        self._win.clear()
        self._check = None

    def stamp(self, arrival, pts):
        """The time a frame was taken, on the time.monotonic() clock, or None to drop the frame."""
        valid = pts is not None and math.isfinite(pts) and pts > 0
        if not self.use_pts or not valid:
            if self.use_pts and not valid:
                self._bad += 1
                if self._bad >= 50:
                    self._give_up("the camera sends no frame timestamps")
            return self._out(arrival)
        self._bad = 0
        prev, self._prev = self._prev, (arrival, pts)
        if prev is None:
            # First frame of a connection: whether it is part of an old burst shows only with the next one.
            return None if self._catching_up else self._out(arrival)
        dp, da = pts - prev[1], arrival - prev[0]
        if dp <= 0 or dp > 5.0:
            # The timestamps jumped (the camera restarted its stream): measure the delay afresh.
            self._segment()
        elif self._catching_up:
            if da < 0.3 * dp and self._backlog < self.max_backlog_s:
                self._backlog += dp          # still the burst of old frames
                self.dropped += 1
                return None
            self._catching_up = False
        offset = arrival - pts
        while self._win and self._win[-1][1] >= offset:
            self._win.pop()
        self._win.append((arrival, offset))
        while self._win[0][0] < arrival - self.window_s:
            self._win.popleft()
        lowest = self._win[0][1]
        if self._check is None:
            self._check = (arrival, lowest)
        elif arrival - self._check[0] >= self.check_every_s:
            rate_error = (lowest - self._check[1]) / (arrival - self._check[0])
            # A clock that runs at the wrong rate keeps failing; a minute of a busy network does not.
            self._strikes = self._strikes + 1 if abs(rate_error) > self.max_rate_error else 0
            if self._strikes >= 3:
                self._give_up(f"the camera's clock runs {100 * rate_error:+.1f}% off the laptop's")
                return self._out(arrival)
            self._check = (arrival, lowest)
        return self._out(min(arrival, pts + lowest))

    def _give_up(self, why):
        if self.use_pts:
            log.warning("Timing frames by their arrival instead of the camera's timestamps: %s.", why)
        self.use_pts = False

    def _out(self, t):
        t = max(t, self._last_t + 1e-4)      # never backwards
        self._last_t = t
        return t


class FrameSource:
    OPEN_TIMEOUT_MS = 10000     # a camera that does not answer within this is tried again
    READ_TIMEOUT_MS = 5000      # a stream that stops sending is noticed after about three of these

    def __init__(self, source, realtime=False, reconnect_delay=3.0, camera_audio_off=True, opener=None):
        self.source = parse_source(source)
        self.camera_audio_off = camera_audio_off
        self.realtime = realtime            # files: play at normal speed instead of as fast as possible
        self.reconnect_delay = reconnect_delay
        self._stop = threading.Event()
        self.is_file = isinstance(self.source, str) and os.path.isfile(self.source)
        self._opener = opener or self._open_capture
        self.clock = StreamClock() if is_network_stream(self.source) else None
        self.connected = False
        self.ever_connected = False
        self._retrying_at = None            # time of the last reconnect attempt, while disconnected
        self._last_picture = None           # when the reader last got a picture from the camera (its own thread)
        # A frame that waited longer than this while a newer one is ready is skipped (max_frame_lag_s): when the
        # detector cannot keep up with the camera, it works on what the camera sees now instead of falling
        # seconds behind it (it used to keep up to 60 frames, about 4 s, and so did the live feed drawn from it).
        # It handles just as many frames a second either way; a vehicle's speed comes from each frame's own time.
        self.max_lag_s = 1.0
        self.skipped = 0                    # frames skipped to stay live, since the start

    def close(self):
        self._stop.set()

    def retry_activity(self):
        """When the reader last tried to reconnect, or got the camera back. While it keeps trying it is alive, so
        restarting the program would not help. The moment of reconnecting counts too: the first picture still
        has to reach the main loop, and a long outage must not look like a stuck program right then. While
        connected this time only gets older, so a main loop that hangs later is still noticed."""
        return self._retrying_at

    def picture_age(self):
        """Seconds since the camera reader last got a picture (None before the first). The reader runs on its own
        thread, so this is about the camera itself, not about how busy the main loop is."""
        return None if self._last_picture is None else time.monotonic() - self._last_picture

    def frames(self):
        if self.is_file:
            yield from self._file_frames()
        else:
            yield from self._live_frames()

    # ---- video file ----
    def _file_frames(self):
        cap = cv2.VideoCapture(self.source)
        if not cap.isOpened():
            raise RuntimeError(f"Could not open the video file: {self.source}")
        fps = cap.get(cv2.CAP_PROP_FPS) or 15.0
        start = datetime.now(PH_TZ)
        began = time.monotonic()
        idx = 0
        try:
            while not self._stop.is_set():
                ok, image = cap.read()
                if not ok:
                    break
                ms = cap.get(cv2.CAP_PROP_POS_MSEC)
                t = ms / 1000.0 if ms and ms > 0 else idx / fps
                if self.realtime:
                    delay = t - (time.monotonic() - began)
                    if delay > 0:
                        time.sleep(delay)
                yield Frame(idx, t, start + timedelta(seconds=t), image)
                idx += 1
        finally:
            cap.release()

    # ---- live stream ----
    def _no_camera_audio(self):
        """Ask for the camera's picture only. The sound of the system comes from the external microphone;
        the camera's own microphone is never requested, recorded or heard (OpenCV also never plays sound)."""
        if not (self.camera_audio_off and isinstance(self.source, str)
                and self.source.lower().startswith(("rtsp://", "rtsps://"))):
            return
        options = os.environ.get("OPENCV_FFMPEG_CAPTURE_OPTIONS", "")
        if "allowed_media_types" not in options:       # keep what the user set, or OpenCV's own default (tcp)
            os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = (options or "rtsp_transport;tcp") + "|allowed_media_types;video"

    def _open_capture(self):
        self._no_camera_audio()
        if is_network_stream(self.source):
            # Without time-outs a dead camera can keep OpenCV waiting for a very long time.
            cap = cv2.VideoCapture(self.source, cv2.CAP_FFMPEG,
                                   [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, self.OPEN_TIMEOUT_MS,
                                    cv2.CAP_PROP_READ_TIMEOUT_MSEC, self.READ_TIMEOUT_MS])
        else:
            cap = cv2.VideoCapture(self.source)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        return cap

    def _open(self):
        self._retrying_at = time.monotonic()
        try:
            cap = self._opener()
        except Exception as exc:  # noqa: BLE001 - try again, the camera may be rebooting
            log.debug("Opening the camera failed: %s", exc)
            cap = None
        self._retrying_at = time.monotonic()
        if self.clock:
            self.clock.reset()
        return cap

    def _reader(self, buf):
        """Read continuously so the camera's buffer never backs up. Each frame gets the time it was taken
        (see StreamClock), so a slow consumer drops old frames instead of skewing the times."""
        cap, idx = self._open(), 0
        down_since, warned = None, 0.0
        while not self._stop.is_set():
            try:
                ok = cap is not None and cap.isOpened()
                image = None
                if ok:
                    ok, image = cap.read()
                    ok = ok and image is not None
                if not ok:
                    now = time.monotonic()
                    if self.connected or down_since is None:
                        down_since, warned = now, now
                        if self.ever_connected:
                            log.warning("Lost the camera stream. Reconnecting every %.0f s.", self.reconnect_delay)
                        else:
                            log.warning("Cannot open the camera stream. Check the RTSP address in the config and "
                                        "the user name and password of the Tapo camera account (Tapo app > camera "
                                        "> Settings > Advanced settings > Camera account). Trying every %.0f s.",
                                        self.reconnect_delay)
                    elif now - warned >= 60:
                        warned = now
                        log.warning("Still no camera picture after %.0f s. Check the camera's power, its cable, "
                                    "the network switch and the camera account. Still trying.", now - down_since)
                    self.connected = False
                    if cap is not None:
                        cap.release()
                    if self._stop.wait(self.reconnect_delay):
                        break
                    cap = self._open()
                    continue
                arrival, wall = time.monotonic(), datetime.now(PH_TZ)
                self._last_picture = arrival
                if not self.connected:
                    self.ever_connected = True
                    self._retrying_at = arrival
                    if down_since is not None:
                        log.info("Camera picture is back after %.0f s.", arrival - down_since)
                    self.connected, down_since = True, None
                t = arrival
                if self.clock:
                    t = self.clock.stamp(arrival, cap.get(cv2.CAP_PROP_POS_MSEC) / 1000.0)
                    if t is None:
                        continue             # an old frame from the burst at the start of a connection
                buf.append((arrival, Frame(idx, t, wall - timedelta(seconds=arrival - t), image)))
                idx += 1
            except Exception:  # noqa: BLE001 - the reader must never die quietly
                log.exception("Camera reader error. Reconnecting.")
                self.connected = False
                try:
                    if cap is not None:
                        cap.release()
                except Exception:  # noqa: BLE001
                    pass
                if self._stop.wait(self.reconnect_delay):
                    break
                cap = self._open()
        if cap is not None:
            cap.release()

    def _live_frames(self):
        buf = collections.deque(maxlen=60)
        thread = threading.Thread(target=self._reader, args=(buf,), name="roadsense-camera", daemon=True)
        thread.start()
        while not self._stop.is_set():
            try:
                arrival, frame = buf.popleft()
            except IndexError:
                time.sleep(0.003)
                continue
            if buf and self.max_lag_s and time.monotonic() - arrival > self.max_lag_s:
                self.skipped += 1           # (a newer frame is waiting: this one is too old to be worth it)
                continue
            yield frame

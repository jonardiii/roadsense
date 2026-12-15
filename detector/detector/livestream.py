"""The live feed with sound, and the last minutes of it to rewind, like a CCTV recorder or YouTube Live.

The picture the detector draws (boxes, speeds, plates) and the sound of the external microphone are encoded
together by ffmpeg into HLS: a playlist (live.m3u8) and two-second pieces (seg_*.ts) in the `live` folder. The
web page plays them with its own player: pause, rewind up to `dvr_minutes`, and jump back to live. Pieces older
than that are deleted as new ones are written, so the folder stays at a fixed size (about 2 to 4 MB a minute).

Picture and sound are kept in step on one clock (time.monotonic()): every picture and every block of sound
carries the time it arrived, and both are written at fixed positions on that clock, one picture every 1/fps
seconds and the sound sample by sample. Pictures are written `render_delay_s` after they arrived (the detector
needs a moment to draw them), and the camera's picture shows a moment `audio_lag_s` after the microphone heard
it, so the sound is delayed by both to match (on that clock: the sound track starts with the picture). When the camera is away the picture says so and the sound goes on;
when the microphone is away, silence fills in.
"""
import collections
import glob
import logging
import os
import socket
import subprocess
import threading
import time

import cv2
import numpy as np

log = logging.getLogger("roadsense.livestream")


_WORKS = {}     # (ffmpeg path, encoder) -> whether that encoder works on this computer (tried once)
_NVENC = _WORKS  # (older name)

# The video encoders the live feed can use, besides the processor's (libx264):
#   qsv    Intel Quick Sync, the video engine of the laptop's built-in graphics: a block of its own, beside what
#          draws the website, so the processor is spared and the RTX is left to the models alone ("auto")
#   nvenc  the NVIDIA card's video encoder: on this laptop, running it beside the models made CUDA fail with
#          "out of memory" (with the system memory nearly full), so it is only used when asked for
_TEST_FMT = {"qsv": "nv12", "nvenc": "yuv420p"}
_CODEC = {"qsv": "h264_qsv", "nvenc": "h264_nvenc"}


def encoder_works(exe, kind, timeout=20):
    """Whether this ffmpeg can encode with `kind` ("qsv" or "nvenc") here, tried once with a tiny clip. No such
    chip, an old driver or an ffmpeg built without it: False, and the processor encodes as before."""
    key = (exe, kind)
    if key in _WORKS:
        return _WORKS[key]
    ok = False
    try:
        flags = 0x08000000 if os.name == "nt" else 0
        r = subprocess.run([exe, "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "lavfi",
                            "-i", "color=black:s=320x240:r=12", "-frames:v", "6", "-pix_fmt", _TEST_FMT[kind],
                            "-c:v", _CODEC[kind], "-f", "null", "-"], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=timeout, creationflags=flags)
        ok = r.returncode == 0
    except Exception:  # noqa: BLE001 - not there, or it hung: the processor it is
        ok = False
    _WORKS[key] = ok
    return ok


def nvenc_works(exe, timeout=20):
    return encoder_works(exe, "nvenc", timeout)


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class LiveStream:
    def __init__(self, folder="live", fps=12.0, size=(1280, 720), audio_rate=16000, audio_lag_s=1.0,
                 dvr_minutes=30.0, segment_s=1.0, crf=28, render_delay_s=0.5, exe=None, encoder="auto",
                 online_width=0, online_crf=30, online_segment_s=2.0):
        from .clips import ffmpeg_path
        self.folder = folder
        # size None: the camera's own size, taken from the first picture (the feed starts once it has one)
        self.fps, self.rate = float(fps), int(audio_rate)
        self.size = None if size is None else (int(size[0]) // 2 * 2, int(size[1]) // 2 * 2)
        self.audio_lag_s, self.segment_s, self.crf = float(audio_lag_s), float(segment_s), int(crf)
        self.render_delay_s = float(render_delay_s)
        self.keep = max(3, int(round(dvr_minutes * 60.0 / segment_s)))
        self.exe = exe or ffmpeg_path()
        # who encodes the picture (live_encoder in the settings): "auto" = Intel Quick Sync when it works, else the
        # processor; or "qsv", "nvenc" or "cpu" to choose
        self.encoder = str(encoder or "auto").strip().lower()
        # A second, lighter copy of the feed for watching online (the website plays it to anyone not on this
        # laptop), as YouTube sends a smaller stream over a slower line: the camera's own picture stays for the
        # laptop, and online it plays a little further behind, without stopping to load. 0: no second copy.
        self.online_width = int(online_width or 0) // 2 * 2
        self.online_crf, self.online_segment_s = int(online_crf), float(online_segment_s)
        self._failed = set()                 # encoders that stopped mid-run: not tried again until a restart
        self._frames = collections.deque()   # (arrival time, picture at the stream's size), oldest first
        self._frames_lock = threading.Lock()
        # When the detector cannot keep up with the camera (its queue of frames is full), the pictures it hands over
        # were taken seconds ago. They are still shown, as clear as ever, just that much later (and the sound with
        # them); only when no picture comes at all is the camera away.
        self._added = None                   # time.monotonic() the newest picture was handed over
        self._behind = 0.0                   # how far the pictures run behind, beyond render_delay_s (smoothed)
        self._sound = collections.deque()    # (arrival time of its first sample, int16 samples) from the microphone
        self._sound_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self.running = False                 # True while ffmpeg is writing the stream

    @property
    def ready(self):
        return self.exe is not None

    # ---- fed by the detector ----
    def add_frame(self, image, t=None):
        """The newest picture (the one with boxes and speeds) and the time.monotonic() it arrived from the camera."""
        now = time.monotonic()
        t = now if t is None else t
        behind = max(0.0, now - t - self.render_delay_s)
        with self._frames_lock:
            # smoothed over a few seconds, so the picture and the sound do not jump with every frame
            self._behind = behind if self._added is None else self._behind + 0.05 * (behind - self._behind)
            self._added = now
            if self._frames and t - self._frames[-1][0] < 0.5 / self.fps:
                return                           # twice the stream's rate is plenty
        if self.size is None:
            ih, iw = image.shape[:2]
            self.size = (iw // 2 * 2, ih // 2 * 2)
        # kept as YUV 4:2:0, the encoder's own format: half the memory of BGR (the few seconds kept of a 1636 x 1854
        # live picture took about 600 MB, on a laptop with 8 GB) and half the bytes through the pipe, and ffmpeg
        # no longer converts every picture itself (a third less of its processor time, measured)
        small = cv2.cvtColor(self._fit(image), cv2.COLOR_BGR2YUV_I420)
        with self._frames_lock:
            self._frames.append((t, small))
            keep_s = self.render_delay_s + 4.0
            while self._frames and self._frames[0][0] < t - keep_s:
                self._frames.popleft()

    def add_audio(self, samples, t0=None):
        """Microphone samples (-1..1) at audio_rate. t0 is the wall time (time.time()) of the first sample."""
        pcm = (np.clip(np.asarray(samples, np.float32).reshape(-1), -1.0, 1.0) * 32767.0).astype(np.int16)
        now = time.monotonic()
        start = now - len(pcm) / self.rate if t0 is None else now - (time.time() - t0)
        with self._sound_lock:
            self._sound.append((start, pcm))
            # each block waits `_delay()` before it is written; one nobody took by then and 10 s more (the encoder
            # is restarting) is let go, so it stays bounded
            while self._sound and (len(self._sound) > 20000 or self._sound[0][0] < now - self._delay() - 10.0):
                self._sound.popleft()

    def _delay(self):
        """How long the sound waits before it is written: the camera's lag, the moment the detector takes to draw a
        picture, and half a picture period (each picture is on screen, on average, that long after it arrived).
        The sound is placed later on the one clock (not shifted with ffmpeg's -itsoffset): the sound track then
        starts with the picture, with silence for those first seconds, and a browser can play the feed from its
        very first second (with the sound starting seconds after the picture, Chrome refused the first pieces)."""
        return self.audio_lag_s + self.render_delay_s + 0.5 / self.fps

    # ---- running ----
    def start(self):
        if not self.ready:
            log.warning("Live feed with sound is off: ffmpeg is missing (pip install imageio-ffmpeg).")
            return False
        os.makedirs(self.folder, exist_ok=True)
        # The last run's playlist and pieces are taken away now, not when the new stream begins (once the models are
        # loaded): the video server is up at once, and a web page opened meanwhile played the old minutes, came to
        # their end and stood still there, "connected", until it was reloaded.
        self._clear()
        self._thread = threading.Thread(target=self._run, name="roadsense-livestream", daemon=True)
        self._thread.start()
        return True

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(10)

    def _clear(self):
        for path in glob.glob(os.path.join(self.folder, "*")) + glob.glob(os.path.join(self.folder, "online", "*")):
            if path.endswith((".ts", ".m3u8", ".tmp")):
                try:
                    os.remove(path)
                except OSError:
                    pass

    def _run(self):
        while not self._stop.is_set():
            try:
                self._session()
            except Exception:  # noqa: BLE001 - the live feed must never take the detector down
                log.exception("The live feed stopped. Starting it again in 5 s.")
            self.running = False
            if self._stop.wait(5.0):
                break

    def online(self):
        """Whether the lighter copy for online viewers is made (it is smaller than the main one)."""
        return 0 < self.online_width < (self.size[0] if self.size else 1 << 30)

    def _hls(self, folder, segment_s):
        keep = max(3, int(round(self.keep * self.segment_s / segment_s)))
        return ["-f", "hls", "-hls_time", f"{segment_s:g}", "-hls_list_size", str(keep),
                "-hls_flags", "delete_segments+program_date_time+independent_segments+temp_file",
                "-hls_start_number_source", "epoch",
                "-hls_segment_filename", os.path.join(folder, "seg_%d.ts"),
                os.path.join(folder, "live.m3u8")]

    def _command(self, port, kind=None):
        w, h = self.size
        gop = max(1, int(round(self.fps * self.segment_s)))
        cmd = [self.exe, "-hide_banner", "-loglevel", "error", "-nostdin",
               "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{w}x{h}", "-r", f"{self.fps:g}", "-i", "pipe:0",
               "-f", "s16le", "-ar", str(self.rate), "-ac", "1", "-i", f"tcp://127.0.0.1:{port}?listen=1",
               "-map", "0:v", "-map", "1:a",
               *self._video_args(gop, kind),
               "-c:a", "aac", "-b:a", "64k", "-ar", "48000",
               *self._hls(self.folder, self.segment_s)]
        if self.online():
            # the same pictures and sound, made smaller, a little more compressed, in longer pieces (fewer trips
            # through the internet): the second output of the same ffmpeg, so both stay exactly in step
            folder = os.path.join(self.folder, "online")
            os.makedirs(folder, exist_ok=True)
            ogop = max(1, int(round(self.fps * self.online_segment_s)))
            vargs = self._video_args(ogop, kind, crf=self.online_crf)
            cmd += ["-map", "0:v", "-map", "1:a", "-vf", f"scale={self.online_width}:-2", *vargs,
                    "-c:a", "aac", "-b:a", "48k", "-ar", "48000", *self._hls(folder, self.online_segment_s)]
        return cmd

    def behind_s(self):
        """How far the detector's picture runs behind the camera, in seconds (smoothed): beyond the short moment
        it always takes to draw, this is time the detector spends catching up when it cannot keep pace."""
        return self.render_delay_s + self._behind

    @property
    def _nvenc_failed(self):                 # (older name)
        return "nvenc" in self._failed

    @_nvenc_failed.setter
    def _nvenc_failed(self, value):
        (self._failed.add if value else self._failed.discard)("nvenc")

    def codec(self):
        """Which encoder this session uses: "qsv", "nvenc" or "cpu"."""
        wanted = {"auto": ["qsv"], "qsv": ["qsv"], "nvenc": ["nvenc"]}.get(self.encoder, [])
        for kind in wanted:
            if kind not in self._failed and encoder_works(self.exe, kind):
                return kind
        return "cpu"

    def use_nvenc(self):
        return self.codec() == "nvenc"

    def _video_args(self, gop, kind=None, crf=None):
        kind = kind or self.codec()
        crf = self.crf if crf is None else int(crf)
        if kind == "qsv":
            # the same look as the processor's (-global_quality is Quick Sync's crf), no pictures held back, and
            # a key picture at the start of every piece
            return ["-c:v", "h264_qsv", "-preset", "veryfast", "-global_quality", str(crf), "-look_ahead", "0",
                    "-pix_fmt", "nv12", "-g", str(gop), "-bf", "0", "-forced_idr", "1", "-idr_interval", "0"]
        if kind == "nvenc":
            return ["-c:v", "h264_nvenc", "-preset", "p4", "-tune", "ll", "-rc", "vbr", "-cq", str(crf),
                    "-b:v", "0", "-pix_fmt", "yuv420p", "-g", str(gop), "-bf", "0", "-no-scenecut", "1",
                    "-forced-idr", "1", "-strict_gop", "1"]
        return ["-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency", "-crf", str(crf),
                "-pix_fmt", "yuv420p", "-g", str(gop), "-keyint_min", str(gop), "-sc_threshold", "0"]

    def _session(self):
        while self.size is None:                # the camera's own size: wait for its first picture
            if self._stop.wait(0.2):
                return
        self._clear()
        port = _free_port()
        flags = 0x08000000 if os.name == "nt" else 0          # no console window on Windows
        errlog = open(os.path.join(self.folder, "ffmpeg.log"), "wb")
        kind = self.codec()
        began = time.monotonic()
        proc = subprocess.Popen(self._command(port, kind), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                stderr=errlog, creationflags=flags)
        sock = None
        try:
            # one picture first: ffmpeg reads the picture input before it opens the sound input
            frame_no, start = 0, time.monotonic()
            proc.stdin.write(self._picture(start - self.render_delay_s))
            proc.stdin.flush()
            frame_no = 1
            deadline = time.monotonic() + 15
            while sock is None:
                if proc.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("ffmpeg did not start the live feed")
                try:
                    sock = socket.create_connection(("127.0.0.1", port), timeout=2)
                except OSError:
                    time.sleep(0.05)
            sock.settimeout(10)
            # the sound starts at the same moment as the first picture: silence for the time spent connecting
            with self._sound_lock:
                self._sound.clear()
            ended = threading.Event()
            failed = []

            def sound_writer():
                # sound: every block at the place its time gives it (silence where the microphone gave nothing)
                pos = [0]
                try:
                    while not (self._stop.is_set() or ended.is_set()):
                        chunk = self._take_sound(start, pos)
                        if chunk is not None and len(chunk):
                            sock.sendall(chunk.tobytes())
                        time.sleep(0.02)
                except Exception as exc:  # noqa: BLE001
                    failed.append(exc)
                    ended.set()

            # pictures and sound go through separate threads: a full pipe on one must never hold up the other
            sound = threading.Thread(target=sound_writer, name="roadsense-livestream-sound", daemon=True)
            sound.start()
            self.running = True
            where = {"qsv": "the built-in graphics (Quick Sync)", "nvenc": "the NVIDIA card (NVENC)"}.get(kind, "the processor")
            log.info("Live feed with sound is on, encoded on %s (the last %.0f minutes can be rewound on the web page). "
                     "The sound waits %.1f s for the camera's picture (video_lag_s %.1f).",
                     where, self.keep * self.segment_s / 60.0, self._delay(), self.audio_lag_s)
            if self.online():
                log.info("Live feed online: a lighter copy, %d wide in %g-second pieces, for anyone watching from "
                         "outside this laptop; this laptop gets the full %dx%d picture.", self.online_width,
                         self.online_segment_s, self.size[0], self.size[1])
            try:
                while not (self._stop.is_set() or ended.is_set()):
                    # pictures: exactly one per 1/fps since the start (catching up if ffmpeg was slow)
                    while frame_no <= (time.monotonic() - start) * self.fps:
                        proc.stdin.write(self._picture(start + frame_no / self.fps - self.render_delay_s))
                        frame_no += 1
                    if proc.poll() is not None:
                        raise RuntimeError("ffmpeg ended")
                    time.sleep(0.01)
            finally:
                ended.set()
                sound.join(5)
            if failed:
                raise RuntimeError(f"sound to ffmpeg failed: {failed[0]}")
        finally:
            self.running = False
            for close in (lambda: sock and sock.close(), lambda: proc.stdin.close()):
                try:
                    close()
                except Exception:  # noqa: BLE001
                    pass
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            errlog.close()
            # NVENC worked in the test but this session ended within a minute (busy encoder, a driver change):
            # the processor encodes from the next session on, so the live feed keeps going
            if kind != "cpu" and not self._stop.is_set() and time.monotonic() - began < 60:
                self._failed.add(kind)
                log.warning("The %s video encoder stopped. The live feed goes on, encoded on the processor.",
                            {"qsv": "Quick Sync", "nvenc": "NVENC"}[kind])

    def _take_sound(self, start, pos):
        """The sound to write next. pos[0] is how many samples have been written since `start`. Each block from
        the microphone goes where its arrival time puts it: a small difference is absorbed (the blocks stay
        seamless), a gap is filled with silence, an overlap is cut. When nothing has come for half a second
        (the microphone is away), silence keeps the sound going up to a little before now."""
        out = []
        now_pos = int((time.monotonic() - start) * self.rate)
        slack = int(0.06 * self.rate)
        # when the pictures run behind the camera, the sound waits for them: a block is written only once its
        # place (its time plus that delay) has come, so the sound goes out at the pace of the clock, in step
        late = int(round((self._behind + self._delay()) * self.rate))
        with self._sound_lock:
            blocks = []
            while self._sound and int(round((self._sound[0][0] - start) * self.rate)) + late <= now_pos:
                blocks.append(self._sound.popleft())
        for t, pcm in blocks:
            at = int(round((t - start) * self.rate)) + late
            if at > pos[0] + slack:                       # a gap: the microphone dropped out for a moment
                out.append(np.zeros(at - pos[0], np.int16))
                pos[0] = at
            elif at < pos[0] - slack:                     # overlaps sound already written: keep only the new part
                pcm = pcm[pos[0] - at:]
                if not len(pcm):
                    continue
            out.append(pcm)
            pos[0] += len(pcm)
        if pos[0] < now_pos - self.rate // 2:             # nothing for a while: silence up to 0.2 s before now
            fill = now_pos - self.rate // 5 - pos[0]
            out.append(np.zeros(fill, np.int16))
            pos[0] += fill
        return np.concatenate(out) if out else None

    def _picture(self, at):
        """The picture that arrived last before `at` (a time.monotonic()), or, while the detector runs behind the
        camera, before `at` that much earlier; while the camera is away (no picture for 3 s), that last picture
        dimmed (or a dark frame if there was none), so the recording shows when the camera was gone."""
        w, h = self.size
        with self._frames_lock:
            frames = list(self._frames)
            added, behind = self._added, self._behind
        away = added is None or time.monotonic() - added > 3.0
        at -= behind
        img = None
        for t, f in frames:
            if t <= at:
                img = (t, f)
            else:
                break
        if img is None and frames:
            img = frames[0]
        if img is None or away:
            # no words in the picture: the web page shows its own "Camera reconnecting" indicator over it
            return (self._dark_card() if img is None else self._dimmed(img[1])).tobytes()
        return img[1].tobytes()

    # A quarter of the light (the pictures are kept as YUV 4:2:0, TV range: black is 16, grey colour is 128)
    _DIM_Y = np.clip(16 + (np.arange(256) - 16) * 0.25, 0, 255).astype(np.uint8)
    _DIM_UV = np.clip(128 + (np.arange(256) - 128) * 0.25, 0, 255).astype(np.uint8)

    def _dimmed(self, yuv):
        h = self.size[1]
        out = np.empty_like(yuv)
        out[:h] = cv2.LUT(yuv[:h], self._DIM_Y)
        out[h:] = cv2.LUT(yuv[h:], self._DIM_UV)
        return out

    def _dark_card(self):
        w, h = self.size
        if getattr(self, "_card", (None,))[0] != (w, h):
            self._card = ((w, h), cv2.cvtColor(np.full((h, w, 3), 18, np.uint8), cv2.COLOR_BGR2YUV_I420))
        return self._card[1]

    def as_bgr(self, raw):
        """A picture as the stream gets it (raw YUV 4:2:0 bytes from _picture), back in BGR: for checks and tests."""
        w, h = self.size
        return cv2.cvtColor(np.frombuffer(raw, np.uint8).reshape(h * 3 // 2, w), cv2.COLOR_YUV2BGR_I420)

    def _fit(self, img):
        """Scale to the stream's size, keeping the shape (black bars if the camera's shape differs)."""
        w, h = self.size
        ih, iw = img.shape[:2]
        if (iw, ih) == (w, h):
            return img
        s = min(w / iw, h / ih)
        nw, nh = max(2, int(iw * s)), max(2, int(ih * s))
        small = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)
        if (nw, nh) == (w, h):
            return small
        out = np.zeros((h, w, 3), np.uint8)
        x, y = (w - nw) // 2, (h - nh) // 2
        out[y:y + nh, x:x + nw] = small
        return out

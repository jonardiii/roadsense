"""Short video clips as evidence: a few seconds before a violation and a few seconds after it.

The newest frames are kept in memory as small JPEGs. When a violation happens the clip is cut from
them, the frames that arrive afterwards are added, and the whole thing is encoded to an MP4 that a
browser can play. Encoding runs in a background thread so the detector never stops for it.

It needs ffmpeg. `pip install imageio-ffmpeg` brings a copy, nothing else to install.
"""
import collections
import io
import logging
import os
import subprocess
import tempfile
import threading
import wave
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

log = logging.getLogger("roadsense.clips")
MAX_CLIP_BYTES = 25 * 1024 * 1024   # the website accepts up to 30 MB


def ffmpeg_path():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001 - missing package or no bundled binary
        return None


class ClipRecorder:
    def __init__(self, before_s=7.0, after_s=3.0, width=960, fps=12.0, crf=28, quality=70, background=False,
                 compose=None):
        self.audio_rate = 16000
        self.audio_lag_s = 0.0      # the picture arrives this much later than the sound (set by the program)
        self.audio_on = False       # set True when a microphone feeds add_audio()
        self._audio = collections.deque()   # (wall time of first sample, int16 samples)
        self.before_s, self.after_s = float(before_s), float(after_s)
        self.width, self.fps, self.crf, self.quality = int(width), float(fps), int(crf), int(quality)
        self.exe = ffmpeg_path()
        self._keep_s = self.before_s + self.after_s + 6.0
        self._frames = collections.deque()      # (time, jpeg bytes), newest last
        self._last_added = -1e9
        self._jobs = []                          # clips still waiting for their last frames
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="clips")
        # compose(picture, extra) -> the clip's picture, when the recordings have a layout of their own (clip_layout
        # "pip": the speed camera's picture with the plate camera's in its corner) while the live feed shows both
        # side by side. It is made here, only for the frames kept (clip_fps), and on the clips' own thread: 23 ms a
        # picture that the camera's loop does not spend. All in One (the default) needs none: it is the speed
        # camera's picture as drawn.
        self.compose = compose
        # background=True (the detector): each frame is shrunk and compressed on a thread of its own, in order,
        # instead of on the camera's loop, where it took 5 to 14 ms of every frame. The picture handed over is never
        # drawn on afterwards (run_detector), so it can be read later.
        self._queue = None
        if background:
            import queue
            self._queue = queue.Queue(maxsize=48)
            self._dropped = 0
            threading.Thread(target=self._work, name="clip-frames", daemon=True).start()

    @property
    def ready(self):
        return self.exe is not None

    def add(self, image, stamp, extra=None):
        """Offer every frame. Frames closer together than 1/fps are skipped. With `compose`, the clip's picture is
        compose(image, extra), made later on the clips' thread (neither is drawn on afterwards)."""
        if not self.ready:                  # no ffmpeg: no video, but sound clips still need the clock
            self._check_jobs(stamp)
            return
        if stamp < self._last_added - 2.0:
            # Windows set the clock back (time sync): frames stamped "in the future" would never leave memory and
            # waiting clips would wait for that long. Finish the waiting clips now and start over.
            log.warning("The computer's clock went back %.0f s. Finishing the waiting video clips now.",
                        self._last_added - stamp)
            with self._lock:
                self._frames.clear()
            self.flush()
            self._last_added = -1e9
        if stamp - self._last_added < 1.0 / self.fps - 1e-6:
            self._later(None, stamp)
            return
        self._last_added = stamp
        self._later(image, stamp, extra)

    def _later(self, image, stamp, extra=None):
        """Store the frame (None: only the clock moved), on the background thread when there is one."""
        if self._queue is None:
            self._store(image, stamp, extra)
            return
        try:
            self._queue.put_nowait((image, stamp, extra))
        except Exception:  # noqa: BLE001 - queue.Full: the computer is very busy; a clip frame less is fine
            self._dropped += 1
            if self._dropped in (1, 100) or self._dropped % 1000 == 0:
                log.warning("Video clips: %d frames skipped (the computer is busy).", self._dropped)

    def _work(self):
        while True:
            image, stamp, extra = self._queue.get()
            try:
                self._store(image, stamp, extra)
            except Exception:  # noqa: BLE001 - a clip frame must never stop the clips
                log.exception("Could not store a frame for the video clips.")
            finally:
                self._queue.task_done()

    def wait(self, timeout=5.0):
        """Until every frame handed over so far is stored (tests; the end of a video file)."""
        if self._queue is None:
            return
        import time as _time
        end = _time.monotonic() + timeout
        while self._queue.unfinished_tasks and _time.monotonic() < end:
            _time.sleep(0.01)

    def _store(self, image, stamp, extra=None):
        if image is None:
            self._check_jobs(stamp)
            return
        if self.compose is not None and extra is not None:
            image = self.compose(image, extra)
        h, w = image.shape[:2]
        new_w = (min(self.width, w) if self.width > 0 else w) // 2 * 2     # 0: the camera's own size; encoders need even sizes
        new_h = max(2, int(round(h * new_w / w / 2)) * 2)
        # area averaging only for a big reduction (more than half), where a plain linear shrink would shimmer; for
        # a smaller one linear looks the same and is many times quicker
        how = cv2.INTER_AREA if new_w < w * 0.5 else cv2.INTER_LINEAR
        small = image if (new_w, new_h) == (w, h) else cv2.resize(image, (new_w, new_h), interpolation=how)
        ok, buf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, self.quality])
        if not ok:
            return
        item = (stamp, buf.tobytes())
        with self._lock:
            self._frames.append(item)
            while self._frames and stamp - self._frames[0][0] > self._keep_s:
                self._frames.popleft()
            for job in self._jobs:
                if stamp <= job["end"]:
                    job["frames"].append(item)
        self._check_jobs(stamp)

    def add_audio(self, samples, t0):
        """Microphone samples (-1..1) whose first sample was recorded at wall time t0."""
        pcm = (np.clip(np.asarray(samples, np.float32).reshape(-1), -1.0, 1.0) * 32767.0).astype(np.int16)
        with self._lock:
            if self._audio and t0 < self._audio[-1][0] - 2.0:
                self._audio.clear()            # the clock went back: older sound would never be let go
            self._audio.append((t0, pcm))
            horizon = t0 - (self._keep_s + self.audio_lag_s + 6.0)
            while self._audio and self._audio[0][0] < horizon:
                self._audio.popleft()

    def _audio_for(self, start, end):
        """Sound for the picture window [start, end]. The picture is late by audio_lag_s, so the sound
        for it was recorded that much earlier. Returns int16 bytes exactly as long as the window, or None."""
        if not self.audio_on:
            return None
        sr = self.audio_rate
        n = int(round((end - start) * sr))
        t_from = start - self.audio_lag_s
        out = np.zeros(n, np.int16)
        filled = 0
        with self._lock:
            chunks = list(self._audio)
        for t0, pcm in chunks:
            i = int(round((t0 - t_from) * sr))
            lo, hi = max(0, i), min(n, i + len(pcm))
            if hi > lo:
                out[lo:hi] = pcm[lo - i:hi - i]
                filled += hi - lo
        return out.tobytes() if n > 0 and filled >= 0.5 * n else None

    def request(self, event_stamp, callback, with_audio=False):
        """Cut a clip around event_stamp. callback(mp4 bytes or None) is called when it is ready; with
        with_audio=True it is callback(mp4 or None, wav or None): the wav is the microphone's own sound for
        the same seconds, as a separate file."""
        if not self.ready and not (with_audio and self.audio_on):
            callback(None, None) if with_audio else callback(None)
            return
        start, end = event_stamp - self.before_s, event_stamp + self.after_s
        with self._lock:
            frames = [f for f in self._frames if start <= f[0] <= end]
            self._jobs.append({"start": start, "end": end, "frames": frames, "callback": callback,
                               "with_audio": with_audio})
        if self._frames:
            self._check_jobs(self._frames[-1][0])

    def _check_jobs(self, now):
        done = []
        with self._lock:
            for job in list(self._jobs):
                if now >= job["end"]:
                    self._jobs.remove(job)
                    done.append(job)
        for job in done:
            self._pool.submit(self._finish, job)

    def flush(self):
        """Finish every waiting clip with the frames it has (used when the program stops)."""
        self.wait()                           # (the frames still being stored first)
        with self._lock:
            jobs, self._jobs = self._jobs, []
        for job in jobs:
            self._pool.submit(self._finish, job)

    def close(self):
        self.flush()
        self._pool.shutdown(wait=True)

    def _wav(self, start, end):
        """The microphone's sound for [start, end] as a WAV file, or None when it was not recorded."""
        sound = self._audio_for(start, end)
        if not sound:
            return None
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(self.audio_rate)
            w.writeframes(sound)
        return buf.getvalue()

    def _finish(self, job):
        video = audio = None
        if self.ready:
            try:
                video = self._encode(job["frames"], job["start"], job["end"])
            except Exception as exc:  # noqa: BLE001 - the violation must still be sent without a clip
                log.warning("Could not make the video clip (%s). Sending the violation with the photo only.", exc)
        if job.get("with_audio"):
            try:
                audio = self._wav(job["start"], job["end"])
            except Exception as exc:  # noqa: BLE001
                log.warning("Could not make the sound clip (%s).", exc)
        try:
            job["callback"](video, audio) if job.get("with_audio") else job["callback"](video)
        except Exception:  # noqa: BLE001
            log.exception("Delivering a violation with its clip failed")

    def _encode(self, frames, start, end):
        if len(frames) < 2:
            return None
        first = cv2.imdecode(np.frombuffer(frames[0][1], np.uint8), cv2.IMREAD_COLOR)
        h, w = first.shape[:2]
        stop = min(end, frames[-1][0])
        start = max(start, frames[0][0])
        count = int((stop - start) * self.fps) + 1
        fd, path = tempfile.mkstemp(suffix=".mp4")
        os.close(fd)
        apath = None
        try:
            seconds = count / self.fps
            sound = self._audio_for(start, start + seconds)
            cmd = [self.exe, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
                   "-s", f"{w}x{h}", "-r", f"{self.fps:g}", "-i", "-"]
            if sound:
                afd, apath = tempfile.mkstemp(suffix=".raw")
                with os.fdopen(afd, "wb") as fh:
                    fh.write(sound)
                cmd += ["-f", "s16le", "-ar", str(self.audio_rate), "-ac", "1", "-i", apath,
                        "-c:a", "aac", "-b:a", "64k", "-shortest"]
            else:
                cmd += ["-an"]
            cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(self.crf), "-pix_fmt", "yuv420p",
                    "-movflags", "+faststart", path]
            flags = 0x08000000 if os.name == "nt" else 0     # no console window on Windows
            # ffmpeg's messages go to a file: a pipe nobody reads while frames are written can fill up and stall
            # ffmpeg and this thread with it
            errlog = tempfile.TemporaryFile()
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=errlog, creationflags=flags)
            try:
                j, current = 0, None
                for k in range(count):
                    tk = start + k / self.fps
                    while j < len(frames) and frames[j][0] <= tk:
                        j += 1
                        current = None
                    if current is None:
                        jpeg = frames[max(0, j - 1)][1]
                        current = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
                        if current is None:
                            current = np.zeros((h, w, 3), np.uint8)
                        elif current.shape[:2] != (h, w):
                            # the camera's resolution was changed in the middle of the clip (Tapo app settings)
                            current = cv2.resize(current, (w, h), interpolation=cv2.INTER_AREA)
                    proc.stdin.write(current.tobytes())
                proc.stdin.close()
                code = proc.wait(timeout=120)
            except BaseException:
                proc.kill()                    # never leave an ffmpeg running in the background
                proc.wait()
                raise
            finally:
                errlog.seek(0)
                err = errlog.read().decode(errors="replace")
                errlog.close()
            if code != 0:
                raise RuntimeError(err.strip()[-200:] or "ffmpeg failed")
            with open(path, "rb") as fh:
                data = fh.read()
            return data if 0 < len(data) <= MAX_CLIP_BYTES else None
        finally:
            for leftover in (path, apath):
                try:
                    if leftover:
                        os.remove(leftover)
                except OSError:
                    pass

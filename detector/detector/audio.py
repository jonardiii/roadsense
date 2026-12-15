"""Horn detection from a microphone.

A vehicle horn is a loud, steady, tonal sound: a few strong frequencies (usually 300 to 600 Hz plus
harmonics) that hold still for a quarter of a second or more. Speech, engines, wind and tyre noise
are not like that. So a frame of sound counts as "horn-like" only if all of these hold:

  1. It is clearly louder than the recent background (a rolling baseline, so it adapts to a quiet
     morning or a noisy afternoon).
  2. Most of its energy sits in a few narrow spectral peaks (tonal), not spread out like noise.
  3. Its spectrum looks like the previous horn-like frame (steady). Speech and music keep changing.

A burst of such frames lasting `min_duration_s` starts a horn event. Beeps within `cooldown_s` of each
other are the same event, so a driver tapping the horn three times ("peep peep peep") is reported once. The event
is reported when the honking has stopped (`cooldown_s` of quiet), with how long it lasted from the first beep to
the last and how many beeps it had: the shortest honk that counts (website settings) is judged on that.

The thresholds are starting values. Tune them with your own microphone using horn_tool.py.
"""
import collections
import dataclasses
import logging
import os
import queue
import threading
import time
import wave
from dataclasses import dataclass

import numpy as np

log = logging.getLogger("roadsense.audio")

EPS = 1e-12


@dataclass
class HornEvent:
    start: float          # wall-clock time (seconds since 1970) of the first horn-like frame
    end: float            # wall-clock time when the honking ended (its last beep)
    duration_s: float     # how long the honking lasted, from the start of the first beep to the end of the last
    peak_hz: float        # strongest frequency
    level_db: float       # loudest frame, dB relative to full scale (negative numbers)
    excess_db: float      # how far above the background that was
    tonal: float          # 0 to 1, how concentrated in narrow peaks (1 = a pure tone)
    classifier_score: float = None   # YAMNet's horn score, when the horn model is used
    sound_note: str = None           # what the sound model heard, for the administrator, e.g. 'Vehicle horn 0.82; Engine 0.30'
    beeps: int = 1                   # separate beeps in it ("peep peep peep" is 3)
    sound_s: float = None            # how long the horn actually sounded, the gaps between beeps left out
    heard_by: str = "frequency"      # "frequency": the frequency check fired first; "model": the sound model, which
                                     # keeps listening, heard it clearly by itself


@dataclass
class FrameInfo:
    """What the detector saw in the latest frame. Used by the live meter."""
    t: float
    level_db: float
    baseline_db: float
    excess_db: float
    tonal: float
    peak_hz: float
    similarity: float
    hot: bool


class HornDetector:
    def __init__(self, sample_rate=16000, frame_s=0.064, hop_s=0.032, band=(250.0, 3500.0),
                 min_excess_db=10.0, min_tonal=0.6, min_similarity=0.85,
                 min_duration_s=0.2, max_gap_s=0.10, cooldown_s=2.0, baseline_s=20.0,
                 peak_range=(200.0, 2500.0), max_run_s=6.0, warmup_s=1.0, max_honking_s=30.0):
        self.sr = int(sample_rate)
        self.n = int(round(frame_s * self.sr))
        self.hop = int(round(hop_s * self.sr))
        self.window = np.hanning(self.n).astype(np.float32)
        freqs = np.fft.rfftfreq(self.n, 1.0 / self.sr)
        self.band_idx = np.where((freqs >= band[0]) & (freqs <= band[1]))[0]
        self.band_freqs = freqs[self.band_idx]
        self.peak_range = peak_range
        self.min_excess_db = min_excess_db
        self.min_tonal = min_tonal
        self.min_similarity = min_similarity
        self.min_duration_s = min_duration_s
        self.max_gap_s = max_gap_s
        self.cooldown_s = cooldown_s
        self.max_run_s = max_run_s
        self.max_honking_s = max_honking_s   # honking that goes on longer is reported in parts, so none waits forever
        self.warmup_frames = int(warmup_s / hop_s)
        self.levels = collections.deque(maxlen=max(10, int(baseline_s / hop_s)))
        self.reset()

    def reset(self):
        self._buf = np.zeros(0, np.float32)
        self._buf_t0 = None
        self._prev_spec = None       # spectrum of the previous frame
        self._run = None             # the horn-like burst being followed
        self._honking = None         # the horn event being followed: its first beep was confirmed, it has not ended
        self.last = None

    # -- input -------------------------------------------------------------------------------

    def feed(self, samples, t_start):
        """Add mono samples in -1..1 whose first sample was recorded at wall time `t_start`.
        Returns the horn events confirmed within them."""
        samples = np.asarray(samples, dtype=np.float32).reshape(-1)
        if self._buf_t0 is None or len(self._buf) == 0:
            self._buf_t0 = t_start
        else:
            expected = self._buf_t0 + len(self._buf) / self.sr
            gap = t_start - expected
            if abs(gap) > 1.0:           # the audio stream was interrupted: start over
                ended = self.flush()     # (a horn heard before the gap is still reported)
                self.reset()
                self._buf_t0 = t_start
                if ended:
                    self._carry = [ended]
            elif abs(gap) > 0.1:         # sound card clock drifting against the wall clock
                self._buf_t0 += gap
        self._buf = np.concatenate([self._buf, samples])
        events = getattr(self, "_carry", None) or []
        self._carry = None
        pos = 0
        while pos + self.n <= len(self._buf):
            frame = self._buf[pos:pos + self.n]
            t = self._buf_t0 + pos / self.sr
            ev = self._process_frame(frame, t)
            if ev:
                events.append(ev)
            pos += self.hop
        self._buf = self._buf[pos:]
        self._buf_t0 += pos / self.sr
        return events

    # -- per frame ---------------------------------------------------------------------------

    def _process_frame(self, frame, t):
        level_db = 10.0 * np.log10(float(np.mean(frame.astype(np.float64) ** 2)) + EPS)
        spec = np.abs(np.fft.rfft(frame * self.window))[self.band_idx].astype(np.float64)
        power = spec ** 2
        total = float(power.sum()) + EPS
        tonal, peak_hz = self._tonality(power, total)

        baseline = float(np.median(self.levels)) if len(self.levels) >= self.warmup_frames else None
        excess = level_db - baseline if baseline is not None else 0.0

        sim = 1.0
        if self._prev_spec is not None:
            sim = self._cosine(spec, self._prev_spec)
        self._prev_spec = spec

        hot = (baseline is not None and excess >= self.min_excess_db and tonal >= self.min_tonal
               and self.peak_range[0] <= peak_hz <= self.peak_range[1])
        self.last = FrameInfo(t, level_db, baseline if baseline is not None else level_db,
                              excess, tonal, peak_hz, sim, hot)

        event = None
        in_run = self._run is not None and t - self._run["last_hot"] <= self.max_gap_s + 1e-9
        frame_end = t + self.n / self.sr
        if hot:
            if not in_run:
                self._run = {"start": t, "last_hot": t, "emitted": False, "specs": [], "peak": [],
                             "level": level_db, "excess": excess, "tonal": [], "hot": 0}
            run = self._run
            run["last_hot"] = t
            run["hot"] += 1
            run["specs"].append(power)
            run["peak"].append(peak_hz)
            run["level"] = max(run["level"], level_db)
            run["excess"] = max(run["excess"], excess)
            run["tonal"].append(tonal)
            length = frame_end - run["start"]
            hon = self._honking
            if not run["emitted"]:
                if hon is None:
                    # the first beep must prove it is a horn: long enough and holding one sound
                    if length >= self.min_duration_s and self._steady(run):
                        run["emitted"] = True
                        self._honking = hon = {"start": run["start"], "end": frame_end, "beeps": 1,
                                               "sound": length, "peak": list(run["peak"]), "tonal": list(run["tonal"]),
                                               "level": run["level"], "excess": run["excess"]}
                elif run["hot"] >= 3:
                    # another beep of the same honking: a tap of a tenth of a second counts, the honking is proven
                    run["emitted"] = True
                    hon["beeps"] += 1
                    hon["sound"] += length
                    hon["peak"].extend(run["peak"]); hon["tonal"].extend(run["tonal"])
            elif hon is not None:
                hon["sound"] += self.hop / self.sr
                hon["peak"].append(peak_hz); hon["tonal"].append(tonal)
            if run["emitted"] and hon is not None:
                hon["end"] = frame_end
                hon["level"] = max(hon["level"], level_db)
                hon["excess"] = max(hon["excess"], excess)
        elif self._run is not None and t - self._run["last_hot"] > self.max_gap_s:
            self._run = None
        # the honking is over after cooldown_s of quiet (more beeps may still come until then)
        hon = self._honking
        if hon is not None and (t - hon["end"] > self.cooldown_s or t - hon["start"] > self.max_honking_s):
            event = self.flush()

        # The background baseline learns from everything that is not a horn-like frame. A tone that
        # lasts longer than max_run_s (a siren, a generator) is treated as background from then on.
        long_run = self._run is not None and t - self._run["start"] > self.max_run_s
        if not hot or long_run:
            self.levels.append(level_db)
        return event

    def describe(self, samples):
        """(level in dB, peak frequency, tonality, background in dB) of the loudest frame of a stretch of sound,
        measured as on every frame here, for a horn the sound model heard by itself (AudioListener._listen)."""
        samples = np.asarray(samples, np.float32)
        best = None
        for i in range(0, max(0, len(samples) - self.n) + 1, self.hop):
            frame = samples[i:i + self.n]
            level = 10.0 * np.log10(float(np.mean(frame.astype(np.float64) ** 2)) + EPS)
            if best is None or level > best[0]:
                best = (level, frame)
        if best is None:
            return -120.0, 0.0, 0.0, -120.0
        level, frame = best
        spec = np.abs(np.fft.rfft(frame * self.window))[self.band_idx].astype(np.float64)
        power = spec ** 2
        tonal, peak_hz = self._tonality(power, float(power.sum()) + EPS)
        background = float(np.median(self.levels)) if self.levels else level
        return float(level), float(peak_hz), float(tonal), background

    def flush(self):
        """The horn event being followed, as finished now (the sound has ended, or the stream was interrupted), or
        None. Afterwards the next beep starts a new event."""
        hon, self._honking = self._honking, None
        if hon is None:
            return None
        return HornEvent(start=hon["start"], end=hon["end"], duration_s=hon["end"] - hon["start"],
                         peak_hz=float(np.median(hon["peak"])), level_db=float(hon["level"]),
                         excess_db=float(hon["excess"]), tonal=float(np.mean(hon["tonal"])),
                         beeps=hon["beeps"], sound_s=round(hon["sound"], 2))

    def _steady(self, run):
        """A horn holds the same sound. Compare each frame of the burst with the burst's typical
        spectrum. The first frame is skipped because it is only partly filled with sound. Speech, a
        rising engine and a siren sweep all drift away from it."""
        specs = np.array(run["specs"][1:][-40:])
        if len(specs) < 3:
            return False
        ref = np.median(specs, axis=0)
        close = [self._cosine(sp, ref) >= self.min_similarity for sp in specs]
        return sum(close) / len(close) >= 0.8

    @staticmethod
    def _cosine(a, b):
        return float(np.dot(a, b) / ((np.linalg.norm(a) + EPS) * (np.linalg.norm(b) + EPS)))

    def _tonality(self, power, total):
        """Share of the band's energy held by its six strongest narrow peaks, and the strongest
        peak's frequency."""
        centre = power[1:-1]
        is_peak = (centre > power[:-2]) & (centre >= power[2:])
        idx = np.where(is_peak)[0] + 1
        if len(idx) == 0:
            return 0.0, 0.0
        top = idx[np.argsort(power[idx])[-6:]]
        held = np.zeros(len(power), bool)
        for i in top:
            held[max(0, i - 2):i + 3] = True
        return float(power[held].sum() / total), float(self.band_freqs[top[-1]])


# -- live microphone -----------------------------------------------------------------------------

class Resampler:
    """Converts a stream of sound from the microphone's own rate (44.1 or 48 kHz on a USB studio microphone)
    to the detector's rate, chunk by chunk, with no clicks at the chunk joins: a low-pass filter that keeps
    its state, then interpolation at the exact output times, also carried from chunk to chunk."""

    def __init__(self, in_rate, out_rate):
        from scipy.signal import butter
        self.in_rate, self.out_rate = float(in_rate), float(out_rate)
        self.step = self.in_rate / self.out_rate                 # input samples per output sample
        self.sos = butter(8, 0.45 * self.out_rate, fs=self.in_rate, output="sos")   # keep below the new Nyquist
        self.zi = None
        self.pos = 0.0           # where the next output sample falls, in input samples from the chunk start
        self.prev = 0.0          # last filtered sample of the previous chunk (for interpolation across the join)

    def __call__(self, x):
        from scipy.signal import sosfilt, sosfilt_zi
        x = np.asarray(x, np.float64)
        if len(x) == 0:
            return np.zeros(0, np.float32)
        if self.zi is None:
            self.zi = sosfilt_zi(self.sos) * x[0]
        y, self.zi = sosfilt(self.sos, x, zi=self.zi)
        ext = np.concatenate([[self.prev], y])                   # index 0 is the previous chunk's last sample
        # Output points that need a sample after this chunk's last one wait for the next chunk; a point that
        # falls between two chunks (position -1..0) is made from the previous chunk's last sample.
        times = np.arange(self.pos, len(y) - 1, self.step)
        out = np.interp(times + 1.0, np.arange(len(ext)), ext)
        self.pos = (times[-1] + self.step - len(y)) if len(times) else self.pos - len(y)
        self.prev = y[-1]
        return out.astype(np.float32)


# RoadSense listens only to the external USB microphone at the gate, never to the laptop's own microphone (it sits
# inside the laptop, picks up its fan and the people around it, and is not where the horns are).
EXTERNAL_MIC = "AT2020"          # part of the AT2020USB-X's name in Windows ("Microphone (AT2020USB-X)")
BUILT_IN_MIC_WORDS = ("microphone array", "realtek", "intel", "smart sound", "internal", "built-in", "integrated",
                      "stereo mix", "webcam", "hd camera", "laptop")


def is_built_in_microphone(name):
    """True for the laptop's own microphones (and webcam ones), by the names Windows gives them."""
    n = str(name).lower()
    return EXTERNAL_MIC.lower() not in n and any(w in n for w in BUILT_IN_MIC_WORDS)


def external_microphone(sd, wanted=None):
    """(device number, name) of the external microphone. `wanted` is empty (the AT2020USB-X), part of a name, or a
    device number. Raises RuntimeError when it is not plugged in, or when `wanted` is the laptop's own microphone:
    the default microphone is never used in its place."""
    inputs = [(i, d) for i, d in enumerate(sd.query_devices())
              if d.get("max_input_channels", 0) > 0 and d.get("name")]
    if isinstance(wanted, int):
        found = [(i, d) for i, d in inputs if i == wanted]
        if not found:
            raise RuntimeError(f"no microphone with number {wanted} (numbers change after a replug: "
                               "leave audio_device empty to use the AT2020USB-X)")
    else:
        hint = str(wanted).strip() if wanted else EXTERNAL_MIC
        found = [(i, d) for i, d in inputs if hint.lower() in d["name"].lower()]
        if not found:
            raise RuntimeError(f"the external microphone ({'AT2020USB-X' if not wanted else hint}) is not plugged "
                               "in; the laptop's own microphone is not used")
    i, d = found[0]            # the same microphone appears once per Windows sound system; the first is fine
    if is_built_in_microphone(d["name"]):
        raise RuntimeError(f"'{d['name']}' is the laptop's own microphone, which RoadSense does not use. Plug in the "
                           "AT2020USB-X and leave audio_device empty")
    return i, d["name"]


class AudioListener:
    """Reads the microphone in the background and collects horn events. Call poll() from the main
    loop to get new ones."""

    RECONNECT_AFTER_S = 4.0    # no sound from the microphone this long: it was unplugged or its driver stopped
    SILENT_AFTER_S = 15.0      # only digital silence this long: muted, or blocked by Windows privacy settings

    def __init__(self, detector, device=None, on_chunk=None):
        self.sd = None
        self.detector = detector
        self.device = device
        self._device_name_wanted = None   # the microphone is found by name again after a replug (numbers change)
        self._in_rate = None              # the rate the microphone runs at when it cannot run at detector.sr
        self._resampler = None
        self._last_sound = 0.0            # monotonic time of the last block that was not pure digital silence
        self._said = {}                   # warning kind -> monotonic time last logged (so the log is not flooded)
        self._clipped = 0
        self._dropped_said = 0
        self._watch = None
        self._lost_since = None           # monotonic time the microphone went missing (None while it works)
        self.on_chunk = on_chunk
        self.classifier = None   # HornClassifier: a second opinion that filters out shouting and other sounds
        self.min_score = 0.3
        self.talk_floor = 0.15   # people talking or music at least this strong (and above the horn sounds) is not a horn
        self.only_honking = True # and nor is anything else heard more clearly than a horn but the road and background
        # The sound model also keeps listening by itself: every listen_every_s it judges the last listen_window_s of
        # sound, and a horn it hears clearly there (Judgement.clear_horn, at listen_min_score or more) on two
        # judgements in a row is a horn even if the frequency check missed it. On the test clips the frequency
        # check missed 140 of 203 horns (a horn far away, in traffic or with an echo is not a clean, steady tone);
        # with the model listening too, 62 of 203 were found instead of 27, with 1 false alarm in 1358 clips.
        self.listen = True
        self.listen_every_s = 0.5
        self.listen_window_s = 2.0
        self.listen_min_score = 0.9
        self._next_listen = None
        self._heard = None                  # the horn the model is hearing now: start, last clear judgement, ...
        self._judged = collections.deque()  # (start, end) of sounds the frequency check sent to the model: the same
                                            # horn is never reported twice
        self._ring = collections.deque()    # (wall time of first sample, samples) of the last seconds
        self._pending = []                  # events waiting for the sound that follows them
        self.tap = None          # optional function(samples, wall time of first sample), e.g. the clip recorder
        self.events = queue.Queue()
        self._chunks = queue.Queue(maxsize=400)
        self._stop = threading.Event()
        self._stream = None
        self._thread = None
        self.dropped = 0
        self._last_audio = 0.0   # monotonic time of the last block of sound from the microphone

    @property
    def active(self):
        """True while the microphone is open and real sound keeps arriving from it (the dashboard shows this).
        A muted microphone (the AT2020USB-X has a touch mute on top) or one blocked by Windows privacy settings
        still delivers blocks, but of pure digital silence: that counts as off too."""
        now = time.monotonic()
        return (self._stream is not None and now - self._last_audio < 3.0
                and now - self._last_sound < self.SILENT_AFTER_S)

    def _say(self, kind, every_s, level, msg, *args):
        """Log a warning at most once every `every_s` seconds."""
        now = time.monotonic()
        if now - self._said.get(kind, -1e18) >= every_s:
            self._said[kind] = now
            log.log(level, msg, *args)

    def _callback(self, indata, frames, time_info, status):
        self._last_audio = time.monotonic()
        if status:
            log.debug("Audio status: %s", status)
        rate = self._in_rate or self.detector.sr
        latency = time_info.currentTime - time_info.inputBufferAdcTime
        if not 0.0 <= latency < 1.0:           # some Windows drivers report nonsense
            latency = frames / rate
        try:
            self._chunks.put_nowait((indata[:, 0].copy(), time.time() - latency))
        except queue.Full:
            self.dropped += 1

    def _worker(self):
        while not self._stop.is_set():
            try:
                samples, t0 = self._chunks.get(timeout=0.2)
            except queue.Empty:
                continue
            self._handle(samples, t0)

    def _handle(self, samples, t0):
        samples = self._check_level(samples)
        if self._resampler is not None:
            samples = self._resampler(samples)
            if len(samples) == 0:
                return
        if self.tap:
            try:
                self.tap(samples, t0)
            except Exception:  # noqa: BLE001 - recording sound must never stop horn detection
                log.debug("Audio tap failed", exc_info=True)
        if self.classifier:
            self._ring.append((t0, samples))
            while self._ring and t0 - self._ring[0][0] > 12.0:
                self._ring.popleft()
        for ev in self.detector.feed(samples, t0):
            if self.classifier:
                self._pending.append(ev)       # judged a moment later, when its sound has been recorded
            else:
                self.events.put(ev)
        now = t0 + len(samples) / self.detector.sr
        if self._pending:
            self._judge_pending(now)
        if self.classifier and self.listen:
            self._listen(now)
        if self.on_chunk:
            self.on_chunk(self.detector.last)

    def _check_level(self, samples):
        """Notice a muted or blocked microphone (pure digital silence) and a gain set too high (clipping)."""
        samples = np.asarray(samples, np.float32)
        if len(samples) == 0:
            return samples
        peak = float(np.max(np.abs(samples)))
        if peak > 1e-6:
            if self._last_sound and time.monotonic() - self._last_sound > self.SILENT_AFTER_S:
                log.info("The microphone is sending sound again.")
            self._last_sound = time.monotonic()
        elif self._last_sound and time.monotonic() - self._last_sound > self.SILENT_AFTER_S:
            self._say("silent", 300, logging.WARNING,
                      "The microphone sends only silence: it is muted (the AT2020USB-X mutes when its top is "
                      "touched; the light turns red), its gain is at zero, or Windows blocks it (Settings > Privacy "
                      "> Microphone > let desktop apps use the microphone). Horns cannot be heard until this is fixed.")
        if float(np.mean(np.abs(samples) >= 0.995)) > 0.005:
            self._clipped += 1
            self._say("clip", 120, logging.WARNING,
                      "The microphone is clipping (sound too loud for its gain setting). Turn its gain knob down a "
                      "little, or move it away from the road: a clipped horn sounds distorted and can be missed.")
        if self.dropped > self._dropped_said:
            self._say("dropped", 60, logging.WARNING,
                      "%d blocks of sound were dropped because the computer was too busy. Horns in those moments "
                      "can be missed. Close other programs, or lower imgsz in the config.", self.dropped)
            self._dropped_said = self.dropped
        return samples

    def _sound(self, start, end):
        """Recorded samples between two wall times."""
        sr = self.detector.sr
        parts = []
        for t0, s in self._ring:
            if t0 + len(s) / sr < start or t0 > end:
                continue
            a, b = max(0, int((start - t0) * sr)), min(len(s), int((end - t0) * sr))
            if b > a:
                parts.append(s[a:b])
        return np.concatenate(parts) if parts else np.zeros(0, np.float32)

    def _listen(self, now):
        """The sound model's own listening (see __init__): judge the last few seconds every half second."""
        if self._next_listen is None or now < self._next_listen - 5.0:     # (first time, or the clock went back)
            self._next_listen = now
        h = self._heard
        if now < self._next_listen:
            return
        self._next_listen = now + self.listen_every_s
        sr = self.detector.sr
        sound = self._sound(now - self.listen_window_s, now)
        clear = False
        if len(sound) >= 0.9 * self.listen_window_s * sr:
            try:
                verdict = self.classifier.judge(sound, sr)
                clear = verdict.clear_horn(max(self.min_score, self.listen_min_score), self.talk_floor,
                                           self.only_honking)
            except Exception:  # noqa: BLE001 - the frequency check still works without it
                self._say("listen", 300, logging.WARNING, "The sound model could not listen: %s", "see the log")
                log.debug("Listening failed", exc_info=True)
        if clear:
            if h is None:
                # the horn started in the newest part of the window
                self._heard = {"start": now - 0.75, "last": now, "hits": 1, "best": verdict}
            else:
                h["last"], h["hits"] = now, h["hits"] + 1
                if verdict.horn > h["best"].horn:
                    h["best"] = verdict
        elif h is not None and now - h["last"] >= 2 * self.listen_every_s - 1e-6:
            self._heard = None
            self._report_heard(h)

    def _report_heard(self, h):
        """A horn the model heard by itself: reported unless one judgement only, or the frequency check already
        sent the same sound to the model (then that verdict stands, with its exact times)."""
        # the last clear window ended at h["last"] and the next was not clear: the horn ended about a second before
        start = h["start"]
        end = max(start + 0.3, h["last"] - 1.25)
        while self._judged and self._judged[0][1] < end - 60.0:
            self._judged.popleft()
        if h["hits"] < 2:
            return
        if any(a <= end + 1.0 and start <= b + 1.0 for a, b in self._judged):
            return
        level, peak, tonal, background = self.detector.describe(self._sound(start, end))
        v = h["best"]
        log.info("Horn heard by the sound model itself (the frequency check did not fire): %s", v.note())
        self.events.put(HornEvent(start=start, end=end, duration_s=end - start, peak_hz=peak, level_db=level,
                                  excess_db=level - background, tonal=tonal, classifier_score=v.horn,
                                  sound_note=v.note(), heard_by="model"))

    def _judge_pending(self, now):
        keep = []
        for ev in self._pending:
            if now < ev.end + 0.8:
                keep.append(ev)
                continue
            self._judged.append((ev.start, ev.end))
            sound = self._sound(ev.start - 0.3, min(ev.end, ev.start + 8.0) + 0.8)   # a long honking: its start
            try:
                verdict = self.classifier.judge(sound, self.detector.sr)
            except Exception:  # noqa: BLE001 - if the model fails, keep the event: the frequency check passed
                log.warning("Horn classifier failed; keeping the event.", exc_info=True)
                self.events.put(ev)
                continue
            if verdict.accepted(self.min_score, self.talk_floor, self.only_honking):
                log.info("Horn confirmed by the sound model: %s", verdict.note())
                self.events.put(dataclasses.replace(ev, classifier_score=verdict.horn, sound_note=verdict.note()))
            else:
                log.info("Not a horn: %s. The sound model heard: %s. Ignored.",
                         verdict.why_not(self.min_score, self.talk_floor, self.only_honking), verdict.note())
        self._pending = keep

    def start(self):
        try:
            import sounddevice as sd
        except ImportError as exc:
            raise RuntimeError("Horn detection needs the sounddevice package: pip install sounddevice") from exc
        self.sd = sd
        try:
            self._open()
        except Exception as exc:  # noqa: BLE001 - not plugged in yet: keep trying, horn detection starts when it is
            self._lost_since = time.monotonic()
            log.warning("Microphone not available (%s). Horn detection starts as soon as it is plugged in.", exc)
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()
        self._watch = threading.Thread(target=self._watchdog, daemon=True)
        self._watch.start()

    def _find_device(self):
        """The device to open: the external microphone (see external_microphone), never the laptop's own one. Its
        name is remembered, so after a replug it is found again wherever Windows has renumbered it."""
        if self._device_name_wanted is None:
            _, self._device_name_wanted = external_microphone(self.sd, self.device)
        for i, d in enumerate(self.sd.query_devices()):
            if d.get("max_input_channels", 0) > 0 and d.get("name") == self._device_name_wanted:
                return i
        raise RuntimeError(f"microphone '{self._device_name_wanted}' not found")

    def _open(self):
        """Open the microphone at the detector's rate; if its driver refuses (the AT2020USB-X runs at 44.1 or
        48 kHz, and some Windows drivers do not convert), open it at its own rate and convert here."""
        device = self._find_device()
        sr = self.detector.sr
        try:
            stream = self.sd.InputStream(samplerate=sr, channels=1, dtype="float32", blocksize=int(sr * 0.032),
                                         device=device, callback=self._callback)
            self._in_rate, self._resampler = None, None
        except Exception as first:  # noqa: BLE001 - PortAudioError: invalid sample rate
            native = int(self.sd.query_devices(device, "input")["default_samplerate"])
            if native == sr:
                raise
            self._in_rate, self._resampler = native, Resampler(native, sr)
            try:
                stream = self.sd.InputStream(samplerate=native, channels=1, dtype="float32",
                                             blocksize=int(native * 0.032), device=device, callback=self._callback)
            except Exception:  # noqa: BLE001
                raise first from None
            log.info("The microphone runs at %d Hz; its sound is converted to %d Hz for the horn detector.", native, sr)
        stream.start()
        self._stream = stream
        now = time.monotonic()
        self._last_audio = self._last_sound = now     # give it a moment before calling it silent
        log.info("Listening for horns on '%s' at %d Hz.", self._device_name(device), sr)

    def _close(self):
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:  # noqa: BLE001 - a microphone that was pulled out cannot be closed cleanly
                pass

    def _watchdog(self):
        """Reconnect the microphone when it stops sending sound (unplugged, USB power saving, a driver reset),
        so horn detection comes back without restarting the program."""
        while not self._stop.wait(1.0):
            if self._stream is not None and time.monotonic() - self._last_audio < self.RECONNECT_AFTER_S:
                continue
            if self._lost_since is None:
                self._lost_since = time.monotonic()
                log.warning("The microphone stopped sending sound (unplugged, or Windows put the USB port to "
                            "sleep). Trying to reconnect it...")
                self._close()           # (the horn detector starts over by itself after a gap in the sound)
            try:
                self.sd._terminate()              # PortAudio only sees a replugged device after a re-scan
                self.sd._initialize()
            except Exception:  # noqa: BLE001
                pass
            try:
                self._open()
            except Exception as exc:  # noqa: BLE001
                self._say("reconnect", 60, logging.WARNING, "Microphone still not available (%s). Retrying.", exc)
                self._stop.wait(2.0)
                continue
            log.warning("Microphone reconnected after %.0f s.", time.monotonic() - self._lost_since)
            self._lost_since = None

    def _device_name(self, device=None):
        try:
            return self.sd.query_devices(self.device if device is None else device, "input")["name"]
        except Exception:  # noqa: BLE001
            return str(self.device if device is None else device)

    def poll(self):
        out = []
        while True:
            try:
                out.append(self.events.get_nowait())
            except queue.Empty:
                return out

    def stop(self):
        self._stop.set()
        self._close()
        if self._thread:
            self._thread.join(timeout=1)


class FileAudioListener(AudioListener):
    """The sound of a video file, fed to the horn detector in step with the picture.

    For testing with a recorded or downloaded video (the microphone cannot hear a recording). Call
    advance(frame) for every frame: the sound up to that frame's time is processed, so a horn is judged
    together with the vehicles in the very picture where it happened. The camera of a live system never
    uses this: its sound always comes from the external microphone.
    """

    def __init__(self, detector, samples):
        super().__init__(detector)
        self.samples = samples
        self._base = None        # wall time of the first sample = wall time of the video's time 0
        self._pos = 0

    @property
    def active(self):
        return True

    def start(self):
        log.info("Horn detection uses the sound of the video file (%.0f s).", len(self.samples) / self.detector.sr)

    def advance(self, frame):
        if self._base is None:
            self._base = frame.wall.timestamp() - frame.t
        self._feed_until(frame.wall.timestamp() - self._base)

    def _feed_until(self, seconds):
        sr = self.detector.sr
        step = int(sr * 0.032)
        end = min(len(self.samples), int(seconds * sr))
        while self._pos + step <= end:
            self._handle(self.samples[self._pos:self._pos + step], self._base + self._pos / sr)
            self._pos += step

    def stop(self):
        """The video ended: process the rest of the sound, then a second of quiet so the last event is judged."""
        if self._base is None:
            return
        sr = self.detector.sr
        self._feed_until(len(self.samples) / sr)
        last = self.detector.flush()                 # honking still going at the very end of the video
        if last is not None:
            if self.classifier:
                self._pending.append(last)
            else:
                self.events.put(last)
        if self._heard is not None:                  # a horn the sound model was still hearing at the very end
            h, self._heard = self._heard, None
            self._judge_pending(1e18)                # (the frequency check's verdicts first: no horn twice)
            self._report_heard(h)
        quiet = np.zeros(int(sr * 0.032), np.float32)
        for i in range(int(1.2 / 0.032)):
            self._handle(quiet, self._base + (len(self.samples) + i * len(quiet)) / sr)


def decode_file_audio(path, sample_rate=16000, exe=None):
    """The sound track of a video file as mono float samples, or None when it has none (or no ffmpeg)."""
    import subprocess

    from .clips import ffmpeg_path
    exe = exe or ffmpeg_path()
    if not exe:
        return None
    cmd = [exe, "-loglevel", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(sample_rate), "-f", "s16le", "-"]
    flags = 0x08000000 if os.name == "nt" else 0
    try:
        out = subprocess.run(cmd, capture_output=True, creationflags=flags, timeout=600).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    if len(out) < sample_rate * 2:      # under a second: no sound track
        return None
    return np.frombuffer(out[:len(out) // 2 * 2], "<i2").astype(np.float32) / 32768.0


# -- files -----------------------------------------------------------------------------------------

def load_wav(path):
    """Read a WAV file as mono float samples in -1..1. Returns (samples, sample_rate)."""
    try:
        with wave.open(path, "rb") as w:
            sr, ch, width, n = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
            raw = w.readframes(n)
        if width == 2:
            data = np.frombuffer(raw, "<i2").astype(np.float32) / 32768.0
        elif width == 1:
            data = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128.0) / 128.0
        elif width == 4:
            data = np.frombuffer(raw, "<i4").astype(np.float32) / 2147483648.0
        elif width == 3:
            b = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(np.int32)
            v = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
            v = np.where(v >= 1 << 23, v - (1 << 24), v)
            data = v.astype(np.float32) / (1 << 23)
        else:
            raise ValueError(f"Unsupported WAV sample width: {width} bytes")
    except wave.Error:
        from scipy.io import wavfile      # float WAV files
        sr, data = wavfile.read(path)
        ch = data.shape[1] if data.ndim > 1 else 1
        data = data.astype(np.float32).reshape(-1)
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1)
    return data.astype(np.float32), sr


def save_wav(path, samples, sample_rate):
    pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm.tobytes())


def detect_in_samples(samples, sample_rate, chunk_s=0.1, **kw):
    """Run the detector over recorded sound. Returns its horn events (times start at 0)."""
    det = HornDetector(sample_rate, **kw)
    step = int(chunk_s * sample_rate)
    events = []
    for i in range(0, len(samples), step):
        events.extend(det.feed(samples[i:i + step], i / sample_rate))
    last = det.flush()                               # honking still going when the recording ends
    return events + ([last] if last else [])

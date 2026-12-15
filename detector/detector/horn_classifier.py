"""Second opinion on a horn: a pre-trained sound classifier (YAMNet, trained on AudioSet).

The frequency check finds sounds that look like a horn. YAMNet knows what 521 kinds of sound *are*, among them
"Vehicle horn, car horn, honking", "Shout", "Yell" and "Speech", so it can tell a horn from a person shouting.
It is used as a filter: a horn event is kept only if YAMNet gives the horn classes at least `min_score`.

It needs the model file as ONNX (see README, "Horn classifier") and onnxruntime, which the plate reader already installs.
"""
import csv
import logging
import math
import os
from dataclasses import dataclass, field

import numpy as np

log = logging.getLogger("roadsense.horn_classifier")

SAMPLE_RATE = 16000
HORN_CLASSES = (302, 303, 312)         # Vehicle horn / car horn / honking, Toot, Air horn / truck horn
# People: Speech, Shout, Bellow, Yell, Children shouting, Screaming, Hubbub
# plus conversation, narration, babbling, whispering, laughter, singing, humming
VOICE_CLASSES = (0, 1, 2, 3, 4, 6, 7, 9, 10, 11, 12, 13, 24, 25, 32, 65)
# Music of any kind: Music, Musical instrument, and the genres and moods (pop ... scary music), Song, Background music
MUSIC_CLASSES = (132, 133) + tuple(range(211, 277))
# Sounds that are tonal or alarm-like and are easy to confuse with a horn but are not a driver honking:
# car alarm, alarm, sirens, reversing beeps, beep, buzzer, whistles
ALARM_CLASSES = (304, 313, 317, 318, 319, 382, 390, 391, 392, 396, 397, 475)
# Animals: Animal (67) to Whale vocalization (131), among them dogs, cats, livestock, "Chicken, rooster" (94),
# "Crowing, cock-a-doodle-doo" (96), a goose's "Honk" (102) and birds. A rooster crowing at dawn is loud, tonal and
# long, as a horn is, and the layer trained on horns took one for a horn; the sound model itself knew it was a chicken.
ANIMAL_CLASSES = tuple(range(67, 132))
# Only honking: what the sound model hears besides the horn may be the road itself, which always comes with a horn
# (the vehicle, its engine, traffic, a car passing, tyres, brakes) or the background (silence, a room or the outdoors,
# noise, hum, distortion of a loud horn). Anything else it hears more clearly than a horn (a rooster, a dog, a shout,
# a door slamming, a whistle, a radio...) means the sound was that, not a driver honking.
ROAD_CLASSES = (294, 300, 301, 305, 306, 307, 308, 310, 311, 315, 320, 321, 335,
                337, 338, 342, 343, 344, 345, 346, 347)
BACKGROUND_CLASSES = (494, 495, 496, 498, 500, 501, 502, 503, 504, 505, 506, 507, 508, 509, 510, 511,
                      513, 514, 515, 516, 517, 520)
# Sounds the sound model often calls a car horn: on HornBase's horns it heard Harmonica, Accordion, a wind or brass
# instrument, a train horn or a foghorn (a horn is a reed or a tone, as they are). Heard with a horn, they are the horn.
HORN_LIKE_CLASSES = (180, 182, 190, 203, 204, 325, 395)   # Brass instrument, Trumpet, Wind instrument, Harmonica,
                                                          # Accordion, Train horn, Foghorn
ALLOWED_WITH_HORN = frozenset(HORN_CLASSES + HORN_LIKE_CLASSES + ROAD_CLASSES + BACKGROUND_CLASSES)
# A horn the sound model itself clearly hears (its own horn sounds at least this strong) is a horn even with voices or
# music around it: a car honking beside students talking at the gate, or with its radio on. Below this, voices or music
# heard more clearly than the horn mean it was them (on HornBase the trained layer took music and talking for a horn on
# 12 of 162 other clips, all with horn sounds of 0.01 or less). Only the horn sounds count here, not what the model
# often calls a horn: street music with an accordion was let through that way (UrbanSound8K), and a band practising
# at a school must never be a violation. 0.3 and not lower: a violin piece gave horn sounds of 0.24.
CLEAR_HORN = 0.3
# The trained layer can say "horn" about a quiet stretch of talking or a radio (at the gate it did, twice in a
# minute: the sound model heard "Someone talking 0.14", "Music 0.14", and no horn at all). So the sound model itself
# must hear a horn: its horn (or horn-like) sounds at least MIN_HEARD; and a FAINT horn (below FAINT_HORN) counts only
# when nothing else it hears (talking, music, anything that is not the road) is louder than it, however quiet that
# is. On the 1,561 test clips this costs 2 of 29 horns and keeps the false alarms at 0.
MIN_HEARD = 0.05
FAINT_HORN = 0.1
N_CLASSES = 521
MIN_SAMPLES = 15600                    # YAMNet looks at 0.975 s at a time


def _load_names():
    path = os.path.join(os.path.dirname(__file__), "yamnet_class_map.csv")
    try:
        with open(path, encoding="utf-8") as fh:
            return {int(r[0]): r[2] for r in list(csv.reader(fh))[1:] if len(r) >= 3}
    except (OSError, ValueError):
        return {}


@dataclass
class Judgement:
    horn: float                  # best score of the horn classes
    voice: float                 # best score of people sounds (speech, shouting, screaming)
    alarm: float                 # best score of sirens, alarms, beeps and whistles
    top: list = field(default_factory=list)    # the three strongest sounds heard: [(name, score), ...]
    music: float = 0.0           # best score of music of any kind
    horn_raw: float = None       # best score of the horn classes of the sound model itself (None: same as horn)
    animal: float = 0.0          # best score of animal sounds (a rooster, a dog, a goose's honk, birds)
    other: float = 0.0           # the strongest sound that is neither a horn nor the road nor the background
    other_name: str = ""         # ... and what it is, for the log ("Chicken, rooster")
    horn_like: float = 0.0       # best score of the sounds the model often calls a horn (accordion, train horn...)

    def heard_horn(self):
        """How clearly the sound model itself hears a horn: its horn sounds, or what it often calls a horn."""
        raw = self.horn if self.horn_raw is None else self.horn_raw
        return max(raw, self.horn_like)

    def _own(self):
        return self.horn if self.horn_raw is None else self.horn_raw

    def _loudest_else(self, only_honking):
        """The strongest sound heard besides the horn and the road: (score, what it is)."""
        options = [(self.voice, "talking"), (self.music, "music"), (self.animal, "an animal")]
        if only_honking:
            options.append((self.other, self.other_name or "something else"))
        return max(options)

    def _faint_and_beaten(self, only_honking):
        own = self._own()
        return own < FAINT_HORN and self.heard_horn() < FAINT_HORN and self._loudest_else(only_honking)[0] > own

    def _drowned(self, talk_floor):
        """Voices or music heard more clearly than a horn that the sound model hears only faintly."""
        heard = self.horn if self.horn_raw is None else self.horn_raw
        return self.talking() >= talk_floor and self.talking() > heard and heard < CLEAR_HORN

    def talking(self):
        """How strongly people or music are heard in the sound."""
        return max(self.voice, self.music)

    def accepted(self, min_score, talk_floor=0.15, only_honking=True):
        """A horn only if the model is sure enough, no voice or alarm is stronger than the horn, and the
        sound is not mostly people talking or music (a floor of `talk_floor`: weaker than that is just background).
        only_honking: and nothing but the road and the background is heard more clearly than the horn (a rooster,
        a dog, a door, a whistle...), at least `talk_floor` strong."""
        if self.horn < min_score or self.horn < max(self.voice, self.alarm):
            return False
        raw = self.heard_horn()
        if raw < MIN_HEARD or self._faint_and_beaten(only_honking):
            return False
        if self._drowned(talk_floor):
            return False
        # an animal the sound model hears more clearly than a horn (a rooster crowing): not a driver honking.
        # A horn heard over a barking dog is still a horn: the horn sounds are then the stronger.
        if self.animal >= talk_floor and self.animal > raw:
            return False
        return not (only_honking and self.other >= talk_floor and self.other > raw)

    def clear_horn(self, min_score, talk_floor=0.15, only_honking=True):
        """A horn the sound model hears on its own, without the frequency check having fired first (the model keeps
        listening, AudioListener): accepted as above, and the horn is the strongest thing it hears, louder than any
        voice, music, animal, alarm or other sound. On the held-out test clips (HornBase, UrbanSound8K, ESC-50)
        this, beside the frequency check, found 62 of 203 horns instead of 27, with 1 false alarm in 1358 clips."""
        if not self.accepted(min_score, talk_floor, only_honking):
            return False
        return self.heard_horn() > max(self.voice, self.music, self.animal, self.other, self.alarm)

    def why_not(self, min_score, talk_floor=0.15, only_honking=True):
        """Short reason for a rejection, for the log."""
        if self.horn < min_score:
            return f"the horn score {self.horn:.2f} is below the {min_score:.2f} needed"
        if self.horn < max(self.voice, self.alarm):
            return "a voice or alarm sound is louder than the horn"
        raw = self.heard_horn()
        # (the plainest reason first: "it is mostly music" says more than "the horn is faint")
        if self._drowned(talk_floor):
            kind = "music" if self.music > self.voice else "talking"
            own = self.horn if self.horn_raw is None else self.horn_raw
            return f"it is mostly {kind} ({self.talking():.2f}), and the horn sounds are only {own:.2f}"
        if self.animal >= talk_floor and self.animal > raw:
            return f"it is an animal ({self.animal:.2f}), and the horn sounds are only {raw:.2f}"
        if raw < MIN_HEARD:
            return f"the sound model hardly hears a horn ({raw:.2f}), whatever the trained layer says"
        if self._faint_and_beaten(only_honking):
            louder, what = self._loudest_else(only_honking)
            return f"the horn is faint ({self._own():.2f}) and {what} ({louder:.2f}) is louder"
        if only_honking and self.other >= talk_floor and self.other > raw:
            return f"it sounds more like {self.other_name or 'something else'} ({self.other:.2f}) than a horn ({raw:.2f})"
        return "accepted"

    def note(self):
        return "; ".join(f"{n} {s:.2f}" for n, s in self.top)[:200]


_PEOPLE_AND_MUSIC = frozenset(VOICE_CLASSES + MUSIC_CLASSES)


def _sigmoid(x):
    return 1.0 / (1.0 + np.exp(-x))


def logit_features(scores):
    p = np.clip(np.asarray(scores, dtype=np.float64), 1e-4, 1 - 1e-4)
    return np.log(p / (1 - p))


def light_session_options(threads=2):
    """ONNX Runtime settings for a small model run now and then (the horn model twice a second, the plate reader
    per plate): two threads, and none of them left spinning between runs. By default every core gets a thread
    (20 on the gate laptop) and they stay busy-waiting for a while after each run: processor time spent on
    nothing, for a model that takes milliseconds."""
    import onnxruntime as ort
    so = ort.SessionOptions()
    so.intra_op_num_threads = max(1, int(threads))
    so.inter_op_num_threads = 1
    for key in ("session.intra_op.allow_spinning", "session.inter_op.allow_spinning"):
        try:
            so.add_session_config_entry(key, "0")
        except Exception:  # noqa: BLE001 - an older onnxruntime without the setting
            pass
    return so


class HornClassifier:
    def __init__(self, model_path, head_path=None, normalize=False):
        import onnxruntime as ort
        self.normalize = normalize
        self.head = None
        self.default_min_score = None
        if head_path and os.path.exists(head_path):
            h = np.load(head_path)
            self.head = {k: h[k] for k in ("w", "b", "mean", "std")}
            self.default_min_score = float(h["threshold"])
            self.normalize = bool(h["normalize"])
        self.sess = ort.InferenceSession(model_path, sess_options=light_session_options(),
                                         providers=["CPUExecutionProvider"])
        inp = self.sess.get_inputs()[0]
        self.input_name = inp.name
        self.rank = len(inp.shape)
        last = inp.shape[-1]
        self.fixed = last if isinstance(last, int) and last > 0 else None
        self.out_names = [o.name for o in self.sess.get_outputs()]
        self.names = _load_names()

    def _windows(self, wave):
        size = self.fixed or max(MIN_SAMPLES, len(wave))
        if len(wave) < size:                      # short sound: centre it in silence
            pad = size - len(wave)
            wave = np.pad(wave, (pad // 2, pad - pad // 2))
        if self.fixed is None or len(wave) == size:
            return [wave[:size]] if self.fixed else [wave]
        hop = size // 2
        return [wave[i:i + size] for i in range(0, len(wave) - size + 1, hop)] or [wave[-size:]]

    def scores(self, samples, sample_rate):
        """Class scores for every 0.975 s of the sound, shape (frames, 521)."""
        wave = np.asarray(samples, dtype=np.float32).reshape(-1)
        if sample_rate != SAMPLE_RATE:
            from scipy.signal import resample_poly
            g = math.gcd(int(sample_rate), SAMPLE_RATE)
            wave = resample_poly(wave, SAMPLE_RATE // g, int(sample_rate) // g).astype(np.float32)
        rows = []
        for win in self._windows(wave):
            x = win[None, :] if self.rank == 2 else win
            for arr in self.sess.run(self.out_names, {self.input_name: x.astype(np.float32)}):
                arr = np.asarray(arr)
                if arr.ndim >= 1 and arr.shape[-1] == N_CLASSES:
                    arr = arr.reshape(-1, N_CLASSES)
                    if arr.min() < 0.0 or arr.max() > 1.0:   # logits, not scores
                        arr = _sigmoid(arr)
                    rows.append(arr)
                    break
        if not rows:
            raise RuntimeError("The horn model has no 521-class output. Is it the YAMNet model?")
        return np.concatenate(rows, axis=0)

    def features(self, samples, sample_rate):
        """The 521 sound-class scores of a clip (the strongest moment of each), as logits: input of the learned layer."""
        wave = np.asarray(samples, dtype=np.float32).reshape(-1)
        if self.normalize and len(wave) and np.abs(wave).max() > 1e-4:
            wave = wave * (0.9 / np.abs(wave).max())      # quiet recordings are brought to a normal level
        best = self.scores(wave, sample_rate).max(axis=0)
        return best

    def judge(self, samples, sample_rate):
        """What the sound is: a Judgement with the horn, voice and alarm scores and the three strongest sounds."""
        best = self.features(samples, sample_rate)    # strongest moment of each sound class
        top = [(self.names.get(int(i), f"class {int(i)}"), float(best[i])) for i in np.argsort(best)[::-1][:3]]
        # voices and music have a rule of their own (a horn the model hears clearly is a horn even beside them)
        other_i = max((i for i in range(len(best)) if i not in ALLOWED_WITH_HORN and i not in _PEOPLE_AND_MUSIC),
                      key=lambda i: best[i])
        other = dict(other=float(best[other_i]), other_name=self.names.get(int(other_i), f"class {int(other_i)}"),
                     horn_like=float(best[list(HORN_LIKE_CLASSES)].max()))
        if self.head is not None:                      # the layer trained on horn recordings decides
            x = logit_features(best)
            z = float(((x - self.head["mean"]) / self.head["std"]) @ self.head["w"] + self.head["b"])
            # The layer decides how horn-like the sound is; the voice and alarm scores still count, so a
            # shout or speech scoring higher than the horn is never accepted as a horn.
            return Judgement(horn=float(_sigmoid(z)),
                             voice=float(best[list(VOICE_CLASSES)].max()),
                             alarm=float(best[list(ALARM_CLASSES)].max()), top=top,
                             music=float(best[list(MUSIC_CLASSES)].max()),
                             horn_raw=float(best[list(HORN_CLASSES)].max()),
                             animal=float(best[list(ANIMAL_CLASSES)].max()), **other)
        return Judgement(horn=float(best[list(HORN_CLASSES)].max()), voice=float(best[list(VOICE_CLASSES)].max()),
                         alarm=float(best[list(ALARM_CLASSES)].max()), top=top,
                         music=float(best[list(MUSIC_CLASSES)].max()),
                         animal=float(best[list(ANIMAL_CLASSES)].max()), **other)

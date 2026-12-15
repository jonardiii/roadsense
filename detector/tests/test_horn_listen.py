"""The sound model also listens by itself (AudioListener._listen), for horns the frequency check misses."""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from detector.audio import AudioListener, HornDetector  # noqa: E402
from detector.horn_classifier import Judgement  # noqa: E402

SR = 16000
T0 = 1_700_000_000.0


def clear_horn():
    return Judgement(horn=0.97, voice=0.02, alarm=0.01, music=0.03, horn_raw=0.8, animal=0.0, other=0.05,
                     other_name="Engine", horn_like=0.1, top=[("Vehicle horn", 0.8)])


def nothing():
    return Judgement(horn=0.05, voice=0.02, alarm=0.01, music=0.03, horn_raw=0.01, animal=0.0, other=0.3,
                     other_name="Engine", horn_like=0.0, top=[("Engine", 0.3)])


class LoudBurstModel:
    """A stand-in sound model: a horn wherever the sound is loud (the frequency check does not fire on a burst of
    noise: it is not a clean tone)."""

    def __init__(self):
        self.calls = 0

    def judge(self, sound, sr):
        self.calls += 1
        return clear_horn() if np.abs(sound).max() > 0.4 else nothing()


def ambient(sec, rng, level=0.02):
    return (np.convolve(rng.normal(size=int(sec * SR)), np.ones(8) / 8, "same") * level * 3).astype(np.float32)


def feed(listener, sound):
    step = 512
    for i in range(0, len(sound) - step + 1, step):
        listener._handle(sound[i:i + step], T0 + i / SR)
    out = []
    while not listener.events.empty():
        out.append(listener.events.get())
    return out


def listener_with(model):
    lis = AudioListener(HornDetector(SR))
    lis.classifier = model
    lis.min_score = 0.8
    return lis


class ModelListens(unittest.TestCase):
    def test_a_horn_the_frequency_check_misses_is_heard_by_the_model(self):
        rng = np.random.default_rng(1)
        sound = ambient(14, rng)
        sound[int(6 * SR):int(7.5 * SR)] += rng.normal(0, 0.3, int(1.5 * SR)).astype(np.float32)   # loud, not a tone
        events = feed(listener_with(LoudBurstModel()), sound)
        self.assertEqual(len(events), 1)
        ev = events[0]
        self.assertEqual(ev.heard_by, "model")
        self.assertAlmostEqual(ev.start, T0 + 6.0, delta=1.0)
        self.assertAlmostEqual(ev.end, T0 + 7.5, delta=1.0)
        self.assertGreater(ev.level_db, -20.0)                        # measured as the frequency check measures it
        self.assertGreater(ev.excess_db, 10.0)
        self.assertIn("Vehicle horn", ev.sound_note)

    def test_off(self):
        rng = np.random.default_rng(1)
        sound = ambient(14, rng)
        sound[int(6 * SR):int(7.5 * SR)] += rng.normal(0, 0.3, int(1.5 * SR)).astype(np.float32)
        lis = listener_with(LoudBurstModel())
        lis.listen = False
        self.assertEqual(feed(lis, sound), [])

    def test_one_clear_moment_is_not_enough(self):
        class Once:
            calls = 0

            def judge(self, sound, sr):
                self.calls += 1
                return clear_horn() if self.calls == 10 else nothing()
        self.assertEqual(feed(listener_with(Once()), ambient(14, np.random.default_rng(2))), [])

    def test_a_horn_the_frequency_check_caught_is_not_reported_twice(self):
        rng = np.random.default_rng(3)
        t = np.arange(int(1.2 * SR)) / SR
        tone = sum(np.sin(2 * np.pi * f * h * t) / h for f in (420, 525) for h in (1, 2, 3)).astype(np.float32)
        sound = ambient(14, rng)
        sound[int(6 * SR):int(6 * SR) + len(tone)] += tone * 0.5
        events = feed(listener_with(LoudBurstModel()), sound)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].heard_by, "frequency")              # its exact times and beeps are kept

    def test_listening_costs_two_judgements_a_second(self):
        model = LoudBurstModel()
        feed(listener_with(model), ambient(10, np.random.default_rng(4)))
        self.assertLessEqual(model.calls, 21)


class ClearHornRule(unittest.TestCase):
    def test_the_two_test_clips_that_fooled_the_rules_alone(self):
        # street music with a sax, from UrbanSound8K: the music is far louder than its horn-like sound
        street_music = Judgement(horn=0.92, voice=0.0, alarm=0.0, music=0.97, horn_raw=0.307, animal=0.0,
                                 other=0.35, other_name="Saxophone", horn_like=0.386)
        self.assertTrue(street_music.accepted(0.9, 0.15, True))         # (the rules alone let it through)
        self.assertFalse(street_music.clear_horn(0.9, 0.15, True))     # listening alone: no
        self.assertTrue(clear_horn().clear_horn(0.9, 0.15, True))
        talking_over = Judgement(horn=0.95, voice=0.85, alarm=0.0, music=0.0, horn_raw=0.6, animal=0.0, other=0.0)
        self.assertFalse(talking_over.clear_horn(0.9, 0.15, True))


if __name__ == "__main__":
    unittest.main()

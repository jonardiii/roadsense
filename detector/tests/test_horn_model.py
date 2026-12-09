import os
import tempfile
import unittest

import numpy as np

try:
    import onnx
    from onnx import TensorProto, helper
except ImportError:      # the plumbing test needs the onnx package to build a tiny stand-in model
    onnx = None

from detector.audio import AudioListener, HornDetector, HornEvent


def tiny_model(path):
    """A stand-in for YAMNet: input 15600 samples, output 1 x 521 scores. 'Horn' score rises with loudness."""
    w = np.zeros((1, 521), np.float32)
    w[0, 302] = 40.0
    w[0, 6] = -40.0
    b = np.full((1, 521), -10.0, np.float32)
    nodes = [
        helper.make_node("Abs", ["x"], ["a"]),
        helper.make_node("ReduceMean", ["a"], ["m"], keepdims=1),
        helper.make_node("Reshape", ["m", "shape"], ["m2"]),
        helper.make_node("Mul", ["m2", "w"], ["p"]),
        helper.make_node("Add", ["p", "b"], ["z"]),
        helper.make_node("Sigmoid", ["z"], ["y"]),
    ]
    g = helper.make_graph(
        nodes, "tiny",
        [helper.make_tensor_value_info("x", TensorProto.FLOAT, [15600])],
        [helper.make_tensor_value_info("y", TensorProto.FLOAT, [1, 521])],
        [helper.make_tensor("shape", TensorProto.INT64, [2], [1, 1]),
         helper.make_tensor("w", TensorProto.FLOAT, [1, 521], w.flatten().tolist()),
         helper.make_tensor("b", TensorProto.FLOAT, [1, 521], b.flatten().tolist())])
    m = helper.make_model(g, opset_imports=[helper.make_opsetid("", 13)])
    m.ir_version = 8
    onnx.save(m, path)


@unittest.skipIf(onnx is None, "onnx package not installed")
class HornModelTests(unittest.TestCase):
    def test_classifier_and_listener_filter(self):
        from detector.horn_classifier import HornClassifier
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "m.onnx")
            tiny_model(path)
            clf = HornClassifier(path)
            t = np.arange(16000) / 16000.0
            loud = (0.9 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
            quiet = (0.001 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
            self.assertGreater(clf.judge(loud, 16000).horn, 0.5)
            self.assertLess(clf.judge(quiet, 16000).horn, 0.05)
            self.assertGreater(clf.judge(loud[:6000], 16000).horn, 0.1)      # a short sound is padded and still scored
            # 8 kHz input is resampled to 16 kHz
            self.assertGreater(clf.judge(loud[::2], 8000).horn, 0.5)

            # the listener keeps events the model likes and drops the others (no microphone needed)
            lst = AudioListener.__new__(AudioListener)
            import collections
            import queue
            lst.detector = type("D", (), {"sr": 16000})()
            lst.classifier, lst.min_score = clf, 0.3
            lst._ring, lst._pending, lst.events = collections.deque(), [], queue.Queue()
            lst._ring.append((1000.0, np.concatenate([quiet, loud, loud])))
            good = HornEvent(start=1001.0, end=1001.5, duration_s=0.5, peak_hz=440, level_db=-5, excess_db=20, tonal=0.9)
            bad = HornEvent(start=1000.0, end=1000.5, duration_s=0.5, peak_hz=440, level_db=-5, excess_db=20, tonal=0.9)
            lst._pending = [good, bad]
            lst._judge_pending(1003.0)
            kept = [lst.events.get_nowait() for _ in range(lst.events.qsize())]
            self.assertEqual(len(kept), 1)
            self.assertEqual(kept[0].start, 1001.0)
            self.assertGreater(kept[0].classifier_score, 0.3)
            self.assertIn("Vehicle horn", kept[0].sound_note)      # the administrator can see what was heard


class HornJudgementTests(unittest.TestCase):
    """The rules of the verdict only: no model needed, so these run everywhere."""

    def test_judgement_rules(self):
        from detector.horn_classifier import Judgement
        self.assertTrue(Judgement(0.8, 0.1, 0.1).accepted(0.3))
        self.assertFalse(Judgement(0.2, 0.0, 0.0).accepted(0.3))     # not sure enough
        self.assertFalse(Judgement(0.5, 0.7, 0.0).accepted(0.3))     # someone shouting is stronger
        self.assertFalse(Judgement(0.5, 0.0, 0.9).accepted(0.3))     # a siren is stronger

    def test_a_rooster_crowing_is_not_a_horn(self):
        # what happened at dawn: the layer trained on horns said 0.95, the sound model itself heard an animal
        # (Animal 0.86, Chicken, rooster 0.75, Livestock 0.70) and hardly any horn
        from detector.horn_classifier import Judgement
        rooster = Judgement(horn=0.95, voice=0.02, alarm=0.03, top=[("Animal", 0.86), ("Chicken, rooster", 0.75)],
                            horn_raw=0.06, animal=0.86)
        self.assertFalse(rooster.accepted(0.8))
        self.assertIn("animal", rooster.why_not(0.8))
        # a horn over a barking dog is still a horn: the horn sounds are the stronger
        self.assertTrue(Judgement(horn=0.93, voice=0.02, alarm=0.05, horn_raw=0.62, animal=0.41).accepted(0.8))
        # a faint bird in the background does not stop a horn the sound model hears
        self.assertTrue(Judgement(horn=0.9, voice=0.0, alarm=0.0, horn_raw=0.12, animal=0.1).accepted(0.8))
        # but a horn fainter than the bird is the bird
        self.assertFalse(Judgement(horn=0.9, voice=0.0, alarm=0.0, horn_raw=0.06, animal=0.1).accepted(0.8))

    def test_the_gates_false_alarms(self):
        # At the gate the trained layer said "horn" about quiet talking and a radio: the sound model heard
        # "Someone talking 0.14; music 0.06; motor vehicle 0.04" and "Music 0.14; talking 0.13; television 0.11",
        # all under the 0.15 floor, and no horn among them. Not horns.
        from detector.horn_classifier import Judgement
        talk = Judgement(horn=0.92, voice=0.14, alarm=0.0, music=0.06, horn_raw=0.03)
        self.assertFalse(talk.accepted(0.8))
        self.assertIn("hardly hears a horn", talk.why_not(0.8))
        radio = Judgement(horn=0.9, voice=0.13, alarm=0.0, music=0.14, horn_raw=0.08, other=0.11, other_name="Television")
        self.assertFalse(radio.accepted(0.8))
        self.assertIn("faint", radio.why_not(0.8))
        # a horn the sound model does hear, with the same quiet talking and radio around it, is still a horn
        self.assertTrue(Judgement(horn=0.92, voice=0.14, alarm=0.0, music=0.14, horn_raw=0.2).accepted(0.8))

    def test_only_honking(self):
        from detector.horn_classifier import Judgement
        # a door slamming, a whistle: the layer on horns liked them, the sound model knew better
        slam = Judgement(horn=0.9, voice=0.0, alarm=0.0, horn_raw=0.08, other=0.55, other_name="Slam")
        self.assertFalse(slam.accepted(0.8))
        self.assertIn("Slam", slam.why_not(0.8))
        self.assertTrue(slam.accepted(0.8, only_honking=False))      # (the older rules alone let it through)
        # a horn comes with its car, its engine and the traffic: those are the road, not something else
        # (Vehicle, Car and Engine are not counted in `other`), and a faint other sound is background
        self.assertTrue(Judgement(horn=0.92, voice=0.03, alarm=0.02, horn_raw=0.35, other=0.12, other_name="Speech").accepted(0.8))
        self.assertTrue(Judgement(horn=0.92, voice=0.03, alarm=0.02, horn_raw=0.35, other=0.3, other_name="Clatter").accepted(0.8))

    def test_a_clear_horn_counts_beside_voices_and_music(self):
        # HornBase's test clips: the trained layer is sure (0.8 or more) in each; what the sound model heard decides
        from detector.horn_classifier import Judgement
        J = lambda **k: Judgement(**{"horn": 0.97, "voice": 0.0, "alarm": 0.0, **k})
        self.assertTrue(J(voice=0.76, horn_raw=0.51).accepted(0.8))                 # a horn beside people talking
        self.assertTrue(J(music=0.54, horn_raw=0.39).accepted(0.8))                 # a horn with a radio on
        # street music with an accordion (UrbanSound8K) and a violin piece: never a horn, at a school least of all
        self.assertFalse(J(music=1.0, horn_raw=0.02, horn_like=0.64).accepted(0.8))
        self.assertFalse(J(music=1.0, horn_raw=0.24).accepted(0.8, only_honking=False))
        self.assertFalse(J(voice=0.74, horn_raw=0.08).accepted(0.8))                # talking, a faint horn at most
        music = J(horn=0.91, music=0.84, horn_raw=0.0)                              # music the layer took for a horn
        self.assertFalse(music.accepted(0.8))
        self.assertIn("music", music.why_not(0.8))
        # the rooster and the door slam are still not horns
        self.assertFalse(J(animal=0.86, horn_raw=0.05).accepted(0.8))
        self.assertFalse(J(other=0.55, other_name="Slam", horn_raw=0.10).accepted(0.8))

    def test_voices_and_music_are_not_counted_twice(self):
        import numpy as np
        from detector import horn_classifier as hc
        clf = hc.HornClassifier.__new__(hc.HornClassifier)
        clf.head, clf.names = None, {}
        best = np.full(521, 0.01)
        best[132], best[302], best[203] = 0.6, 0.35, 0.3           # music, a horn, a harmonica
        clf.features = lambda s, sr: best
        v = clf.judge(np.zeros(16000), 16000)
        self.assertLess(v.other, 0.05)                              # music has its own rule, not "something else"
        self.assertAlmostEqual(v.horn_like, 0.3)
        self.assertTrue(v.accepted(0.3))

    def test_the_road_and_background_go_with_a_horn(self):
        from detector.horn_classifier import ALLOWED_WITH_HORN, ANIMAL_CLASSES, ALARM_CLASSES, VOICE_CLASSES
        for k in (294, 300, 301, 310, 315, 320, 321, 337, 347, 503, 507):   # vehicle, car, truck, bus, motorcycle,
            self.assertIn(k, ALLOWED_WITH_HORN)                             # traffic, engine, revving, outdoors, noise
        for k in (94, 96, 102, 348, 352, 396) + ALARM_CLASSES + VOICE_CLASSES:  # rooster, goose honk, door, slam,
            self.assertNotIn(k, ALLOWED_WITH_HORN)                          # whistle, alarms, sirens, people
        self.assertFalse(set(ANIMAL_CLASSES) & ALLOWED_WITH_HORN)
        for k in (203, 204, 190, 325, 395):     # harmonica, accordion, wind instrument, train horn, foghorn:
            self.assertIn(k, ALLOWED_WITH_HORN)  # what the sound model often calls a car horn

    def test_the_animal_sounds_are_the_animal_classes(self):
        from detector.horn_classifier import ANIMAL_CLASSES, HORN_CLASSES, ALARM_CLASSES
        self.assertIn(94, ANIMAL_CLASSES)        # Chicken, rooster
        self.assertIn(96, ANIMAL_CLASSES)        # Crowing, cock-a-doodle-doo
        self.assertIn(102, ANIMAL_CLASSES)       # Honk (a goose's)
        self.assertFalse(set(ANIMAL_CLASSES) & set(HORN_CLASSES + ALARM_CLASSES))


if __name__ == "__main__":
    unittest.main()

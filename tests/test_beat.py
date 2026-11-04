"""The small movements that go with each sentence."""
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from avi_bot.motion import gestures, poses, twin as twin_mod   # noqa: E402


class BeatTest(unittest.TestCase):
    def test_small_quick_and_never_the_same(self):
        rng = random.Random(1)
        moves = [gestures.beat(0.9, rng) for _ in range(5)]
        self.assertTrue(all(0.5 <= m.duration <= 2.5 for m in moves))
        peaks = {tuple(sorted(m.keys[1][1].items())) for m in moves}
        self.assertEqual(len(peaks), 5)
        for m in moves:
            self.assertTrue(all(abs(v) <= 8.0 for _, off in m.keys for v in off.values()))

    def test_bigger_than_the_first_take_but_still_small(self):
        # He asked for "a little bigger" on 2026-11-03: the old beat peaked at
        # 3.5 deg of base turn and 4.5 of wrist dip.
        rng = random.Random(2)
        for _ in range(50):
            m = gestures.beat(0.9, rng)
            peak = m.keys[1][1]
            self.assertGreaterEqual(abs(peak["base_yaw"]), 2.25)
            self.assertGreaterEqual(abs(peak["wrist"]), 3.0)
            self.assertLessEqual(abs(peak["base_yaw"]), 5.25)
            self.assertLessEqual(abs(peak["wrist"]), 6.75)
        self.assertGreater(gestures.BEAT_SIDE[1], 3.5)
        self.assertGreater(gestures.BEAT_DIP[1], 4.5)

    def test_never_faster_than_the_arm(self):
        rng = random.Random(3)
        for _ in range(50):
            m = gestures.beat(0.5, rng)
            self.assertLessEqual(m.peak_rate(), gestures._rate() * 1.0001)

    def test_safe_from_where_it_talks(self):
        twin = twin_mod.load()
        if twin is None:
            self.skipTest("no twin here")
        here = poses.get_pose(poses.OBSERVE_POSE)
        for i in range(10):
            self.assertIsNone(twin.rehearse(here, gestures.beat(0.9, random.Random(i))))


class SpeakerTellsTheBody(unittest.TestCase):
    def test_each_sentence_is_announced(self):
        from avi_bot.voice import output
        heard = []
        Spoken = type("S", (), {})

        def chunk(n):
            s = Spoken()
            s.samples, s.rate, s.backend = [0] * n, 1000, "fake"
            return s
        sp = output.Speaker.__new__(output.Speaker)
        sp.voice = type("V", (), {"stream": staticmethod(lambda t: [chunk(500), chunk(1500)])})()
        import threading
        sp._lock, sp._line, sp._waiting, sp.halted, sp.said = threading.Lock(), threading.Lock(), 0, 0, 0
        sp.enabled = lambda: True
        sp._join_line = lambda: True
        sp._leave_line = lambda: None
        sp._play = lambda wav: None
        self.assertTrue(sp.say("One. Two.", on_sentence=lambda i, s: heard.append((i, s))))
        self.assertEqual(heard, [(0, 0.5), (1, 1.5)])


if __name__ == "__main__":
    unittest.main()

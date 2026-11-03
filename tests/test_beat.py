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
            self.assertTrue(all(abs(v) <= 5.0 for _, off in m.keys for v in off.values()))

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

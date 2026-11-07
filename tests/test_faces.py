"""V meets anyone new: the live face gallery (avi_bot/senses/faces.py)."""
import os
import random
import tempfile
import unittest

from avi_bot.senses import faces as F
from avi_bot.senses.store import Store


def person(seed):
    rng = random.Random(seed)
    return [rng.gauss(0, 1) for _ in range(128)]


def look(base, seed, noise=0.3):
    """The same face again: its vector plus a little noise, like a new frame."""
    rng = random.Random(seed)
    return [b + rng.gauss(0, noise) for b in base]


def show(faces, base, track, t0, n=F.MIN_LOOKS, seed=0):
    out = []
    for i in range(n):
        ev = faces.seen(t0 + i, track, look(base, seed * 100 + i))
        if ev is not None:
            out.append(ev)
    return out


class HisOtherLooks(unittest.TestCase):
    """2026-11-06: from his bed V didn't know him, asked his name twice, and "it's me"
    taught it nothing. A face can be merged into his, and a new face right after him is
    flagged as probably him."""

    def test_merged_his_bed_face_is_him_next_time(self):
        f = F.Faces()
        him, bed = person(1), person(2)
        for k in range(4):
            show(f, him, f"a{k}", 100 * k, seed=k)          # seen most: whose room it is
        ev = show(f, bed, "b", 1000, seed=9)
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0].detail["his_face"], "face_1")
        self.assertLess(ev[0].detail["him_seconds_ago"], 1000)
        out = f.merge(ev[0].detail["person"], "face_1")
        self.assertEqual(out["into"], "face_1")
        self.assertEqual(len(f.people), 1)
        self.assertEqual(show(f, bed, "c", 5000, seed=11), [])        # known now
        self.assertEqual(f.owner()["id"], 1)

    def test_merging_nonsense_says_so(self):
        f = F.Faces()
        show(f, person(1), "a", 0)
        self.assertIn("error", f.merge("face_9", "face_1"))
        self.assertIn("error", f.merge("face_1", "face_1"))

    def test_other_looks_survive_a_restart(self):
        f = F.Faces()
        show(f, person(1), "a", 0)
        show(f, person(2), "b", 100, seed=3)
        f.merge("face_2", "face_1")
        g = F.Faces(f.saved())
        self.assertEqual(show(g, person(2), "c", 500, seed=5), [])


class Gallery(unittest.TestCase):
    def test_a_new_face_is_announced_once(self):
        f, shaurya = F.Faces(), person(1)
        (ev,) = show(f, shaurya, track=1, t0=0)
        self.assertEqual(ev.kind, "new_person")
        self.assertEqual(ev.detail["person"], "face_1")
        self.assertEqual(show(f, shaurya, track=1, t0=10, n=5, seed=1), [])

    def test_a_returning_face_on_a_new_track_is_not_new(self):
        f, shaurya = F.Faces(), person(1)
        show(f, shaurya, track=1, t0=0)
        self.assertEqual(show(f, shaurya, track=2, t0=100, seed=2), [])
        self.assertEqual(f.in_view(102), ["face_1"])

    def test_a_different_face_is_new(self):
        f = F.Faces()
        show(f, person(1), track=1, t0=0)
        (ev,) = show(f, person(2), track=2, t0=1, seed=3)
        self.assertEqual(ev.detail["person"], "face_2")
        self.assertEqual(ev.detail["people_known_before"], 1)
        self.assertLess(ev.detail["closest_known"], F.MATCH)

    def test_a_glimpse_is_not_judged(self):
        f = F.Faces()
        self.assertEqual(show(f, person(1), track=1, t0=0, n=F.MIN_LOOKS - 1), [])
        self.assertEqual(f.people, [])

    def test_looks_that_disagree_are_not_a_new_person(self):
        """Two people swapping one box, or a bad crop, mustn't make a stranger up."""
        f, a, b = F.Faces(), person(1), person(2)
        evs = [f.seen(i, 1, look(a if i % 2 else b, i)) for i in range(F.MIN_LOOKS)]
        self.assertEqual([e for e in evs if e], [])

    def test_remembered_across_a_restart(self):
        f = F.Faces()
        show(f, person(1), track=1, t0=0)
        again = F.Faces(f.saved())
        self.assertEqual(show(again, person(1), track=9, t0=50, seed=4), [])
        (ev,) = show(again, person(5), track=10, t0=60, seed=5)
        self.assertEqual(ev.detail["person"], "face_2")

    def test_everyone_already_seen_is_learned_quietly(self):
        rows = [[float(i), 7.0] + look(person(1), i) for i in range(5)]
        f = F.Faces().learn_quietly(rows)
        self.assertEqual(len(f.people), 1)
        self.assertEqual(show(f, person(1), track=8, t0=100, seed=6), [])

    def test_in_view_forgets_who_left(self):
        f = F.Faces()
        show(f, person(1), track=1, t0=0)
        self.assertEqual(f.in_view(2 + F.IN_VIEW_S + 1), [])


class Runner(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = Store(os.path.join(self.dir, "s.db"))

    def tearDown(self):
        self.store.close()

    def loop(self, got):
        from avi_bot.senses.runner import Loop
        return Loop(lambda seq: (None, seq), self.store, on_event=got.append,
                    note=lambda m: None)

    def test_a_new_face_reaches_the_mind_and_the_log(self):
        got = []
        loop = self.loop(got)

        class Eyes:
            def face_vectors(self, frame):
                return [((10.0, 10.0, 50.0, 50.0), look(person(3), self.i))]
        eyes = Eyes()
        for i in range(F.MIN_LOOKS):
            eyes.i = i
            loop._face_ids(eyes, None, float(i))
        self.assertEqual([e.kind for e in got], ["new_person"])
        self.assertEqual([k for _, k, _ in self.store.events()], ["new_person"])

    def test_past_faces_in_the_store_are_known_at_startup(self):
        for i in range(5):
            self.store.vector(float(i), "face_id", [4.0] + look(person(3), i))
        self.store.commit()
        got = []
        loop = self.loop(got)
        self.assertEqual(len(loop.faces.people), 1)
        self.assertIsNotNone(self.store.load("faces"))


if __name__ == "__main__":
    unittest.main()

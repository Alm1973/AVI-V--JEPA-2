"""The background sense of its own movement (perception/feel.py), with fakes:
no camera, no ORB, no robot."""
import ast
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from avi_bot.perception import feel, horizon, selfmodel         # noqa: E402

PX = selfmodel.PX_PER_DEG
HOME = {"base_yaw": 90.0, "shoulder": 50.0, "elbow": 90.0, "wrist": 100.0}


class FakeBody:
    """The view turns one degree per degree of base_yaw (right) and of wrist
    (up), and the shoulder and elbow do nothing to it."""

    def view_change(self, before, after):
        return (after["base_yaw"] - before["base_yaw"],
                after["wrist"] - before["wrist"])


def pose(**moved):
    return dict(HOME, **moved)


def feel_with(slack=None):
    return feel.Feel(FakeBody(), slack=slack, clock=lambda: 1000.0)


def slid(deg_right=0.0, deg_up=0.0, share=1.0):
    """What ORB reads when the camera turned: content slides the other way."""
    return (-deg_right * PX * share, deg_up * PX * share)


class Agreement(unittest.TestCase):
    def test_a_picture_that_slid_the_expected_way_agrees(self):
        f = feel_with()
        row = f.add(pose(), pose(base_yaw=100.0), slid(deg_right=10.0))
        self.assertEqual(row["verdict"], "agreed")
        self.assertEqual(row["joint"], "base_yaw")
        self.assertAlmostEqual(row["ratio"], 1.0, places=2)

    def test_size_is_loose_but_the_direction_is_not(self):
        f = feel_with()
        # Looking up, a base turn slides the picture less than the model says.
        near = f.add(pose(), pose(base_yaw=100.0), slid(deg_right=10.0, share=0.4))
        self.assertEqual(near["verdict"], "agreed")
        wrong = f.add(pose(), pose(base_yaw=100.0), slid(deg_right=-10.0))
        self.assertEqual(wrong["verdict"], "disagreed")
        self.assertFalse(wrong["dead"])
        self.assertLess(wrong["ratio"], 0)

    def test_a_vertical_move_is_judged_on_the_vertical(self):
        f = feel_with()
        self.assertEqual(f.add(pose(), pose(wrist=110.0),
                               slid(deg_up=10.0))["verdict"], "agreed")
        self.assertEqual(f.add(pose(), pose(wrist=110.0),
                               slid(deg_right=10.0))["verdict"], "disagreed")

    def test_the_counts_and_the_rate(self):
        f = feel_with()
        for _ in range(5):
            f.add(pose(), pose(base_yaw=100.0), slid(deg_right=10.0))
        f.add(pose(), pose(wrist=110.0), slid(deg_up=-10.0))     # wrong way
        f.add(pose(), pose(wrist=110.0), None, why="dark")
        s = f.summary()
        self.assertEqual((s["agreed"], s["disagreed"], s["cant_tell"]), (5, 1, 1))
        self.assertEqual(s["judged"], 6)
        self.assertAlmostEqual(s["agree_rate"], 5 / 6, places=2)
        self.assertEqual(s["moves"], 7)

    def test_the_dominant_joint_is_the_one_that_turned_the_view_most(self):
        f = feel_with()
        row = f.add(pose(), pose(base_yaw=92.0, wrist=112.0, shoulder=60.0),
                    slid(deg_right=2.0, deg_up=12.0))
        self.assertEqual(row["joint"], "wrist")


class CantTell(unittest.TestCase):
    def test_a_move_it_could_not_measure_is_never_a_failure(self):
        f = feel_with()
        for why in ("dark", "too few features", "no new picture", None):
            row = f.add(pose(), pose(base_yaw=120.0), None, why=why)
            self.assertEqual(row["verdict"], "cant_tell")
            self.assertFalse(row["dead"])
        s = f.summary()
        self.assertEqual((s["agreed"], s["disagreed"], s["cant_tell"]), (0, 0, 4))
        self.assertIsNone(s["agree_rate"])
        self.assertFalse(s["not_moving"])
        self.assertEqual(s["dead_run"], 0)

    def test_a_long_dark_night_never_says_the_arm_is_dead(self):
        f = feel_with()
        events = [f.add(pose(), pose(base_yaw=130.0), None, why="dark")["event"]
                  for _ in range(50)]
        self.assertEqual(set(events), {None})

    def test_dark_pictures_are_not_measured_at_all(self):
        calls = []

        def register(a, b):
            calls.append(1)
            return {"dx_px": 1.0, "dy_px": 1.0}
        got = feel.slide((b"a", 1), (b"b", 2), lambda j: Img(30.0), register)
        self.assertEqual(got, (None, "dark"))
        self.assertEqual(calls, [])

    def test_a_view_orb_cannot_read_is_cant_tell(self):
        def register(a, b):
            raise horizon.NotMeasurable("only 3 inliers")
        got = feel.slide((b"a", 1), (b"b", 2), lambda j: Img(120.0), register)
        self.assertEqual(got, (None, "only 3 inliers"))

    def test_a_frozen_stream_is_not_a_dead_arm(self):
        got = feel.slide((b"a", 7), (b"a", 7), lambda j: Img(120.0),
                         lambda a, b: self.fail("no new picture to register"))
        self.assertEqual(got, (None, "no new picture"))
        self.assertEqual(feel.slide((None, 0), (b"a", 1), lambda j: Img(1), None)[1],
                         "no picture")

    def test_the_slide_is_scaled_to_the_reference_width(self):
        # Measured on a picture half as wide as PX_PER_DEG's: twice the pixels.
        got, why = feel.slide((b"a", 1), (b"b", 2), lambda j: Img(120.0, width=640),
                              lambda a, b: {"dx_px": -50.0, "dy_px": 10.0})
        self.assertIsNone(why)
        self.assertEqual(got, (-100.0, 20.0))


class Img:
    def __init__(self, level, width=640):
        self._level = level
        self.shape = (width * 9 // 16, width)

    def mean(self):
        return self._level


class SmallMoves(unittest.TestCase):
    def test_a_move_under_the_threshold_is_skipped(self):
        f = feel_with()
        self.assertIsNone(f.add(pose(), pose(base_yaw=92.0), slid(deg_right=2.0)))
        self.assertFalse(f.worth(pose(), pose(base_yaw=92.0)))
        self.assertTrue(f.worth(pose(), pose(base_yaw=94.0)))
        s = f.summary()
        self.assertEqual((s["moves"], s["skipped"]), (0, 1))

    def test_moves_that_cancel_out_are_skipped(self):
        class Cancels(FakeBody):
            def view_change(self, before, after):
                return (0.0, 0.0)
        f = feel.Feel(Cancels())
        self.assertIsNone(f.add(pose(), pose(shoulder=70.0, elbow=70.0), (0, 0)))

    def test_no_body_model_means_nothing_is_judged(self):
        f = feel.Feel(None)
        self.assertFalse(f.worth(pose(), pose(base_yaw=140.0)))
        self.assertIsNone(f.add(pose(), pose(base_yaw=140.0), (1, 1)))

    def test_slack_can_swallow_a_small_move(self):
        f = feel_with()
        # base_yaw has 18 degrees of slack: a still picture after 10 says nothing.
        row = f.add(pose(), pose(base_yaw=100.0), (0.0, 0.0))
        self.assertEqual(row["verdict"], "cant_tell")
        self.assertEqual(f.summary()["dead_run"], 0)
        # Past 1.5x the slack, it does.
        row = f.add(pose(), pose(base_yaw=130.0), (0.0, 0.0))
        self.assertEqual(row["verdict"], "disagreed")
        self.assertTrue(row["dead"])
        # The wrist's slack is 4: 6 degrees is a clear move.
        self.assertTrue(f.add(pose(), pose(wrist=106.0), (1.0, 2.0))["dead"])
        self.assertEqual(f.add(pose(), pose(wrist=105.0), (1.0, 2.0))["verdict"],
                         "cant_tell")


class ArmNotMoving(unittest.TestCase):
    def dead(self, f):
        return f.add(pose(), pose(wrist=115.0), (2.0, 3.0))

    def good(self, f):
        return f.add(pose(), pose(wrist=115.0), slid(deg_up=15.0))

    def test_several_dead_moves_warn_once_and_it_clears(self):
        f = feel_with()
        events = [self.dead(f)["event"] for _ in range(3)]
        self.assertEqual(events, [None, None, None])
        self.assertFalse(f.summary()["not_moving"])
        self.assertEqual(self.dead(f)["event"], "arm_not_moving")
        self.assertTrue(f.summary()["not_moving"])
        self.assertEqual(f.summary()["dead_run"], 4)
        self.assertEqual([self.dead(f)["event"] for _ in range(3)], [None] * 3)
        self.assertEqual(self.good(f)["event"], "arm_moving_again")
        self.assertFalse(f.summary()["not_moving"])
        self.assertEqual([self.good(f)["event"] for _ in range(3)], [None] * 3)

    def test_one_good_move_in_the_run_starts_it_over(self):
        f = feel_with()
        for _ in range(3):
            self.dead(f)
        self.good(f)
        self.assertEqual(f.summary()["dead_run"], 0)
        for _ in range(3):
            self.assertIsNone(self.dead(f)["event"])

    def test_moves_it_cant_tell_neither_count_nor_break_the_run(self):
        f = feel_with()
        for _ in range(3):
            self.dead(f)
        f.add(pose(), pose(wrist=115.0), None, why="dark")
        f.add(pose(), pose(wrist=101.0), (0, 0))                  # too small
        self.assertEqual(f.summary()["dead_run"], 3)
        self.assertEqual(self.dead(f)["event"], "arm_not_moving")

    def test_it_can_warn_again_after_clearing(self):
        f = feel_with()
        for _ in range(4):
            self.dead(f)
        self.good(f)
        events = [self.dead(f)["event"] for _ in range(4)]
        self.assertEqual(events, [None, None, None, "arm_not_moving"])

    def test_a_picture_that_moved_the_wrong_way_is_not_a_dead_arm(self):
        f = feel_with()
        for _ in range(3):
            self.dead(f)
        f.add(pose(), pose(wrist=115.0), slid(deg_up=-15.0))
        self.assertEqual(f.summary()["dead_run"], 0)


class Summary(unittest.TestCase):
    def test_its_shape(self):
        f = feel_with()
        f.add(pose(), pose(base_yaw=100.0), slid(deg_right=10.0, share=0.5))
        f.add(pose(), pose(base_yaw=100.0), slid(deg_right=10.0, share=0.7))
        f.add(pose(), pose(base_yaw=100.0), slid(deg_right=10.0, share=0.9))
        f.add(pose(), pose(wrist=110.0), None, why="dark")
        s = f.summary()
        self.assertEqual(set(s), {"moves", "skipped", "agreed", "disagreed",
                                  "cant_tell", "judged", "agree_rate", "by_joint",
                                  "dead_run", "not_moving", "last_at"})
        self.assertEqual(set(s["by_joint"]), {"base_yaw", "wrist"})
        self.assertAlmostEqual(s["by_joint"]["base_yaw"]["ratio"], 0.7, places=2)
        self.assertIsNone(s["by_joint"]["wrist"]["ratio"])
        self.assertEqual(s["by_joint"]["wrist"]["cant_tell"], 1)
        self.assertEqual(s["last_at"], 1000.0)
        json.dumps(s)                                  # it goes over HTTP

    def test_nothing_yet(self):
        s = feel_with().summary()
        self.assertEqual((s["moves"], s["judged"], s["by_joint"]), (0, 0, {}))
        self.assertIsNone(s["agree_rate"])
        self.assertIsNone(s["last_at"])
        self.assertFalse(s["not_moving"])

    def test_the_record_is_rolling(self):
        f = feel_with()
        for _ in range(feel.KEEP):
            f.add(pose(), pose(wrist=115.0), (2.0, 3.0))
        for _ in range(feel.KEEP):
            f.add(pose(), pose(wrist=115.0), slid(deg_up=15.0))
        s = f.summary()
        self.assertEqual(s["by_joint"]["wrist"]["disagreed"], 0)
        self.assertEqual(s["by_joint"]["wrist"]["agreed"], feel.KEEP)
        self.assertEqual(s["moves"], 2 * feel.KEEP)

    def test_what_the_mind_gets_is_small(self):
        f = feel_with()
        f.add(pose(), pose(wrist=115.0), slid(deg_up=15.0))
        f.add(pose(), pose(wrist=115.0), slid(deg_up=15.0))
        f.add(pose(), pose(wrist=115.0), slid(deg_up=-15.0))
        b = f.brief()
        self.assertEqual(b["agreed"], "2 of 3")
        self.assertEqual(set(b), {"moves", "not_moving", "dead_run", "last_at", "agreed"})
        self.assertNotIn("agreed", feel_with().brief())


class Seeing(unittest.TestCase):
    """Watch: a move ends when the commanded pose has been still for a moment."""

    def run_polls(self, w, steps):
        out = []
        for now, target, busy, sent, shot in steps:
            got = w.poll(now, target, busy, sent, shot)
            if got:
                out.append((now, got))
        return out

    def test_a_pose_change_is_one_move_with_a_picture_each_side(self):
        w = feel.Watch(speed_deg_s=27.0)
        steps = [(t * 0.2, pose(), False, pose(), ("still", t)) for t in range(10)]
        # At 2.0 s the target jumps 27 degrees: 1 s of travel, then 0.5 s to settle.
        for t in range(10, 30):
            now = t * 0.2
            steps.append((now, pose(base_yaw=117.0), False,
                          pose(base_yaw=117.0), ("moved", t)))
        got = self.run_polls(w, steps)
        self.assertEqual(len(got), 1)
        at, (before, after) = got[0]
        self.assertAlmostEqual(at, 2.0 + 27.0 / 27.0 + 0.5, delta=0.21)
        self.assertEqual(before[0]["base_yaw"], 90.0)
        self.assertEqual(before[1][0], "still")
        self.assertEqual(after[0]["base_yaw"], 117.0)
        self.assertEqual(after[1][0], "moved")

    def test_nothing_is_reported_while_the_arm_is_still(self):
        w = feel.Watch()
        steps = [(t * 0.2, pose(), False, pose(), ("a", t)) for t in range(100)]
        self.assertEqual(self.run_polls(w, steps), [])

    def test_a_gesture_ends_when_it_stops_playing(self):
        w = feel.Watch()
        steps = [(t * 0.2, pose(), False, pose(), ("a", t)) for t in range(8)]
        for t in range(8, 20):
            steps.append((t * 0.2, pose(), True, pose(wrist=130.0), ("b", t)))
        for t in range(20, 30):
            steps.append((t * 0.2, pose(), False, pose(), ("c", t)))
        (at, (before, after)), = self.run_polls(w, steps)
        self.assertAlmostEqual(at, 19 * 0.2 + 0.5, delta=0.21)
        self.assertEqual(before[1][0], "a")

    def test_a_second_move_before_the_first_settles_is_one_span(self):
        w = feel.Watch()
        steps = [(t * 0.2, pose(), False, pose(), ("a", t)) for t in range(8)]
        steps += [(1.6, pose(base_yaw=100.0), False, pose(base_yaw=100.0), ("b", 8)),
                  (1.8, pose(base_yaw=100.0), False, pose(base_yaw=100.0), ("b", 9)),
                  (2.0, pose(base_yaw=110.0), False, pose(base_yaw=110.0), ("b", 10))]
        steps += [(2.0 + t * 0.2, pose(base_yaw=110.0), False,
                   pose(base_yaw=110.0), ("c", t)) for t in range(1, 15)]
        (at, (before, after)), = self.run_polls(w, steps)
        self.assertEqual((before[0]["base_yaw"], after[0]["base_yaw"]), (90.0, 110.0))

    def test_a_long_drag_is_not_one_move(self):
        w = feel.Watch(max_span_s=5.0)
        steps = [(t * 0.2, pose(), False, pose(), ("a", t)) for t in range(8)]
        steps += [(1.6 + t * 0.2, pose(base_yaw=90.0 + t), False, pose(), ("b", t))
                  for t in range(60)]
        steps += [(14.0 + t * 0.2, pose(base_yaw=150.0), False, pose(), ("c", t))
                  for t in range(15)]
        self.assertEqual(self.run_polls(w, steps), [])
        # And the next move is measured from where that one ended.
        more = [(17.0 + t * 0.2, pose(base_yaw=170.0 if t >= 5 else 150.0), False,
                 pose(), ("d", t)) for t in range(40)]
        self.assertEqual(len(self.run_polls(w, more)), 1)

    def test_a_move_when_nothing_was_ever_still_has_no_before(self):
        w = feel.Watch()
        steps = [(0.0, pose(), False, pose(), ("a", 0)),
                 (0.2, pose(base_yaw=120.0), False, pose(), ("a", 1))]
        steps += [(0.4 + t * 0.2, pose(base_yaw=120.0), False, pose(), ("b", t))
                  for t in range(30)]
        self.assertEqual(self.run_polls(w, steps), [])
        self.assertIsNotNone(w.rest)

    def test_reset_forgets_a_move_under_way(self):
        w = feel.Watch()
        for t in range(8):
            w.poll(t * 0.2, pose(), False, pose(), ("a", t))
        w.poll(1.6, pose(base_yaw=120.0), False, pose(), ("b", 0))
        w.reset()                                  # a survey took the arm
        steps = [(2.0 + t * 0.2, pose(base_yaw=120.0), False, pose(), ("c", t))
                 for t in range(30)]
        self.assertEqual(self.run_polls(w, steps), [])

    def test_the_picture_is_only_held_never_looked_at(self):
        class Boom:
            def __getattr__(self, name):
                raise AssertionError("the watch touched the picture")
        w = feel.Watch()
        for t in range(30):
            w.poll(t * 0.2, pose(), False, pose(), Boom())


class Logging(unittest.TestCase):
    def test_a_row_is_numbers_and_the_file_rotates(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "felt-moves-dev.jsonl")
            f = feel_with()
            before, after = pose(), pose(wrist=115.0)
            row = f.add(before, after, slid(deg_up=15.0))
            feel.log_row(path, row, before, after, cap=300)
            with open(path) as fh:
                rec = json.loads(fh.read())
            self.assertEqual(rec["joint"], "wrist")
            self.assertEqual(rec["after"]["wrist"], 115.0)
            self.assertNotIn("jpeg", json.dumps(rec))
            for _ in range(5):
                feel.log_row(path, row, before, after, cap=300)
            self.assertTrue(os.path.exists(path + ".1"))
            self.assertLessEqual(os.path.getsize(path), 600)
            self.assertFalse(os.path.exists(path + ".2"))


def load_state():
    spec = importlib.util.spec_from_file_location(
        "avi_home_state_for_feel", ROOT / "avi_home" / "state.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TheMindIsToldOnlyWhenSomethingIsWrong(unittest.TestCase):
    NOW = 1_790_000_000.0

    def test_the_state_line_says_so_when_the_arm_is_not_moving(self):
        state = load_state()
        line = state.describe({"now": self.NOW, "feel": {
            "not_moving": True, "dead_run": 4, "last_at": self.NOW - 600}})
        self.assertIn("your arm doesn't seem to be moving", line)
        self.assertIn("the last 4 moves didn't move the picture", line)
        self.assertIn("10 min ago", line)

    def test_and_says_nothing_when_all_is_well(self):
        state = load_state()
        for feel_state in (None, {}, {"moves": 9, "agreed": "8 of 9",
                                      "not_moving": False, "dead_run": 1}):
            line = state.describe({"now": self.NOW, "feel": feel_state})
            self.assertNotIn("moving", line)
            self.assertNotIn("picture", line)


if __name__ == "__main__":
    unittest.main()

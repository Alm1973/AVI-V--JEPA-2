"""Looking all the way round for something: slowly, each stop checked once the picture
is still, stopping on it or going back where it started. He asked (2026-11-05): a quick
look-around read three frames mid-turn, recognised nothing, and stopped on the door."""
import ast
import math
import re
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "avi_bot" / "dashboard" / "server.py"


def functions(*names, **space):
    """server.py's module functions of these names, run against the given helpers."""
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    picked = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    assert {n.name for n in picked} == set(names), "missing from server.py"
    ns = {"math": math, "re": re, "SWEEP_ROWS": (0.0, -14.0), "SWEEP_SETTLE_S": 0.0,
          "SWEEP_HOLD_S": 120.0, "SWEEP_STEP_FRACTION": 0.55, "LOOK_HOLD_S": 10.0,
          "CAMERA_HFOV_DEG": 60.0, **space}
    exec(compile(ast.Module(body=picked, type_ignores=[]), str(SRC), "exec"), ns)
    return ns


class Plan(unittest.TestCase):
    def setUp(self):
        self.plan = functions("sweep_plan")["sweep_plan"]

    def test_it_covers_the_whole_turn_starting_where_it_is(self):
        stops = self.plan(90.0, 0.0, (20.0, 160.0), (-40.0, 40.0), 46.0)
        level = [y for y, w in stops if w == 0.0]
        self.assertEqual(level[0], 90.0)
        self.assertEqual(min(level), 20.0)
        self.assertEqual(max(level), 160.0)
        gaps = sorted(level)
        self.assertTrue(all(b - a <= 46.0 for a, b in zip(gaps, gaps[1:])))

    def test_nearest_first_then_a_lower_row(self):
        stops = self.plan(90.0, 0.0, (20.0, 160.0), (-40.0, 40.0), 46.0)
        level = [y for y, w in stops if w == 0.0]
        self.assertEqual(level, sorted(level, key=lambda y: abs(y - 90.0)))
        self.assertIn(-14.0, {w for _, w in stops})
        self.assertLess(max(i for i, (_, w) in enumerate(stops) if w == 0.0),
                        min(i for i, (_, w) in enumerate(stops) if w == -14.0))

    def test_a_wrist_at_its_limit_doesnt_look_at_the_same_places_twice(self):
        stops = self.plan(90.0, -40.0, (20.0, 160.0), (-40.0, 40.0), 46.0)
        self.assertEqual(len(stops), len(set(stops)))
        self.assertEqual({w for _, w in stops}, {-40.0})


class Reading(unittest.TestCase):
    def setUp(self):
        ns = functions("parse_where", "is_person")
        self.where, self.person = ns["parse_where"], ns["is_person"]

    def test_the_vision_models_answers(self):
        for text, want in (("no", None), ("No.", None), ("Left", "left"),
                           ("right.", "right"), ("Center", "center"), ("in the middle", "center"),
                           ("There is a bed on the left.", "left"), ("Yes", "center"),
                           ("No, there is no bed; a door is on the left.", None),
                           ("I don't see one.", None), ("", None)):
            self.assertEqual(self.where(text), want, text)

    def test_who_counts_as_him(self):
        for t in ("me", "Shaurya", "a person", "someone"):
            self.assertTrue(self.person(t), t)
        for t in ("bed", "my keys", "the door"):
            self.assertFalse(self.person(t), t)


class FakeArm:
    def __init__(self):
        self.pose = {"base_yaw": 90.0, "wrist": 0.0, "shoulder": 0.0, "elbow": 0.0}
        self.config = type("C", (), {"soft_limits": staticmethod(
            lambda j: (20.0, 160.0) if j == "base_yaw" else (-40.0, 40.0))})()
        self.engine = type("E", (), {"held": staticmethod(lambda: False)})()
        self.held_for = []

    def snapshot(self):
        return dict(self.pose)

    def set(self, joint, value):
        self.pose[joint] = value

    def hold(self, s):
        self.held_for.append(s)

    def twin_allows(self, here, there):
        return True


class Searching(unittest.TestCase):
    def make(self, seen_at=None):
        arm = FakeArm()
        looked = []

        def found(arm_, latest, thing, person, want, arrived):
            looked.append(arm_.pose["base_yaw"])
            return "seen" if seen_at is not None and abs(arm_.pose["base_yaw"] - seen_at) < 1 \
                else None

        def yaw_to(arm_, target, settle):
            arm_.pose["base_yaw"] = target
        settled = []
        ns = functions("search_for", "sweep_plan", "is_person",
                       _detectable=lambda t: None, _hfov=lambda a: 84.0,
                       _found_here=found, _yaw_to=yaw_to,
                       _settle=lambda latest, timeout=0: settled.append(1),
                       arrival_s=lambda a, b, margin=0: 0.0,
                       time=type("T", (), {"sleep": staticmethod(lambda s: None),
                                           "time": staticmethod(lambda: 0.0)}))
        return arm, ns["search_for"], looked, settled

    def test_it_stops_on_the_thing(self):
        arm, search, looked, settled = self.make(seen_at=20.0)
        found, how = search(arm, object(), "bed")
        self.assertTrue(found)
        self.assertEqual(arm.pose["base_yaw"], 20.0)
        self.assertEqual(len(settled), len(looked))      # every stop let go still first

    def test_nowhere_it_goes_back_where_it_started(self):
        arm, search, looked, _ = self.make(seen_at=None)
        found, how = search(arm, object(), "bed")
        self.assertFalse(found)
        self.assertEqual(arm.pose["base_yaw"], 90.0)
        self.assertEqual(arm.pose["wrist"], 0.0)
        self.assertGreaterEqual(len(set(looked)), 5)       # the whole turn, not three frames
        self.assertIn("back where it started", how)


if __name__ == "__main__":
    unittest.main()

"""The digital twin: the arm's real shape, tried here so the servos don't have to."""
import unittest

import numpy as np

from avi_bot.motion import engine, poses, twin as T


class TwinTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = T.load()
        cls.limits = poses.load().soft_limits

    def test_every_pose_it_has_really_held_is_safe_here(self):
        """The best evidence the twin has: these have all been on the real arm."""
        for name, pose in poses.POSES.items():
            self.assertTrue(self.t.check(pose)["ok"], name)

    def test_at_the_scan_pose_it_is_the_scan(self):
        placed = self.t.place(self.t.reference)
        for name in T.PARTS:
            self.assertTrue(np.allclose(placed[name], self.t.parts[name]), name)

    def test_parts_stay_rigid_when_a_joint_turns(self):
        pose = dict(self.t.reference, shoulder=80.0, elbow=100.0, wrist=150.0)
        placed = self.t.place(pose)
        for name in T.PARTS:
            before = self.t.parts[name]
            d0 = np.linalg.norm(before[0] - before[-1])
            d1 = np.linalg.norm(placed[name][0] - placed[name][-1])
            self.assertAlmostEqual(d0, d1, places=6, msg=name)

    def test_the_base_turns_everything_above_it_and_not_the_plate(self):
        placed = self.t.place(dict(self.t.reference, base_yaw=130.0))
        self.assertTrue(np.allclose(placed["base"], self.t.parts["base"]))
        self.assertFalse(np.allclose(placed["upper"], self.t.parts["upper"]))
        self.assertAlmostEqual(placed["upper"][:, 2].min(), self.t.parts["upper"][:, 2].min(), places=6)

    def test_it_catches_a_pose_that_folds_into_itself(self):
        rows = self.t.sweep(self.limits, step=30.0)
        self.assertGreater((rows[:, 6] < 0.5).sum(), 0)
        self.assertGreater((rows[:, 6] > 0.5).sum(), 0)

    def test_the_way_there_is_checked_not_only_the_end(self):
        checks = []
        real = self.t.check

        def only_the_middle_is_bad(pose):
            checks.append(pose)
            bad = abs(pose["shoulder"] - 60.0) < 3.0
            return {"desk_m": 0.0 if bad else 0.1, "self_m": 0.1, "ok": not bad, "why": "mid" if bad else None}
        self.t.check = only_the_middle_is_bad
        try:
            start = dict(self.t.reference, shoulder=30.0)
            got = self.t.check_path(start, {"shoulder": 90.0})
        finally:
            self.t.check = real
        self.assertEqual(got["why"], "mid")

    def test_too_close_already_can_still_move_away(self):
        real = self.t.check
        self.t.check = lambda p: {"desk_m": p["shoulder"] / 1000.0, "self_m": 0.1,
                                  "ok": False, "why": "low"}
        try:
            self.assertIsNone(self.t.check_path(dict(self.t.reference, shoulder=30.0), {"shoulder": 90.0}))
        finally:
            self.t.check = real

    def test_a_dance_is_rehearsed(self):
        move = engine.KeyframeMove("x", [(0.0, {}), (1.0, {"shoulder": 2.0})], 1.0)
        self.assertIsNone(self.t.rehearse(self.t.reference, move))
        real = self.t.check
        self.t.check = lambda p: {"desk_m": 0.0 if p["shoulder"] > self.t.reference["shoulder"] else 0.1,
                                  "self_m": 0.1, "ok": p["shoulder"] <= self.t.reference["shoulder"],
                                  "why": "hit"}
        try:
            self.assertEqual(self.t.rehearse(self.t.reference, move)["why"], "hit")
        finally:
            self.t.check = real

    def test_it_can_aim_from_what_it_learned_without_moving(self):
        table = self.t.sweep(self.limits, step=30.0)
        pose = self.t.aim(table, 10.0, 0.0, near=self.t.reference)
        self.assertLess(abs(pose["elevation"]), 30.0)
        self.assertGreater(pose["base_yaw"], self.t.body.centre_yaw)


if __name__ == "__main__":
    unittest.main()

"""The measured tilt (motion/aim_tilt.py): what aiming and the state line believe, kept
apart from the geometry that keeps the arm off the desk."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from avi_bot.motion import aim_tilt, body as body_mod, poses   # noqa: E402

try:
    import numpy as np
    from avi_bot.motion import twin as twin_mod                # noqa: E402
except ImportError:
    np = twin_mod = None

# Joint angles -> the elevation measured from image roll during base turns.
MEASURED = [
    (poses.POSES["TALL"], 17.7),
    (poses.POSES["OBSERVE"], -17.0),
    ({"shoulder": 45.0, "elbow": 85.0, "wrist": 125.0}, 20.7),
    ({"shoulder": 70.0, "elbow": 115.0, "wrist": 150.0}, -13.6),
    ({"shoulder": 45.0, "elbow": 140.0, "wrist": 125.0}, -19.1),
]
WORST_RESIDUAL = 3.93
JOINTS = ("shoulder", "elbow", "wrist")
SERVER = Path(__file__).resolve().parents[1] / "avi_bot/dashboard/server.py"


def body():
    return body_mod.Body.from_config(poses.load())


def at(**joints):
    return dict({"base_yaw": 90.0}, **joints)


class TheFit(unittest.TestCase):
    def test_the_five_points_come_back_within_the_residual(self):
        for joints, seen in MEASURED:
            self.assertLessEqual(abs(aim_tilt.measured(joints) - seen), WORST_RESIDUAL, joints)

    def test_the_offset_is_the_least_squares_one(self):
        """With the gains fixed, least squares leaves the residuals averaging zero."""
        left = [seen - aim_tilt.measured(joints) for joints, seen in MEASURED]
        self.assertAlmostEqual(sum(left) / len(left), 0.0, places=3)

    def test_it_beats_the_geometry_on_what_was_measured(self):
        b = body()
        ours = sum(abs(aim_tilt.measured(j) - seen) for j, seen in MEASURED)
        theirs = sum(abs(b.elevation(at(**{k: j[k] for k in JOINTS})) - seen)
                     for j, seen in MEASURED)
        self.assertLess(ours, theirs)

    def test_the_box_is_exactly_what_the_five_poses_span(self):
        fit = aim_tilt.load()
        for joint in JOINTS:
            values = [j[joint] for j, _ in MEASURED]
            self.assertEqual(fit[joint + "_min"], min(values), joint)
            self.assertEqual(fit[joint + "_max"], max(values), joint)


class OutsideWhatWasMeasured(unittest.TestCase):
    def test_each_joint_past_either_edge_falls_back_to_the_geometry(self):
        b = body()
        middle = at(shoulder=60.0, elbow=110.0, wrist=150.0)
        self.assertIsNotNone(aim_tilt.measured(middle))
        fit = aim_tilt.load()
        for joint in JOINTS:
            for pose in (dict(middle, **{joint: fit[joint + "_min"] - 0.5}),
                         dict(middle, **{joint: fit[joint + "_max"] + 0.5})):
                self.assertIsNone(aim_tilt.measured(pose), joint)
                self.assertEqual(aim_tilt.elevation(b, pose), b.elevation(pose), joint)

    def test_the_low_poses_the_gains_would_break_stay_geometric(self):
        b = body()
        for name in ("REST", "LOW"):
            pose = poses.POSES[name]
            self.assertEqual(aim_tilt.elevation(b, pose), b.elevation(pose), name)

    def test_with_no_table_everything_is_geometry(self):
        b = body()
        with mock.patch.object(aim_tilt, "_FIT", None):
            pose = poses.POSES["TALL"]
            self.assertIsNone(aim_tilt.measured(pose))
            self.assertEqual(aim_tilt.elevation(b, pose), b.elevation(pose))


class TheGeometryIsUntouched(unittest.TestCase):
    def test_the_body_config_has_not_taken_the_fit(self):
        raw = poses.load().raw["body"]
        self.assertEqual((raw["shoulder_gain"], raw["elbow_gain"]), (1.0, 0.79))

    def test_the_body_model_still_gives_its_own_numbers(self):
        b = body()
        self.assertEqual((b.shoulder_gain, b.elbow_gain, b.wrist_gain), (1.0, 0.79, 1.03))
        tall = poses.get_pose("TALL")
        self.assertAlmostEqual(b.elevation(tall), 16.171, places=3)
        self.assertAlmostEqual(b.points(tall)["lens"][2], 0.344, delta=0.01)
        self.assertLess(b.elevation(poses.get_pose("OBSERVE")), -23.0)

    def test_every_taught_pose_still_clears_the_desk(self):
        b = body()
        for name, pose in poses.POSES.items():
            self.assertGreater(b.clearance(pose), 0.0, name)


class TheStateLine(unittest.TestCase):
    def test_the_state_says_the_measured_tilt_and_keeps_the_geometric_clearance(self):
        """Read from source: server.py needs the MSI's cv2, and a slip here would be
        swallowed by the try around it, so the camera would just vanish from the line."""
        src = SERVER.read_text()
        block = src[src.index("def body_state(self):"):]
        block = block[block.index('out["camera"]'):block.index('out["feel"]')]
        self.assertIn("aim_tilt_mod.elevation(model, pose)", block)
        self.assertIn("model.clearance(pose)", block)
        self.assertNotIn("model.elevation", block)
        self.assertIn("import aim_tilt as aim_tilt_mod", src)


@unittest.skipIf(twin_mod is None, "needs numpy")
class Aiming(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t = twin_mod.load()
        cls.table = cls.t.sweep(poses.load().soft_limits, step=30.0)

    def test_the_table_and_the_checks_keep_the_geometry(self):
        for row in self.table:
            pose = at(shoulder=row[0], elbow=row[1], wrist=row[2])
            self.assertEqual(row[5], self.t.body.elevation(pose))

    def test_it_picks_the_row_the_fit_says_looks_there(self):
        fit_pose = at(shoulder=65.0, elbow=110.0, wrist=160.0)
        target = aim_tilt.measured(fit_pose)
        row = np.array([[65.0, 110.0, 160.0, 0.1, 0.1, target + 40.0, 1.0],
                        [65.0, 110.0, 140.0, 0.1, 0.1, target, 1.0]])
        got = self.t.aim(row, 0.0, target)
        self.assertEqual(got["wrist"], 160.0)
        self.assertAlmostEqual(got["elevation"], target)

    def test_outside_the_box_it_aims_and_reports_by_the_table(self):
        row = np.array([[120.0, 60.0, 90.0, 0.1, 0.1, -5.0, 1.0],
                        [120.0, 60.0, 60.0, 0.1, 0.1, -35.0, 1.0]])
        got = self.t.aim(row, 0.0, -30.0)
        self.assertEqual((got["wrist"], got["elevation"]), (60.0, -35.0))

    def test_it_never_picks_a_row_the_twin_called_unsafe(self):
        fit_pose = at(shoulder=65.0, elbow=110.0, wrist=160.0)
        target = aim_tilt.measured(fit_pose)
        rows = np.array([[65.0, 110.0, 160.0, 0.0, 0.0, 0.0, 0.0],
                         [65.0, 110.0, 140.0, 0.1, 0.1, 0.0, 1.0]])
        self.assertEqual(self.t.aim(rows, 0.0, target)["wrist"], 140.0)

    def test_every_aim_lands_on_a_pose_the_twin_passes(self):
        for elevation in (-60, -30, -10, 0, 10, 30, 60):
            pose = self.t.aim(self.table, 0.0, float(elevation), near=self.t.reference)
            pose.pop("elevation")
            self.assertTrue(self.t.check(pose)["ok"], elevation)

    def test_the_same_rows_are_on_offer_as_before(self):
        """Measured or not, only the choice among safe rows differs."""
        allowed = {tuple(r[:3]) for r in self.table
                   if r[6] > 0.5 and abs(r[5]) <= 90.0}
        for elevation in range(-80, 81, 10):
            got = self.t.aim(self.table, 0.0, float(elevation))
            self.assertIn((got["shoulder"], got["elbow"], got["wrist"]), allowed)


if __name__ == "__main__":
    unittest.main()

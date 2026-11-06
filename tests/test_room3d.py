"""The room's 3D model: geometry and bookkeeping (perception/room3d.py)."""
import unittest

import numpy as np

from avi_bot.perception import room3d as R


class Geometry(unittest.TestCase):
    def test_a_wall_straight_ahead_lands_where_it_is(self):
        depth = np.full((72, 128), 2.0)
        pts, _ = R.backproject(depth, (0.1, 0.0, 0.3), 0.0, 0.0, 100.0)
        self.assertTrue(np.allclose(pts[:, 0], 2.1, atol=1e-6))       # 2 m ahead of the lens
        self.assertAlmostEqual(float(np.median(pts[:, 2])), 0.3, places=1)

    def test_turned_right_it_lands_to_the_right(self):
        depth = np.full((72, 128), 2.0)
        x, y, z = R.point_at(depth, (0, 0, 0), 90.0, 0.0, 100.0, (54, 26, 74, 46))
        self.assertAlmostEqual(y, -2.0, places=2)                       # right is -y
        self.assertAlmostEqual(x, 0.0, places=2)

    def test_looking_down_it_lands_below(self):
        depth = np.full((72, 128), 1.0)
        x, y, z = R.point_at(depth, (0, 0, 1.0), 0.0, -90.0, 100.0, (54, 26, 74, 46))
        self.assertAlmostEqual(z, 0.0, places=2)

    def test_impossible_depths_are_skipped(self):
        depth = np.full((72, 128), 50.0)
        pts, _ = R.backproject(depth, (0, 0, 0), 0.0, 0.0, 100.0)
        self.assertEqual(len(pts), 0)

    def test_points_are_kept_in_cells(self):
        v = R.Voxels(0.05)
        v.add(np.array([[0.01, 0.01, 0.01], [0.02, 0.02, 0.02], [1.0, 1.0, 1.0]]),
              np.array([[0, 0, 0], [100, 100, 100], [255, 0, 0]], np.uint8))
        pts, cols = v.arrays()
        self.assertEqual(len(pts), 2)


class WhatsWhere(unittest.TestCase):
    def test_the_models_boxes(self):
        text = 'Here: [{"label": "Bed", "bbox_2d": [0, 500, 500, 1000]}, {"label": "x"}]'
        got = R.parse_boxes(text, 1280, 720)
        self.assertEqual(got, [{"label": "bed", "box": (0.0, 360.0, 640.0, 720.0)}])

    def test_a_list_cut_off_keeps_what_came_whole(self):
        text = '[{"label": "bed", "bbox_2d": [0, 0, 10, 10]}, {"label": "gui'
        self.assertEqual([b["label"] for b in R.parse_boxes(text, 100, 100)], ["bed"])

    def test_same_thing_nearby_is_one_thing(self):
        t = R.Things(clock=lambda: 1.0)
        t.seen("bed", [2.0, 1.0, 0.4], {"base_yaw": 100})
        t.seen("my bed", [2.1, 1.0, 0.4], {"base_yaw": 101})
        self.assertEqual(len(t.rows), 1)
        self.assertEqual(t.find("bed")["n"], 2)

    def test_things_move(self):
        # His things move: what a full scan didn't see again is gone from there,
        # and the newest place it was seen is where it is.
        t = R.Things()
        t.seen("guitar", [1.0, 0.0, 0.5], {}, now=10.0)
        t.seen("guitar", [0.0, 2.0, 0.5], {}, now=20.0)          # somewhere else now
        t.finish_scan(started=15.0)
        self.assertEqual(t.find("guitar")["where"], [0.0, 2.0, 0.5])
        self.assertEqual([r["gone"] for r in t.rows], [True, False])
        self.assertEqual(len(t.words()), 1)

    def test_the_scan_sweeps_back_and_forth(self):
        stops = R.plan((20.0, 160.0), [80.0, 100.0], 46.0)
        row1 = [y for y, w in stops if w == 80.0]
        row2 = [y for y, w in stops if w == 100.0]
        self.assertEqual(row1, sorted(row1))
        self.assertEqual(row2, sorted(row2, reverse=True))
        self.assertEqual((row1[0], row1[-1]), (20.0, 160.0))


if __name__ == "__main__":
    unittest.main()

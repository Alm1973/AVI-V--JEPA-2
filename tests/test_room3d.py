"""The room's 3D model: geometry and bookkeeping (perception/room3d.py)."""
import math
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
        pts, cols = v.arrays(min_count=1)
        self.assertEqual(len(pts), 2)

    def test_a_lone_point_is_noise(self):
        v = R.Voxels(0.05)
        v.add(np.array([[0.01, 0.01, 0.01]] * 5 + [[0.5, 0.5, 0.5]] * 5 + [[3.0, 3.0, 3.0]]),
              np.zeros((11, 3), np.uint8))
        self.assertEqual(len(v.arrays()[0]), 2)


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

    def test_once_isnt_enough_to_be_sure(self):
        t = R.Things()
        t.seen("chair", [1.0, 0.0, 0.0], {}, now=1.0)
        t.seen("bed", [3.0, 0.0, 0.0], {}, now=1.0)
        t.seen("bed", [3.1, 0.0, 0.0], {}, now=2.0)
        self.assertEqual([r["label"] for r in t.sure()], ["bed"])
        self.assertEqual(t.find("chair")["label"], "chair")     # still findable as a guess

    def test_vague_labels_are_dropped(self):
        text = '[{"label": "object", "bbox_2d": [0,0,9,9]}, {"label": "lamp", "bbox_2d": [0,0,9,9]}]'
        self.assertEqual([b["label"] for b in R.parse_boxes(text, 100, 100)], ["lamp"])

    def test_things_move(self):
        # His things move: what a full scan didn't see again is gone from there,
        # and the newest place it was seen is where it is.
        t = R.Things()
        t.seen("guitar", [1.0, 0.0, 0.5], {}, now=10.0)
        t.seen("guitar", [0.0, 2.0, 0.5], {}, now=20.0)          # somewhere else now
        t.seen("guitar", [0.0, 2.05, 0.5], {}, now=21.0)
        t.finish_scan(started=15.0)
        self.assertEqual(t.find("guitar")["where"][1], 2.025)
        self.assertEqual([r["gone"] for r in t.rows], [True, False])
        self.assertEqual(len(t.words()), 1)

    def test_the_scan_sweeps_back_and_forth(self):
        stops = R.plan((20.0, 160.0), [80.0, 100.0], 46.0)
        row1 = [y for y, w in stops if w == 80.0]
        row2 = [y for y, w in stops if w == 100.0]
        self.assertEqual(row1, sorted(row1))
        self.assertEqual(row2, sorted(row2, reverse=True))
        self.assertEqual((row1[0], row1[-1]), (20.0, 160.0))



def render(lens, az, el, focal, w=80, h=45, room=((-1.0, 4.0), (-2.5, 2.5), (-0.8, 1.7))):
    """Depth (forward metres) of a box-shaped room with a table in it, seen from lens."""
    uu, vv = np.meshgrid(np.arange(w) + 0.5, np.arange(h) + 0.5)
    d = R.rays(az, el, focal, w, h, uu.ravel(), vv.ravel())
    c = np.asarray(lens, float)
    t = np.full(len(d), np.inf)
    for axis, (lo, hi) in enumerate(room):
        with np.errstate(divide="ignore", invalid="ignore"):
            tt = np.where(d[:, axis] > 0, (hi - c[axis]) / d[:, axis], (lo - c[axis]) / d[:, axis])
        t = np.minimum(t, np.where(tt > 0, tt, np.inf))
    # a table top at z=-0.05 over x 1.5..2.5, y -1..0
    with np.errstate(divide="ignore", invalid="ignore"):
        tz = (-0.05 - c[2]) / d[:, 2]
    px, py = c[0] + tz * d[:, 0], c[1] + tz * d[:, 1]
    on = (tz > 0) & (px > 1.5) & (px < 2.5) & (py > -1.0) & (py < 0.0)
    t = np.where(on & (tz < t), tz, t)
    return t.reshape(h, w)


class SelfCalibration(unittest.TestCase):
    """The scan finds the camera's real tilt from the room itself (the body model's was
    off by 10-15 degrees, 2026-11-06), and each picture's depth scale."""

    def views(self, tilt_error, scales=None):
        out, k = [], 0
        for el in (-35.0, -10.0, 15.0):
            for az in (-60.0, -30.0, 0.0, 30.0, 60.0):
                lens = (0.05 * math.cos(math.radians(az)), -0.05 * math.sin(math.radians(az)), 0.3)
                depth = render(lens, az, el, 70.0)
                if scales is not None:
                    depth = depth * scales[k]
                out.append(R.View(depth, lens, az, el - tilt_error, 70.0, (80, 45)))
                k += 1
        return out

    def test_it_finds_a_wrong_tilt(self):
        c = R.calibrate(self.views(12.0), hfov_deg=60.0)
        self.assertAlmostEqual(c["elevation_offset"], 12.0, delta=1.0)
        self.assertAlmostEqual(c["yaw_gain"], 1.0, delta=0.05)
        self.assertLess(c["mismatch_after"], c["mismatch_before"])

    def test_a_right_tilt_stays_right(self):
        c = R.calibrate(self.views(0.0), hfov_deg=60.0)
        self.assertAlmostEqual(c["elevation_offset"], 0.0, delta=1.0)

    def test_and_each_pictures_depth_scale(self):
        rng = np.random.default_rng(1)
        true = rng.uniform(0.88, 1.12, 15)
        c = R.calibrate(self.views(0.0, true), hfov_deg=60.0)
        fixed = np.array(c["scales"]) * true          # should be the same for every picture
        self.assertLess(float(np.std(np.log(fixed))), 0.03)
        self.assertLess(c["mismatch_after"], c["mismatch_before"])


class HeightsThatDisagree(unittest.TestCase):
    def test_a_second_height_the_body_model_has_wrong_is_noticed(self):
        views = TwoHeights().views((10.0, 4.0), 1.0)
        for v in views:
            if v.group == 1:                 # its camera really points 8 degrees off
                v.azimuth += 8.0
        c = R.calibrate(views, hfov_deg=60.0)
        self.assertFalse(R.heights_agree(c))

    def test_the_metric_scale_stays_put_when_it_cant_be_seen(self):
        views = SelfCalibration().views(0.0)
        for k, v in enumerate(views):
            v.group = k % 2                  # two "heights" at the same place
        self.assertEqual(R.calibrate(views, hfov_deg=60.0)["metric"], 1.0)


class TwoHeights(unittest.TestCase):
    """From two lens positions the depth model's metres can be checked: only the true
    scale makes the two heights' views agree."""

    def views(self, tilt_errors, depth_scale):
        out = []
        for group, (lens_z, lens_x, els) in enumerate(((0.25, -0.05, (-35.0, -10.0, 15.0)),
                                                       (0.40, 0.10, (-30.0, -5.0, 20.0)))):
            for el in els:
                for az in (-60.0, -30.0, 0.0, 30.0, 60.0):
                    lens = (lens_x * math.cos(math.radians(az)),
                            -lens_x * math.sin(math.radians(az)), lens_z)
                    depth = render(lens, az, el, 70.0) * depth_scale
                    out.append(R.View(depth, lens, az, el - tilt_errors[group], 70.0, (80, 45),
                                      group=group))
        return out

    def test_each_shapes_tilt_and_the_true_metres(self):
        c = R.calibrate(self.views((15.0, 6.0), 1.2), hfov_deg=60.0)
        self.assertAlmostEqual(c["group_offsets"][0], 15.0, delta=1.0)
        self.assertAlmostEqual(c["group_offsets"][1], 6.0, delta=1.0)
        self.assertAlmostEqual(float(np.mean(c["scales"])) * 1.2, 1.0, delta=0.06)


@unittest.skipUnless(__import__("importlib.util").util.find_spec("skimage"), "needs scikit-image")
class Surfaces(unittest.TestCase):
    def test_the_rooms_walls_come_out_where_they_are(self):
        views = SelfCalibration().views(0.0)
        t = R.TSDF((-1.2, -2.7, -1.0), (4.2, 2.7, 1.9), voxel=0.08, trunc=0.24)
        for v in views:
            t.integrate(v)
        verts, faces, cols = t.mesh(min_weight=1.0)
        self.assertGreater(len(faces), 200)
        # every surface vertex is near a wall, the floor, the ceiling or the table
        x, y, z = verts[:, 0], verts[:, 1], verts[:, 2]
        near = (np.minimum.reduce([abs(x + 1), abs(x - 4), abs(y + 2.5), abs(y - 2.5),
                                   abs(z + 0.8), abs(z - 1.7), abs(z + 0.05)]) < 0.2)
        self.assertGreater(near.mean(), 0.9)

    def test_it_survives_a_save(self):
        import os
        import tempfile
        t = R.TSDF((0, 0, 0), (1, 1, 1), voxel=0.25)
        p = os.path.join(tempfile.mkdtemp(), "t.npz")
        t.save(p)
        self.assertEqual(R.TSDF.load(p).shape, t.shape)


class OffTheFloor(unittest.TestCase):
    def test_a_closets_floor_isnt_the_closet(self):
        # Looking down at a closet 2 m away, the bottom of its box shows the floor in
        # front of it, which is nearer. It put four big things on the ground (2026-11-06).
        lens, focal, w, h = (0.0, 0.0, 0.3), 70.0, 80, 45
        room = ((-1.0, 2.0), (-2.5, 2.5), (-0.8, 1.7))        # the closet is the x=2 wall
        depth = render(lens, 0.0, -20.0, focal, w, h, room)
        pts = R.box_points(depth, lens, 0.0, -20.0, focal, (20, 0, 60, 44), step=1,
                           floor_z=-0.8)
        self.assertGreater(len(pts), 20)
        self.assertTrue(np.all(pts[:, 2] > -0.8 + R.FLOOR_GAP_M))
        self.assertAlmostEqual(float(np.median(pts[:, 0])), 2.0, delta=0.05)

    def test_the_floor_is_found(self):
        rng = np.random.default_rng(0)
        floor = np.c_[rng.uniform(0, 4, (3000, 2)), np.full(3000, -0.41)]
        walls = np.c_[rng.uniform(0, 4, (3000, 2)), rng.uniform(-0.4, 2.5, 3000)]
        self.assertAlmostEqual(R.floor_height(np.r_[floor, walls]), -0.41, places=2)


class Shapes(unittest.TestCase):
    def test_a_box_of_points_gives_its_box(self):
        rng = np.random.default_rng(0)
        p = rng.uniform([1.0, -0.5, 0.0], [3.0, 0.5, 0.6], (2000, 3))
        s = R.shape_of(p)
        self.assertAlmostEqual(s["centre"][0], 2.0, delta=0.1)
        self.assertAlmostEqual(max(s["size"][:2]), 2.0 * 0.9, delta=0.2)
        self.assertAlmostEqual(s["size"][2], 0.6 * 0.9, delta=0.1)

    def test_a_thing_missed_twice_where_it_was_has_moved(self):
        t = R.Things()
        t.seen("guitar", [1.0, 0.0, 0.5], {}, now=1.0)
        t.seen("bed", [3.0, 0.0, 0.2], {}, now=1.0)
        everywhere = lambda where: True
        t.looked(everywhere, ["bed"], now=2.0)
        self.assertFalse(t.rows[0]["gone"])
        t.looked(everywhere, ["bed"], now=3.0)
        self.assertTrue(t.rows[0]["gone"])
        self.assertFalse(t.rows[1]["gone"])


if __name__ == "__main__":
    unittest.main()


class PhotosForHim(unittest.TestCase):
    """The photos he exports for another 3D tool: repeats and dark ones left out."""

    def test_repeats_and_dark_photos_are_left_out(self):
        rng = np.random.default_rng(3)
        a = rng.uniform(40, 220, (36, 64))
        b = rng.uniform(40, 220, (36, 64))
        near_a = a + rng.normal(0, 2, a.shape)          # the same view, a little noise
        dark = np.full((36, 64), 8.0)
        self.assertEqual(R.distinct_photos([a, near_a, None, dark, b, a]), [0, 4])


class ScanOverlap(unittest.TestCase):
    """His ask: every camera pass overlaps the last by 70-80%."""

    def test_rows_and_stops_overlap_by_sixty_percent(self):
        import ast
        from pathlib import Path
        src = Path(__file__).resolve().parents[1] / "avi_bot" / "dashboard" / "server.py"
        values = {}
        for node in ast.parse(src.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and \
                    node.targets[0].id in ("ROOM_WRIST_ROWS", "ROOM_STEP_FRACTION", "ROOM_FOCAL_PX",
                                           "ROOM_CLOSE_ROWS"):
                values[node.targets[0].id] = ast.literal_eval(node.value)
        rows = values["ROOM_WRIST_ROWS"]
        close = values["ROOM_CLOSE_ROWS"]
        tall = 2 * math.degrees(math.atan(360.0 / values["ROOM_FOCAL_PX"]))
        for line in (rows, close):
            for a, b in zip(line, line[1:]):
                self.assertGreaterEqual(1 - (b - a) / tall, 0.7)
        self.assertGreaterEqual(1 - values["ROOM_STEP_FRACTION"], 0.7)


class NearAgainstFar(unittest.TestCase):
    """Each picture's depth bent near against far, differently per picture, smeared what
    was close to it (2026-11-06). The correction is found from where views disagree."""

    def views(self, bends):
        out, k = [], 0
        for el in (-35.0, -10.0, 15.0):
            for az in (-60.0, -30.0, 0.0, 30.0, 60.0):
                lens = (0.05 * math.cos(math.radians(az)), -0.05 * math.sin(math.radians(az)), 0.3)
                depth = R.bend(render(lens, az, el, 70.0, room=((-1.0, 3.0), (-1.5, 1.5), (-0.6, 1.7))),
                               bends[k] if bends is not None else None)
                out.append(R.View(depth, lens, az, el, 70.0, (80, 45)))
                k += 1
        return out

    def test_a_bent_scan_is_straightened_and_the_far_knot_stays(self):
        rng = np.random.default_rng(5)
        true = np.c_[rng.uniform(-0.2, 0.2, 15), rng.uniform(-0.12, 0.12, 15), np.zeros(15)]
        true[:, :2] -= true[:, :2].mean(0)
        views = self.views(true)
        pairs = R._pairs(views, 60.0)
        before = R.mismatch(views, pairs)
        c = R.depth_bends(views, 60.0)
        fixed = [R.bent_view(v, 1.0, ci) for v, ci in zip(views, c)]
        after = R.mismatch(fixed, pairs)
        self.assertLess(after, before * 0.6)
        self.assertTrue(np.all(c[:, -1] == 0))
        self.assertGreater(np.corrcoef(c[:, 1], -true[:, 1])[0, 1], 0.7)

    def test_a_straight_scan_is_left_alone(self):
        c = R.depth_bends(self.views(None), 60.0)
        self.assertLess(np.abs(c).max(), 0.03)

    def test_bend_is_flat_beyond_the_knots_and_none_is_no_change(self):
        d = np.array([[0.2, 0.5, 1.5, 4.0, 8.0]])
        self.assertTrue(np.array_equal(R.bend(d, None), d))
        b = R.bend(d, [0.1, 0.0, 0.0])
        np.testing.assert_allclose(b[0, :2], d[0, :2] * math.exp(0.1), rtol=1e-6)
        np.testing.assert_allclose(b[0, 2:], d[0, 2:], rtol=1e-6)


class RoomPlanes(unittest.TestCase):
    """Walls, floor and ceiling as planes, their holes filled (torn walls, 2026-11-06)."""

    def box_points(self, hole=True):
        rng = np.random.default_rng(2)
        pts = []
        for axis, value in ((0, -1.0), (0, 4.0), (1, -2.5), (1, 2.5), (2, -0.8), (2, 1.7)):
            q = rng.uniform([-1, -2.5, -0.8], [4, 2.5, 1.7], (6000, 3))
            q[:, axis] = value + rng.normal(0, 0.03, len(q))
            if hole and axis == 0 and value == 4.0:      # a 1 m hole in the far wall
                q = q[~((np.abs(q[:, 1]) < 0.5) & (np.abs(q[:, 2] - 0.4) < 0.5))]
            pts.append(q)
        table = rng.uniform([1.5, -1.0, -0.05], [2.5, 0.0, -0.05], (3000, 3))
        return np.concatenate(pts + [table])

    def test_walls_and_ceiling_are_found_and_no_floor_is_filled(self):
        planes = R.room_planes(self.box_points(), floor_z=-0.8, origin=(0, 0, 0.3))
        kinds = sorted(p["kind"] for p in planes)
        self.assertEqual(kinds, ["ceiling", "wall", "wall", "wall", "wall"])
        ceiling = [p for p in planes if p["kind"] == "ceiling"][0]
        self.assertAlmostEqual(ceiling["d"], 1.7, delta=0.05)

    def test_a_hole_in_a_wall_is_filled(self):
        planes = R.room_planes(self.box_points(), floor_z=-0.8, origin=(0, 0, 0.3))
        far = [p for p in planes if p["kind"] == "wall" and p["normal"][0] < -0.9][0]
        self.assertTrue(R.plane_covers(far, [[4.0, 0.0, 0.4]])[0])
        self.assertFalse(R.plane_covers(far, [[4.0, 6.0, 0.4]])[0])

    def test_inside_the_room(self):
        planes = R.room_planes(self.box_points(), floor_z=-0.8, origin=(0, 0, 0.3))
        self.assertEqual(list(R.inside_room(planes, [[1, 0, 0], [6, 0, 0]])), [True, False])


class TidyThings(unittest.TestCase):
    def test_one_bed_seen_at_both_ends_is_one_bed_and_a_misread_goes(self):
        t = R.Things()
        rng = np.random.default_rng(0)
        bed = rng.uniform([1, 1, -0.5], [3, 2.4, -0.1], (300, 3))
        for _ in range(3):
            t.seen("bed", [1.4, 1.7, -0.3], {}, points=bed[bed[:, 0] < 2])
            t.seen("bed", [2.6, 1.7, -0.3], {}, points=bed[bed[:, 0] >= 2])
        t.seen("doothbrush", [0.5, 0.2, 0.0], {})
        t.seen("doothbrush", [0.5, 0.2, 0.0], {})
        t.tidy(min_n=3)
        self.assertEqual([r["label"] for r in t.rows], ["bed"])
        self.assertEqual(t.rows[0]["n"], 6)


class SmoothAndTruncation(unittest.TestCase):
    def test_smoothing_keeps_a_flat_sheet_flat(self):
        xs, ys = np.meshgrid(np.arange(5.0), np.arange(5.0))
        v = np.c_[xs.ravel(), ys.ravel(), np.zeros(25)]
        f = np.array([[r * 5 + c, r * 5 + c + 1, (r + 1) * 5 + c] for r in range(4) for c in range(4)])
        out = R.smooth(v, f)
        self.assertTrue(np.allclose(out[:, 2], 0.0))

    def test_a_far_look_counts_for_less_than_a_near_one(self):
        t = R.TSDF([-1, -1, -1], [5, 1, 1], voxel=0.1)
        self.assertAlmostEqual(t.trunc / max(t.trunc, t.fraction * 4.0), 0.375, places=3)


class BigThings(unittest.TestCase):
    def test_one_closet_seen_low_and_high_is_one_but_two_doors_stay_two(self):
        t = R.Things()
        for _ in range(3):
            t.seen("closet", [2.03, 3.5, 0.96], {})
            t.seen("closet", [2.55, 3.78, 2.33], {})
            t.seen("door", [1.08, -1.41, 1.21], {})
            t.seen("door", [4.74, 1.15, 2.2], {})
        t.tidy(min_n=3)
        self.assertEqual(sorted(r["label"] for r in t.rows), ["closet", "door", "door"])


class SurfacesFromDots(unittest.TestCase):
    """He liked the dots, not the fused surfaces: the surfaces are drawn around the dots."""

    def test_a_sheet_of_dots_becomes_a_surface_on_it_and_lone_dots_vanish(self):
        rng = np.random.default_rng(1)
        ys, zs = np.meshgrid(np.arange(-1, 1, 0.03), np.arange(0, 1.5, 0.03))
        sheet = np.c_[np.full(ys.size, 2.0), ys.ravel(), zs.ravel()]
        sheet = sheet[rng.random(len(sheet)) > 0.15]           # gaps between some dots
        lone = rng.uniform([0, -1, 0], [1.5, 1, 1.5], (40, 3))
        pts = np.concatenate([sheet, lone])
        cols = np.concatenate([np.tile([200, 50, 50], (len(sheet), 1)), np.tile([0, 0, 255], (40, 1))])
        v, f, c = R.mesh_from_dots(pts, cols)
        self.assertGreater(len(f), 500)
        self.assertLess(np.abs(v[:, 0] - 2.0).max(), 0.15)    # all of it on the sheet
        self.assertTrue(np.all(np.abs(c.astype(int) - [200, 50, 50]).max(axis=1) < 40))

    def test_too_few_dots_is_none(self):
        self.assertIsNone(R.mesh_from_dots(np.zeros((10, 3)), np.zeros((10, 3))))


class CombinedScans(unittest.TestCase):
    """Every scan's dots together, each lined up by shape first (calibrations differ)."""

    def room(self, seed):
        rng = np.random.default_rng(seed)
        out = []
        for axis, value in ((0, -1.0), (0, 4.0), (1, -2.5), (1, 2.5), (2, -0.8), (2, 1.7)):
            q = rng.uniform([-1, -2.5, -0.8], [4, 2.5, 1.7], (3000, 3))
            q[:, axis] = value
            out.append(q)
        box = rng.uniform([1.5, -1.0, -0.8], [2.5, 0.0, 0.0], (2000, 3))
        return np.concatenate(out + [box])

    def test_a_turned_scan_is_lined_up_and_kept_and_a_wrong_one_left_out(self):
        a = self.room(1)
        th = math.radians(3.0)
        rz = np.array([[math.cos(th), -math.sin(th), 0], [math.sin(th), math.cos(th), 0], [0, 0, 1]])
        b = self.room(2) @ rz.T + [0.05, -0.04, 0.02]
        junk = np.random.default_rng(3).uniform(-10, 10, (5000, 3))
        cols = lambda p: np.full((len(p), 3), 128, np.uint8)
        p, c, report = R.merge_dots([("new", a, cols(a)), ("old", b, cols(b)), ("junk", junk, cols(junk))])
        how = {n: (h, before, after) for n, h, before, after in report}
        self.assertEqual(how["old"][0], "kept")
        # Gaps are to 6 cm cell middles, so even a perfect fit reads about 3-4 cm.
        _, _, _, perfect = R.align(self.room(2), a, iters=0)
        self.assertLess(how["old"][2], perfect * 1.15)
        self.assertGreater(how["old"][1], how["old"][2])
        self.assertEqual(how["junk"][0], "left out")
        self.assertEqual(len(c), len(p))

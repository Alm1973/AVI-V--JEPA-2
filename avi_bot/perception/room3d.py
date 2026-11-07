"""A 3D model of the room, built by V itself (he asked, 2026-11-06: tracking things was
terrible, and he wanted a day of it learning everything in the room).

V turns through the whole room. At each stop it has a picture, the camera's exact place
and direction from its own 3D body model (motion/body.py), a metric depth map from a
small depth model, and the vision model's list of what's there with boxes. Each pixel's
depth along its ray is a point in the room; points go into 5 cm voxels with their
colour. Each box's middle, at its depth, is where that thing is.

Things in his room move, so a scan is a fresh picture, not an addition: every place
seen again is replaced, each thing keeps when it was last seen, and a thing missing
from a place a new scan looked at is marked gone from there.

This file is the geometry and the bookkeeping, with no camera, model or servo in it.
Frames never leave the robot; neither does this model, which is a picture of his room.
"""
import json
import math
import re
import time

import numpy as np

VOXEL_M = 0.03
GRID = (160, 90)              # depth samples across and down each picture
EDGE_RATIO = 0.06             # depth changing faster than this across a sample: an edge
DE_RANGE = (-30.0, 30.0)      # how far off the body model's tilt may be, degrees
SCALE_LIMIT = (0.75, 1.33)    # how far one picture's depth scale may be from the rest
METRIC_RANGE = (0.7, 1.4)     # how far the depth model's metres may be from true ones
METRIC_GAIN_NEEDED = 0.15     # a metric scale must cut the cross-height mismatch this much
HEIGHTS_AGREE = 1.5           # cross-height mismatch this many times within-height is fine
TSDF_VOXEL_M = 0.04           # surface detail
TSDF_TRUNC_M = 0.12           # how far from a surface a voxel still counts as near it
TSDF_MAX_W = 20.0             # a voxel's memory: new looks can still move it
# Views still disagree by about 10% of the distance, 30-40 cm at a far wall, and a 12 cm
# truncation left those walls torn with holes (2026-11-06). Past 1.5 m it grows with
# distance; a far look also counts for less than a near one.
TSDF_TRUNC_FRACTION = 0.08
MESH_MIN_WEIGHT = 1.0         # one near look, or about three far ones
# The space around V, in finer detail: 4 cm voxels made the desk a smear.
NEAR_R_M = 1.1
NEAR_Z_M = (-0.35, 0.7)
NEAR_VOXEL_M = 0.02
NEAR_TRUNC_M = 0.05           # near views still disagree by 5-6 cm: tighter tore the desk
# The room's own planes: walls, floor and ceiling, fitted and filled where views left
# holes. Only planes with (almost) all of the room on one side: a closet's front isn't.
PLANE_FIT_M = 0.12
PLANE_MIN_SHARE = 0.03
PLANE_MAX = 8
PLANE_OUTSIDE = 0.05          # at most this share of the room may be behind a boundary,
PLANE_BEHIND_M = 0.4          # counting only what's this far behind: walls are 30 cm fuzzy
PLANE_CELL_M = 0.10
PLANE_HOLE_M2 = 2.0           # holes up to this size are filled
PLANE_BAND_M = 0.15
SMOOTH_ROUNDS = 4
MAX_DEPTH_M = 6.0             # past this a small room has no walls: noise
KEEP_SIGHTINGS = 6            # a place is the average of this many recent sightings
SHAPE_POINTS = 600            # points kept for a thing's shape
MISSES_GONE = 2               # looked at its place this often without it: it moved
FLOOR_GAP_M = 0.08            # points this close above the floor are the floor
NEAR_BAND = (0.8, 1.25)       # a thing's depths, around those in its box's middle
SURE_SIGHTINGS = 2            # seen this often before it's a thing in the room
VAGUE = re.compile(r"^(object|objects|item|items|thing|things|furniture|piece of furniture|"
                   r"stuff|unknown|something|structure|surface)$")
SAME_THING_M = 1.0            # the same label this close: the same thing (a bed is 2 m long)
# How far apart two sightings of one big thing can be: a shape only covers the side V
# saw, so one bed came out as two 1.1 m apart and one closet as two 1.5 m apart.
BIG_THINGS_M = {"bed": 2.2, "couch": 2.2, "sofa": 2.2, "closet": 1.8, "wardrobe": 1.8,
                "cabinet": 1.4, "dresser": 1.4, "desk": 1.6, "shelf": 1.4, "bookshelf": 1.4,
                "door": 1.2}
WORDS = re.compile(r"[a-z]+")


# --- where the camera looks ---------------------------------------------------
def basis(azimuth_deg, elevation_deg):
    """Forward, right and up unit vectors of the camera, in the body model's frame
    (x ahead at base centre, y to the robot's left, z up; +azimuth to the right)."""
    a, e = math.radians(azimuth_deg), math.radians(elevation_deg)
    f = np.array([math.cos(e) * math.cos(a), -math.cos(e) * math.sin(a), math.sin(e)])
    r = np.array([-math.sin(a), -math.cos(a), 0.0])
    u = np.cross(r, f)
    return f, r, u


def rays(azimuth_deg, elevation_deg, focal_px, width, height, us, vs):
    """Unnormalised ray directions with forward component 1, for pixels (us, vs):
    scaled by a z-depth they land on the point."""
    f, r, u = basis(azimuth_deg, elevation_deg)
    xn = (np.asarray(us, float) - width / 2.0) / focal_px
    yn = -(np.asarray(vs, float) - height / 2.0) / focal_px
    return f[None, :] + xn[:, None] * r[None, :] + yn[:, None] * u[None, :]


def backproject(depth, lens, azimuth_deg, elevation_deg, focal_px, image=None,
                grid=GRID):
    """Points (N, 3) and colours (N, 3) from a depth map (metres, H x W) seen from
    `lens` looking along (azimuth, elevation). `image` is the picture (H x W x 3, BGR)
    for colour. Samples a grid, skipping depths that can't be right."""
    depth = np.asarray(depth, float)
    h, w = depth.shape[:2]
    us = np.linspace(0, w - 1, grid[0])
    vs = np.linspace(0, h - 1, grid[1])
    uu, vv = np.meshgrid(us, vs)
    uu, vv = uu.ravel(), vv.ravel()
    z = depth[vv.astype(int), uu.astype(int)]
    ok = np.isfinite(z) & (z > 0.15) & (z < MAX_DEPTH_M)
    pts = np.asarray(lens, float)[None, :] + z[ok, None] * rays(
        azimuth_deg, elevation_deg, focal_px, w, h, uu[ok], vv[ok])
    if image is None:
        cols = np.full((len(pts), 3), 180, np.uint8)
    else:
        img = np.asarray(image)
        ih, iw = img.shape[:2]
        px = (uu[ok] * (iw - 1) / max(1, w - 1)).astype(int)
        py = (vv[ok] * (ih - 1) / max(1, h - 1)).astype(int)
        cols = img[py, px][:, ::-1].astype(np.uint8)          # BGR -> RGB
    return pts, cols


def point_at(depth, lens, azimuth_deg, elevation_deg, focal_px, box):
    """Where a thing is: its box's middle, at the median depth of the box's inner half."""
    depth = np.asarray(depth, float)
    h, w = depth.shape[:2]
    x1, y1, x2, y2 = box
    cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    qx, qy = (x2 - x1) / 4.0, (y2 - y1) / 4.0
    sub = depth[int(max(0, cy - qy)):int(min(h, cy + qy + 1)),
                int(max(0, cx - qx)):int(min(w, cx + qx + 1))]
    sub = sub[np.isfinite(sub) & (sub > 0.15) & (sub < MAX_DEPTH_M)]
    if sub.size == 0:
        return None
    z = float(np.median(sub))
    p = np.asarray(lens, float) + z * rays(azimuth_deg, elevation_deg, focal_px, w, h,
                                           [cx], [cy])[0]
    return [round(float(v), 3) for v in p]


# --- the room's points ----------------------------------------------------------
class Voxels:
    """Points kept as cells: the mean position and colour of what fell in each. A cell
    only one sample ever landed in is dropped as noise, unless that would drop most."""

    def __init__(self, size=VOXEL_M):
        self.size = size
        self.parts = []

    def add(self, pts, cols):
        if len(pts):
            self.parts.append((np.asarray(pts, np.float64), np.asarray(cols, np.float64)))

    def arrays(self, min_count=2):
        if not self.parts:
            return np.zeros((0, 3), np.float32), np.zeros((0, 3), np.uint8)
        pts = np.concatenate([p for p, _ in self.parts])
        cols = np.concatenate([c for _, c in self.parts])
        keys = np.floor(pts / self.size).astype(np.int64)
        _, inv, counts = np.unique(keys, axis=0, return_inverse=True, return_counts=True)
        inv = inv.ravel()
        n = len(counts)
        sp, sc = np.zeros((n, 3)), np.zeros((n, 3))
        np.add.at(sp, inv, pts)
        np.add.at(sc, inv, cols)
        keep = counts >= min_count
        if keep.sum() < 0.4 * n:
            keep = np.ones(n, bool)
        mean_p = (sp / counts[:, None])[keep]
        mean_c = (sc / counts[:, None])[keep]
        return mean_p.astype(np.float32), np.clip(mean_c, 0, 255).astype(np.uint8)


# --- calibrating from the room itself -----------------------------------------------
def steady(depth):
    """Where depth is smooth: an edge between near and far gives points floating in
    the air between them ("flying pixels"), so those samples are dropped."""
    d = np.asarray(depth, float)
    gy, gx = np.gradient(d)
    return (np.hypot(gx, gy) / np.maximum(d, 0.1)) < EDGE_RATIO


class View:
    """One still stop of a scan: its depth (downsampled), where the lens was and where
    the body model says it looked, and the picture's size and focal length."""

    def __init__(self, depth, lens, azimuth, elevation, focal, size, base_yaw=None, group=0):
        self.group = group
        self.full_w, self.full_h = size
        self.depth = np.asarray(depth, float)
        h, w = self.depth.shape
        self.k = w / float(self.full_w)                     # downsample factor
        self.focal = focal * self.k
        self.lens = np.asarray(lens, float)
        self.azimuth, self.elevation = float(azimuth), float(elevation)
        self.base_yaw = base_yaw
        self.ok = (steady(self.depth) & np.isfinite(self.depth)
                   & (self.depth > 0.15) & (self.depth < MAX_DEPTH_M))
        vv, uu = np.nonzero(self.ok)
        self.uu, self.vv = uu, vv
        self.z = self.depth[vv, uu]

    def world(self, de=0.0, scale=1.0, az=None):
        az = self.azimuth if az is None else az
        h, w = self.depth.shape
        # A pixel's middle is half a pixel in from its corner.
        return self.lens[None, :] + (scale * self.z)[:, None] * rays(
            az, self.elevation + de, self.focal, w, h, self.uu + 0.5, self.vv + 0.5)

    def project(self, pts, de=0.0, az=None):
        """Pixels (u, v) and forward depth of world points in this view, and which land
        inside it."""
        az = self.azimuth if az is None else az
        f, r, u = basis(az, self.elevation + de)
        q = pts - self.lens[None, :]
        zf = q @ f
        h, w = self.depth.shape
        with np.errstate(divide="ignore", invalid="ignore"):
            pu = w / 2.0 + self.focal * (q @ r) / zf
            pv = h / 2.0 - self.focal * (q @ u) / zf
        inside = (zf > 0.15) & (pu >= 0.5) & (pu < w - 0.5) & (pv >= 0.5) & (pv < h - 0.5)
        return pu, pv, zf, inside

    def depth_at(self, pu, pv):
        """Depth between pixel middles, and whether all four around are good."""
        x, y = pu - 0.5, pv - 0.5
        x0, y0 = np.floor(x).astype(int), np.floor(y).astype(int)
        x0 = np.clip(x0, 0, self.depth.shape[1] - 2)
        y0 = np.clip(y0, 0, self.depth.shape[0] - 2)
        fx, fy = x - x0, y - y0
        d, ok = self.depth, self.ok
        val = (d[y0, x0] * (1 - fx) * (1 - fy) + d[y0, x0 + 1] * fx * (1 - fy)
               + d[y0 + 1, x0] * (1 - fx) * fy + d[y0 + 1, x0 + 1] * fx * fy)
        good = ok[y0, x0] & ok[y0, x0 + 1] & ok[y0 + 1, x0] & ok[y0 + 1, x0 + 1]
        return val, good


def _pairs(views, hfov_deg):
    """Views that overlap: looking within most of a picture's width of each other."""
    out = []
    for i, a in enumerate(views):
        fa = basis(a.azimuth, a.elevation)[0]
        for j, b in enumerate(views):
            if i == j:
                continue
            fb = basis(b.azimuth, b.elevation)[0]
            if math.degrees(math.acos(max(-1.0, min(1.0, float(fa @ fb))))) < 0.8 * hfov_deg:
                out.append((i, j))
    return out


def _de(de, view):
    """A tilt offset for this view: one number, or one per arm shape."""
    return de.get(view.group, 0.0) if isinstance(de, dict) else de


def mismatch(views, pairs, de=0.0, scales=None, yaw_gain=1.0, sample=1500, seed=0,
             metric=1.0):
    """How badly the views disagree: the median |log| ratio between where one view puts
    a surface and the depth another view saw at that same spot. 0 is perfect. `metric`
    scales every depth: from two lens positions, only the true metres agree."""
    rng = np.random.default_rng(seed)
    scales = [s_ * metric for s_ in (scales if scales is not None else [1.0] * len(views))]
    errs = []
    for i, j in pairs:
        a, b = views[i], views[j]
        dea, deb = _de(de, a), _de(de, b)
        if len(b.z) == 0:
            continue
        pick = rng.choice(len(b.z), size=min(sample, len(b.z)), replace=False)
        sub = View.__new__(View)
        sub.__dict__.update(b.__dict__)
        sub.uu, sub.vv, sub.z = b.uu[pick], b.vv[pick], b.z[pick]
        pts = sub.world(deb, scales[j], az=b.azimuth * yaw_gain)
        pu, pv, zf, inside = a.project(pts, dea, az=a.azimuth * yaw_gain)
        if inside.sum() < 30:
            continue
        val, good = a.depth_at(pu[inside], pv[inside])
        if good.sum() < 30:
            continue
        seen = scales[i] * val[good]
        errs.append(np.abs(np.log(zf[inside][good] / seen)))
    return float(np.median(np.concatenate(errs))) if errs else float("inf")


def depth_scales(views, pairs, de=0.0, yaw_gain=1.0, metric=1.0):
    """Each view's depth scale relative to the others (a depth model's scale wanders
    from picture to picture), solved over every overlapping pair, mean log 0. For a
    pair, b's points seen by a: log s_a - log s_b = median log(b's depth / a's depth)."""
    n = len(views)
    rows, rhs = [], []
    for i, j in pairs:
        a, b = views[i], views[j]
        pts = b.world(_de(de, b), metric, az=b.azimuth * yaw_gain)
        pu, pv, zf, inside = a.project(pts, _de(de, a), az=a.azimuth * yaw_gain)
        if inside.sum() < 50:
            continue
        val, good = a.depth_at(pu[inside], pv[inside])
        if good.sum() < 50:
            continue
        rows.append((i, j))
        rhs.append(float(np.median(np.log(zf[inside][good] / (metric * val[good])))))
    if not rows:
        return [1.0] * n
    A = np.zeros((len(rows) + 1, n))
    for k, (i, j) in enumerate(rows):
        A[k, i], A[k, j] = 1.0, -1.0
    A[-1, :] = 1.0                       # mean log scale 0: keep the model's own metres
    sol, *_ = np.linalg.lstsq(A, np.array(rhs + [0.0]), rcond=None)
    sol = np.clip(sol, math.log(SCALE_LIMIT[0]), math.log(SCALE_LIMIT[1]))
    return [math.exp(v) for v in sol]


def calibrate(views, hfov_deg, de_range=DE_RANGE):
    """The camera's real tilt (one per arm shape), the yaw gain, each view's depth
    scale and, with views from two arm shapes, the true metric scale: from where the
    overlapping views agree. Returns a dict with mismatch before and after. The body
    model's tilt was 20 degrees off on 2026-11-06."""
    pairs = _pairs(views, hfov_deg)
    groups = sorted({v.group for v in views})
    before = mismatch(views, pairs)
    out = {"elevation_offset": 0.0, "group_offsets": {g: 0.0 for g in groups}, "yaw_gain": 1.0,
           "metric": 1.0, "scales": [1.0] * len(views), "mismatch_before": before,
           "mismatch_after": before}
    if not pairs or not math.isfinite(before):
        return out
    de = {g: 0.0 for g in groups}
    for g in groups:                                    # each shape's tilt on its own
        inner = [(i, j) for i, j in pairs if views[i].group == g and views[j].group == g]
        use = inner or pairs
        de[g] = float(min(np.arange(de_range[0], de_range[1] + 0.01, 1.0),
                          key=lambda d: mismatch(views, use, {**de, g: d}, sample=500)))
    gain = float(min(np.arange(0.85, 1.151, 0.025),
                     key=lambda g_: mismatch(views, pairs, de, yaw_gain=g_, sample=500)))
    for g in groups:
        de[g] = float(min(np.arange(de[g] - 1.5, de[g] + 1.51, 0.25),
                          key=lambda d: mismatch(views, pairs, {**de, g: d},
                                                 yaw_gain=gain, sample=800)))
    metric = 1.0
    cross = [(i, j) for i, j in pairs if views[i].group != views[j].group]
    if len(groups) > 1 and cross:
        # Only between two lens positions does the scale show; between views from one
        # place every scale agrees equally. Kept only if it clearly helps and isn't
        # pinned at the edge of the range: on this arm, 12 cm apart, it was noise that
        # drifted to x1.40 and blew the room up (2026-11-06).
        at_one = mismatch(views, cross, de, yaw_gain=gain, sample=1500)
        found = float(min(np.arange(METRIC_RANGE[0], METRIC_RANGE[1] + 0.001, 0.02),
                          key=lambda m: mismatch(views, cross, de, yaw_gain=gain, sample=1500,
                                                 metric=m)))
        edge = min(found - METRIC_RANGE[0], METRIC_RANGE[1] - found) < 0.05
        if not edge and mismatch(views, cross, de, yaw_gain=gain, sample=1500,
                                 metric=found) < at_one * (1 - METRIC_GAIN_NEEDED):
            metric = found
    scales = depth_scales(views, pairs, de, gain, metric)
    after = mismatch(views, pairs, de, scales, gain, metric=metric)
    within = [(i, j) for i, j in pairs if views[i].group == views[j].group]
    out.update(elevation_offset=float(np.mean(list(de.values()))), group_offsets=de,
               yaw_gain=gain, metric=metric, scales=[sc * metric for sc in scales],
               mismatch_after=after,
               mismatch_within=mismatch(views, within, de, scales, gain, metric=metric),
               mismatch_cross=(mismatch(views, cross, de, scales, gain, metric=metric)
                               if cross else None))
    return out


# --- near against far ------------------------------------------------------------------
# A depth model doesn't only get each picture's scale wrong: it gets near against far wrong
# too, differently in each picture. Up close, views from two tilt rows disagreed by 39%
# about the same spot, against 10% for walls (2026-11-06, "anything close to AVI is
# deconstructed"). So each view gets a correction in log depth, bent at these knots and
# straight between them; the far knot stays put, so the walls he called good don't move.
BEND_KNOTS_M = (0.5, 1.5, 4.0)
BEND_SMOOTH = 0.1           # how alike a view's neighbouring knots must stay
BEND_BINS_M = (0, 0.6, 1.0, 1.5, 2.5, 4, 9)     # each distance band counts the same
BEND_LIMIT = 0.5            # at most x1.65 either way


def _hats(x, knots):
    """Weights of log depths x on the knots: linear between, flat beyond."""
    x = np.clip(np.asarray(x, float), knots[0], knots[-1])
    w = np.zeros((len(x), len(knots)))
    k = np.clip(np.searchsorted(knots, x) - 1, 0, len(knots) - 2)
    t = (x - knots[k]) / (knots[k + 1] - knots[k])
    w[np.arange(len(x)), k] = 1 - t
    w[np.arange(len(x)), k + 1] = t
    return w


def bend(depth, c, knots_m=BEND_KNOTS_M):
    """Depth with one view's correction applied (c: one log factor per knot)."""
    if c is None:
        return depth
    d = np.asarray(depth, float)
    ld = np.log(np.maximum(d, 1e-3))
    corr = _hats(ld.ravel(), np.log(knots_m)) @ np.asarray(c, float)
    return np.where(d > 0, np.exp(ld + corr.reshape(d.shape)), d).astype(np.asarray(depth).dtype)


def depth_bends(views, hfov_deg, de=0.0, yaw_gain=1.0, scales=None, sample=400, rounds=4,
                smooth=BEND_SMOOTH):
    """Each view's near-against-far correction, from where overlapping views disagree:
    an (n views, knots) array, the far knot 0. Every distance band weighs the same, so
    the many wall points don't drown out the desk. Each near knot averages 0 over the
    views: the depth model's own metres, on average."""
    n, knots = len(views), np.log(BEND_KNOTS_M)
    K = len(knots) - 1                                    # free knots: all but the far one
    out = np.zeros((n, len(knots)))
    scales = [1.0] * n if scales is None else scales
    rng = np.random.default_rng(0)
    I_, J_, xa_, xb_, y_ = [], [], [], [], []
    for i, j in _pairs(views, hfov_deg):
        a, b = views[i], views[j]
        if len(b.z) == 0:
            continue
        pick = rng.choice(len(b.z), size=min(sample, len(b.z)), replace=False)
        sub = View.__new__(View)
        sub.__dict__.update(b.__dict__)
        sub.uu, sub.vv, sub.z = b.uu[pick], b.vv[pick], b.z[pick]
        pts = sub.world(_de(de, b), scales[j], az=b.azimuth * yaw_gain)
        pu, pv, zf, inside = a.project(pts, _de(de, a), az=a.azimuth * yaw_gain)
        if inside.sum() < 30:
            continue
        val, good = a.depth_at(pu[inside], pv[inside])
        good &= val > 0
        if good.sum() < 30:
            continue
        xa = np.log(scales[i] * val[good])
        I_.append(np.full(len(xa), i)); J_.append(np.full(len(xa), j))
        xa_.append(xa); xb_.append(np.log(scales[j] * sub.z[inside][good]))
        y_.append(xa - np.log(zf[inside][good]))
    if not y_:
        return out
    I, J = np.concatenate(I_), np.concatenate(J_)
    xa, xb, y = np.concatenate(xa_), np.concatenate(xb_), np.concatenate(y_)
    m = len(y)
    band = np.digitize(np.exp(np.minimum(xa, xb)), BEND_BINS_M[1:-1])
    count = np.bincount(band, minlength=len(BEND_BINS_M))
    base = (m / len(np.unique(band))) / count[band]
    # b's correction minus a's must close the gap y; the far knot's weight drops out.
    cols = np.concatenate([I[:, None] * K + np.arange(K), J[:, None] * K + np.arange(K)], 1)
    vals = np.concatenate([-_hats(xa, knots)[:, :K], _hats(xb, knots)[:, :K]], 1)
    P = n * K
    reg = np.zeros((P, P))
    for v in range(n):
        for k in range(K):
            g = np.zeros(P)
            g[v * K + k] = 1.0
            if k + 1 < K:
                g[v * K + k + 1] = -1.0
            reg += smooth * np.outer(g, g)                # knots alike, last one like the far 0
        reg[v * K:(v + 1) * K, v * K:(v + 1) * K] += 0.05 * np.eye(K)
    w = np.ones(m)
    sol = np.zeros(P)
    for _ in range(rounds):
        N = np.zeros((P, P))
        rhs = np.zeros(P)
        wv = vals * (w * base)[:, None]
        for p in range(cols.shape[1]):
            np.add.at(rhs, cols[:, p], wv[:, p] * y)
            for q in range(cols.shape[1]):
                np.add.at(N, (cols[:, p], cols[:, q]), wv[:, p] * vals[:, q])
        N += reg * (base.sum() / n)
        for k in range(K):
            g = np.zeros(P)
            g[k::K] = 1.0
            N += 1e4 * np.outer(g, g)
        sol = np.linalg.solve(N, rhs)
        res = (vals * sol[cols]).sum(1) - y
        w = 1.0 / np.maximum(1.0, np.abs(res) / 0.05)    # Huber: outliers count less
    out[:, :K] = np.clip(sol.reshape(n, K), -BEND_LIMIT, BEND_LIMIT)
    return out


def bent_view(view, scale, c):
    """A copy of a view with its scale and correction in its depth (use scale 1 after)."""
    w = View.__new__(View)
    w.__dict__.update(view.__dict__)
    w.depth = bend(view.depth * scale, c)
    w.z = bend(view.z * scale, c)
    return w


def heights_agree(cal):
    """Do the views from different arm heights agree about as well as views from one?
    If not, the body model doesn't know the second height's camera well enough."""
    cross, within = cal.get("mismatch_cross"), cal.get("mismatch_within")
    return cross is None or (within and cross <= within * HEIGHTS_AGREE)


# --- solid surfaces -------------------------------------------------------------------
class TSDF:
    """Surfaces from many depth maps, the way 3D scanners do it: each voxel keeps a
    weighted average of how far in front of or behind the nearest surface it is, as
    every view saw it. Where that crosses zero is the surface. A view also clears what
    it sees through, so a moved chair's old surface fades out."""

    def __init__(self, lo, hi, voxel=TSDF_VOXEL_M, trunc=TSDF_TRUNC_M,
                 fraction=TSDF_TRUNC_FRACTION):
        self.lo = np.asarray(lo, float)
        self.voxel, self.trunc, self.fraction = voxel, trunc, fraction
        self.shape = tuple(np.maximum(2, np.ceil((np.asarray(hi) - self.lo) / voxel).astype(int)))
        n = int(np.prod(self.shape))
        self.sdf = np.ones(n, np.float32)
        self.weight = np.zeros(n, np.float32)
        self.cweight = np.zeros(n, np.float32)
        self.colour = np.zeros((n, 3), np.float32)
        idx = np.indices(self.shape).reshape(3, -1).T
        self.centres = (self.lo + (idx + 0.5) * voxel).astype(np.float32)

    def integrate(self, view, de=0.0, scale=1.0, yaw_gain=1.0, colours=None, max_w=TSDF_MAX_W):
        az = view.azimuth * yaw_gain
        pu, pv, zf, inside = view.project(self.centres, _de(de, view), az=az)
        if not inside.any():
            return
        idx = np.nonzero(inside)[0]
        val, good = view.depth_at(pu[idx], pv[idx])
        idx, val, zf_in = idx[good], scale * val[good], zf[idx][good]
        pu_, pv_ = pu[idx], pv[idx]
        trunc = np.maximum(self.trunc, self.fraction * val)
        d = val - zf_in                                  # metres, + in front of the surface
        near = d > -trunc
        idx, d, trunc, pu_, pv_ = idx[near], d[near], trunc[near], pu_[near], pv_[near]
        d = np.minimum(d, trunc)
        wn = (self.trunc / trunc).astype(np.float32)     # a near look counts for more
        w_old = self.weight[idx]
        total = w_old + wn
        self.sdf[idx] = (self.sdf[idx] * w_old + d * wn) / total
        if colours is not None:
            h, w = view.depth.shape
            cu = np.clip((pu_ / w * colours.shape[1]).astype(int), 0, colours.shape[1] - 1)
            cv_ = np.clip((pv_ / h * colours.shape[0]).astype(int), 0, colours.shape[0] - 1)
            c = colours[cv_, cu][:, ::-1].astype(np.float32)          # BGR -> RGB
            # Colour mostly from looks right at the surface; every look gives a little,
            # so nothing is left black.
            cw = wn * (0.2 + 0.8 * (np.abs(d) < trunc * 0.5))
            cw_old = self.cweight[idx]
            ok = cw > 0
            self.colour[idx[ok]] = ((self.colour[idx[ok]] * cw_old[ok, None] + c[ok] * cw[ok, None])
                                    / (cw_old[ok, None] + cw[ok, None]))
            self.cweight[idx] = np.minimum(cw_old + cw, max_w)
        self.weight[idx] = np.minimum(total, max_w)

    def mesh(self, min_weight=MESH_MIN_WEIGHT, planes=(), keep=None):
        """(vertices, faces, colours) of the surfaces, or None if there aren't any.
        `planes`: the room's walls, floor and ceiling (room_planes), laid over what the
        views saw within PLANE_BAND_M of them, holes filled. `keep(points)`: which
        triangles to keep, by their middles."""
        from skimage.measure import marching_cubes
        sdf = self.sdf.copy()
        seen = self.weight >= min_weight
        colour = self.colour.copy()
        for pl in planes or ():
            dist = self.centres @ np.asarray(pl["normal"], np.float32) + np.float32(pl["d"])
            band = np.nonzero(np.abs(dist) < PLANE_BAND_M)[0]
            band = band[plane_covers(pl, self.centres[band])]
            sdf[band] = dist[band]
            fresh = band[~seen[band] | (self.cweight[band] <= 0)]
            colour[fresh] = pl.get("colour", (200, 200, 200))
            seen[band] = True
        sdf, seen = sdf.reshape(self.shape), seen.reshape(self.shape)
        if not seen.any() or sdf[seen].min() > 0 or sdf[seen].max() < 0:
            return None
        vol = np.where(seen, sdf, 1.0)
        verts, faces, _, _ = marching_cubes(vol, level=0.0, mask=seen)
        cell = np.clip(np.floor(verts).astype(int), 0, np.array(self.shape) - 1)
        flat = np.ravel_multi_index(cell.T, self.shape)
        cols = np.clip(colour[flat], 0, 255).astype(np.uint8)
        verts = (self.lo + (verts + 0.5) * self.voxel).astype(np.float32)
        if keep is not None and len(faces):
            faces = faces[keep(verts[faces].mean(axis=1))]
        return verts, faces.astype(np.uint32), cols

    def save(self, path):
        np.savez_compressed(path, lo=self.lo, voxel=self.voxel, trunc=self.trunc,
                            fraction=self.fraction, metres=True,
                            shape=np.array(self.shape), sdf=self.sdf.astype(np.float16),
                            weight=self.weight.astype(np.float16),
                            cweight=self.cweight.astype(np.float16),
                            colour=self.colour.astype(np.uint8))

    @classmethod
    def load(cls, path):
        d = np.load(path)
        t = cls.__new__(cls)
        t.lo, t.voxel, t.trunc = d["lo"], float(d["voxel"]), float(d["trunc"])
        t.fraction = float(d["fraction"]) if "fraction" in d else TSDF_TRUNC_FRACTION
        t.shape = tuple(int(v) for v in d["shape"])
        t.sdf = d["sdf"].astype(np.float32)
        if "metres" not in d:                   # saved before: in units of the truncation
            t.sdf *= t.trunc
        t.weight = d["weight"].astype(np.float32)
        t.cweight = d["cweight"].astype(np.float32) if "cweight" in d else t.weight.copy()
        t.colour = d["colour"].astype(np.float32)
        idx = np.indices(t.shape).reshape(3, -1).T
        t.centres = (t.lo + (idx + 0.5) * t.voxel).astype(np.float32)
        return t


def near_box(origin=(0.0, 0.0, 0.0)):
    """The space around V that gets the fine surfaces: (lo, hi)."""
    o = np.asarray(origin, float)
    return (o + [-NEAR_R_M, -NEAR_R_M, NEAR_Z_M[0]], o + [NEAR_R_M, NEAR_R_M, NEAR_Z_M[1]])


def in_box(points, box):
    p = np.asarray(points)
    return np.all((p >= box[0]) & (p <= box[1]), axis=1)


# --- the room's planes ------------------------------------------------------------------
def _plane_axes(n):
    n = np.asarray(n, float)
    a = np.array([0.0, 0.0, 1.0]) if abs(n[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    e1 = np.cross(n, a)
    e1 /= np.linalg.norm(e1)
    return e1, np.cross(n, e1)


def _grow(mask, r):
    out = mask.copy()
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            out |= np.roll(np.roll(mask, dy, 0), dx, 1)
    return out


def _shrink(mask, r):
    return ~_grow(~mask, r)


def _outline(uv, cell=PLANE_CELL_M, hole_m2=PLANE_HOLE_M2):
    """Where on a plane its points are, as filled cells: (lo, grid)."""
    from skimage.measure import label
    lo = uv.min(axis=0) - 3 * cell
    ij = np.floor((uv - lo) / cell).astype(int)
    grid = np.zeros(tuple(ij.max(axis=0) + 4), bool)
    grid[ij[:, 0], ij[:, 1]] = True
    grid = _shrink(_grow(grid, 2), 2)                    # close gaps of up to 40 cm
    holes = label(~grid, connectivity=1)
    edge = set(np.unique(np.r_[holes[0], holes[-1], holes[:, 0], holes[:, -1]]))
    sizes = np.bincount(holes.ravel())
    small = [k for k in range(1, len(sizes))
             if k not in edge and sizes[k] * cell * cell <= hole_m2]
    if small:
        grid |= np.isin(holes, small)
    return lo, grid


def plane_covers(pl, points):
    """Which points lie over the plane's filled outline."""
    p = np.asarray(points, float) - np.asarray(pl["origin"])
    uv = np.c_[p @ np.asarray(pl["e1"]), p @ np.asarray(pl["e2"])]
    ij = np.floor((uv - np.asarray(pl["lo"])) / pl["cell"]).astype(int)
    grid = np.asarray(pl["grid"], bool)
    ok = np.all((ij >= 0) & (ij < grid.shape), axis=1)
    out = np.zeros(len(p), bool)
    out[ok] = grid[ij[ok, 0], ij[ok, 1]]
    return out


def room_planes(points, colours=None, origin=(0.0, 0.0, 0.0), floor_z=None, seed=0,
                iters=300):
    """The room's walls, floor and ceiling as planes: found by RANSAC among the points,
    upright or level only, each with (nearly) the whole room on its inside. Each has
    its outline with holes filled, and its colour."""
    rng = np.random.default_rng(seed)
    p = np.asarray(points, float)
    cols = None if colours is None else np.asarray(colours, float)
    if len(p) > 60000:
        pick = rng.choice(len(p), 60000, replace=False)
        p = p[pick]
        cols = None if cols is None else cols[pick]
    o = np.asarray(origin, float)
    left = np.arange(len(p))
    out = []
    while len(out) < PLANE_MAX and len(left) > 500:
        q = p[left]
        best = None
        for _ in range(iters):
            a, b, c = q[rng.choice(len(q), 3, replace=False)]
            n = np.cross(b - a, c - a)
            nn = np.linalg.norm(n)
            if nn < 1e-9:
                continue
            n = n / nn
            if not (abs(n[2]) > 0.97 or abs(n[2]) < 0.1):
                continue
            cnt = int(np.count_nonzero(np.abs(q @ n - n @ a) < PLANE_FIT_M))
            if best is None or cnt > best[0]:
                best = (cnt, n, a)
        if best is None or best[0] < PLANE_MIN_SHARE * len(p):
            break
        _, n, a = best
        on = np.abs(q @ n - n @ a) < PLANE_FIT_M
        cen = q[on].mean(axis=0)
        n = np.array([0.0, 0.0, 1.0]) if abs(n[2]) > 0.5 else np.array([n[0], n[1], 0.0])
        n /= np.linalg.norm(n)
        d = -float(n @ np.median(q[on], axis=0))
        wide = np.abs(q @ n + d) < PLANE_BEHIND_M         # where a fuzzy wall really is
        d = -float(np.median(q[wide] @ n))
        if n @ o + d < 0:
            n, d = -n, -d                                  # + toward V: the room's inside
        on = np.abs(q @ n + d) < PLANE_FIT_M
        outside = float(np.mean(p @ n + d < -PLANE_BEHIND_M))
        left_next = left[~on]
        if outside <= PLANE_OUTSIDE and on.sum() >= PLANE_MIN_SHARE * len(p):
            kind = "wall" if abs(n[2]) < 0.5 else ("floor" if n[2] > 0 else "ceiling")
            if kind == "floor":
                # From a desk the floor hardly shows, and the desk itself passed for it
                # and was filled in as one slab over everything on it (2026-11-06).
                kind = None
            if kind and any(np.dot(pl["normal"], n) > 0.95 and abs(pl["d"] - d) < PLANE_BEHIND_M
                            for pl in out):
                kind = None                                # the same wall, found twice
            if kind:
                e1, e2 = _plane_axes(n)
                pts = q[on] - cen
                lo, grid = _outline(np.c_[pts @ e1, pts @ e2])
                colour = ([int(v) for v in np.median(cols[left[on]], axis=0)]
                          if cols is not None else [200, 200, 200])
                out.append({"kind": kind, "normal": n.tolist(), "d": d, "origin": cen.tolist(),
                            "e1": e1.tolist(), "e2": e2.tolist(), "lo": lo.tolist(),
                            "cell": PLANE_CELL_M, "grid": grid, "colour": colour,
                            "points": int(on.sum())})
        left = left_next
    return out


def inside_room(planes, points, margin=0.3):
    """Which points are on the room's side of every wall, floor and ceiling."""
    p = np.asarray(points, float)
    ok = np.ones(len(p), bool)
    for pl in planes:
        ok &= p @ np.asarray(pl["normal"]) + pl["d"] > -margin
    return ok


def smooth(verts, faces, rounds=SMOOTH_ROUNDS, lam=0.5, mu=-0.53):
    """Taubin smoothing: the voxel staircase rounded off without shrinking the room."""
    v = np.asarray(verts, np.float64).copy()
    f = np.asarray(faces, np.int64)
    if not len(f):
        return verts
    a = np.r_[f[:, 0], f[:, 1], f[:, 2], f[:, 1], f[:, 2], f[:, 0]]
    b = np.r_[f[:, 1], f[:, 2], f[:, 0], f[:, 0], f[:, 1], f[:, 2]]
    deg = np.bincount(a, minlength=len(v)).astype(np.float64)
    deg[deg == 0] = 1.0
    for _ in range(rounds):
        for k in (lam, mu):
            s_ = np.zeros_like(v)
            np.add.at(s_, a, v[b])
            v += k * (s_ / deg[:, None] - v)
    return v.astype(np.float32)


# --- surfaces from the dots --------------------------------------------------------------
# He: "the dots look amazing ... the surface generation is where it all goes wrong ...
# connect the dots and create a structure" (2026-11-06). So the surfaces are built from
# the dots themselves, not from depth maps fused again: each dot fills its cell, a blur
# lets neighbouring dots join up, and the surface is drawn around them. A lone dot fades
# out; a sheet of them becomes a solid surface in their colours.
DOTS_MESH_VOXEL_M = 0.04
DOTS_NEAR_VOXEL_M = 0.025
DOTS_BLUR = 1                 # one pass of a 5-tap blur: bridges a missing dot
DOTS_LEVEL = 0.15             # a sheet of dots is ~0.37 after it, a lone dot ~0.05;
                              # two passes made 30 cm fuzzy walls into melted slabs
DOTS_MAX_CELLS = 30_000_000


def _blur(a, passes=DOTS_BLUR):
    k = (1.0, 4.0, 6.0, 4.0, 1.0)
    for _ in range(passes):
        for ax in range(3):
            pad = [(0, 0)] * a.ndim
            pad[ax] = (2, 2)
            b = np.pad(a, pad)
            n = a.shape[ax]
            out = np.zeros_like(a)
            for i, w in enumerate(k):
                out += np.float32(w / 16.0) * np.take(b, np.arange(i, i + n), axis=ax)
            a = out
    return a


def mesh_from_dots(points, colours, voxel=DOTS_MESH_VOXEL_M, blur=DOTS_BLUR, level=DOTS_LEVEL,
                   keep=None):
    """(verts, faces, colours) of the surfaces the dots lie on, or None. `keep(points)`:
    which triangles to keep, by their middles."""
    from skimage.measure import marching_cubes
    p = np.asarray(points, np.float64)
    c = np.asarray(colours, np.float32)
    if len(p) < 50:
        return None
    pad = 2 * blur + 3
    lo = p.min(axis=0) - pad * voxel
    ij = np.floor((p - lo) / voxel).astype(np.int64)
    shape = tuple(int(v) for v in ij.max(axis=0) + pad + 1)
    cells = int(np.prod(shape))
    if cells > DOTS_MAX_CELLS:
        return None
    flat = np.ravel_multi_index(ij.T, shape)
    count = np.bincount(flat, minlength=cells).astype(np.float32)
    occ = _blur(np.minimum(count, 1.0).reshape(shape), blur)
    if occ.max() <= level:
        return None
    verts, faces, _, _ = marching_cubes(occ, level=level)
    if not len(faces):
        return None
    wsum = _blur(count.reshape(shape), blur)
    cell = np.clip(np.round(verts).astype(int), 0, np.array(shape) - 1)
    at = np.ravel_multi_index(cell.T, shape)
    w = wsum.ravel()[at]
    cols = np.zeros((len(verts), 3), np.float32)
    for k in range(3):
        csum = _blur(np.bincount(flat, weights=c[:, k], minlength=cells).astype(np.float32)
                     .reshape(shape), blur)
        cols[:, k] = csum.ravel()[at] / np.maximum(w, 1e-6)
    verts = (lo + verts * voxel).astype(np.float32)
    if keep is not None:
        faces = faces[keep(verts[faces].mean(axis=1))]
    return verts, faces.astype(np.uint32), np.clip(cols, 0, 255).astype(np.uint8)


# --- every scan's dots, together ---------------------------------------------------------
# He: "all the dots we have ever taken ... combine all the versions" (2026-11-06). Each
# scan's calibration comes out a little different (tilt 29 vs 25.5 deg), so a set is
# first lined up with what's there by its shape (ICP), and kept only if it then fits.
ALIGN_CELL_M = 0.06
ALIGN_SAMPLE = 20000
ALIGN_FITS_M = 0.10           # median gap after lining up, to be kept


def _cells(points, cell):
    ij = np.floor(np.asarray(points) / cell).astype(np.int64)
    return (ij[:, 0] * 1_000_003 + ij[:, 1]) * 1_000_033 + ij[:, 2], ij


def _nearest(src, target_pts, cell=ALIGN_CELL_M):
    """For each src point, the nearest of target's cell-averaged points in the 27 cells
    around it, and the distance (inf if none)."""
    keys, ij = _cells(target_pts, cell)
    order = np.argsort(keys)
    keys, tp = keys[order], np.asarray(target_pts)[order]
    uk, start = np.unique(keys, return_index=True)
    sums = np.add.reduceat(tp, start, axis=0)
    counts = np.diff(np.r_[start, len(keys)])[:, None]
    reps = sums / counts
    _, sij = _cells(src, cell)
    best_d = np.full(len(src), np.inf)
    best = np.zeros((len(src), 3))
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                n = sij + [dx, dy, dz]
                k = (n[:, 0] * 1_000_003 + n[:, 1]) * 1_000_033 + n[:, 2]
                at = np.searchsorted(uk, k)
                at = np.clip(at, 0, len(uk) - 1)
                hit = uk[at] == k
                d = np.where(hit, np.linalg.norm(reps[at] - src, axis=1), np.inf)
                better = d < best_d
                best_d[better], best[better] = d[better], reps[at][better]
    return best, best_d


def align(source, target, iters=25, seed=0):
    """A rigid move (R, t) that lines source up with target, and the median gap
    before and after. Point to point, coarse to fine."""
    rng = np.random.default_rng(seed)
    src = np.asarray(source, float)
    if len(src) > ALIGN_SAMPLE:
        src = src[rng.choice(len(src), ALIGN_SAMPLE, replace=False)]
    Rm, t = np.eye(3), np.zeros(3)
    _, d0 = _nearest(src, target)
    before = float(np.median(d0))        # a point with nothing near it counts as not fitting
    for k in range(iters):
        moved = src @ Rm.T + t
        near, d = _nearest(moved, target)
        cut = 0.3 if k < iters // 2 else 0.15
        ok = d < cut
        if ok.sum() < 100:
            break
        a, b = moved[ok], near[ok]
        ca, cb = a.mean(axis=0), b.mean(axis=0)
        u, _, vt = np.linalg.svd((a - ca).T @ (b - cb))
        dR = vt.T @ u.T
        if np.linalg.det(dR) < 0:
            vt[-1] *= -1
            dR = vt.T @ u.T
        Rm, t = dR @ Rm, dR @ t + cb - dR @ ca
    _, d1 = _nearest(src @ Rm.T + t, target)
    after = float(np.median(d1))
    return Rm, t, before, after


def merge_dots(sets, fits=ALIGN_FITS_M):
    """Every set of (name, points, colours), newest first, as one: each lined up with
    what's merged so far and kept if it fits. Returns (points, colours, report)."""
    if not sets:
        return np.zeros((0, 3), np.float32), np.zeros((0, 3), np.uint8), []
    name, p0, c0 = sets[0]
    pts, cols = [np.asarray(p0, float)], [np.asarray(c0)]
    report = [(name, "base", 0.0, 0.0)]
    for name, p, c in sets[1:]:
        p = np.asarray(p, float)
        if len(p) < 100:
            continue
        Rm, t, before, after = align(p, np.concatenate(pts))
        if after <= fits:
            pts.append(p @ Rm.T + t)
            cols.append(np.asarray(c))
            report.append((name, "kept", round(min(before, 99.0), 3), round(after, 3)))
        else:
            report.append((name, "left out", round(min(before, 99.0), 3),
                           round(min(after, 99.0), 3)))
    vox = Voxels()
    for p, c in zip(pts, cols):
        vox.add(p, c)
    merged_p, merged_c = vox.arrays(min_count=1)
    return merged_p, merged_c, report


def join_meshes(*meshes):
    """Several (verts, faces, colours) as one."""
    meshes = [m for m in meshes if m is not None and len(m[1])]
    if not meshes:
        return None
    vs, fs, cs, at = [], [], [], 0
    for v, f, c in meshes:
        vs.append(v)
        fs.append(f + at)
        cs.append(c)
        at += len(v)
    return np.concatenate(vs), np.concatenate(fs).astype(np.uint32), np.concatenate(cs)


def room_bounds(points, pad=0.3, most=(8.0, 8.0, 4.0)):
    p = np.asarray(points, float)
    lo, hi = np.percentile(p, 1, axis=0) - pad, np.percentile(p, 99, axis=0) + pad
    centre = (lo + hi) / 2
    half = np.minimum((hi - lo) / 2, np.asarray(most) / 2)
    return centre - half, centre + half


# --- what's where -----------------------------------------------------------------
def parse_boxes(text, width, height):
    """The vision model's [{"label", "bbox_2d"}] (0-1000 coordinates, as Qwen3-VL gives
    them) as [{"label", "box"}] in pixels. Anything unreadable is skipped."""
    text = text or ""
    first = text.find("[")
    if first < 0:
        return []
    m = re.search(r"\[.*\]", text[first:], re.S)
    try:
        items = json.loads(m.group(0)) if m else None
    except ValueError:
        items = None
    if items is None:
        # A list cut off mid-item: keep the whole items before it.
        cut = text[first:text.rfind("}") + 1] + "]"
        try:
            items = json.loads(cut)
        except ValueError:
            return []
    out = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        label = " ".join(WORDS.findall(str(it.get("label") or "").lower()))[:40]
        if VAGUE.match(label):
            continue                      # "object", "furniture": nothing to find by
        b = it.get("bbox_2d") or it.get("bbox") or it.get("box")
        if not label or not isinstance(b, (list, tuple)) or len(b) != 4:
            continue
        try:
            x1, y1, x2, y2 = (float(v) for v in b)
        except (TypeError, ValueError):
            continue
        if x2 <= x1 or y2 <= y1:
            continue
        out.append({"label": label, "box": (x1 / 1000.0 * width, y1 / 1000.0 * height,
                                            x2 / 1000.0 * width, y2 / 1000.0 * height)})
    return out


def same_name(a, b):
    """'my bed' and 'bed', 'guitars' and 'guitar'."""
    def core(s):
        ws = [w.rstrip("s") for w in WORDS.findall(s.lower()) if w not in ("my", "the", "a", "an")]
        return ws
    ca, cb = core(a), core(b)
    return bool(ca and cb) and (ca[-1] == cb[-1] or " ".join(ca) == " ".join(cb))


def shape_of(points):
    """A thing's shape from its points: an upright box (centre, size, turn about the
    vertical), from the middle 90% of its points so a stray one doesn't stretch it."""
    p = np.asarray(points, float)
    if len(p) < 8:
        return None
    lo, hi = np.percentile(p, 5, axis=0), np.percentile(p, 95, axis=0)
    p = p[np.all((p >= lo) & (p <= hi), axis=1)]
    if len(p) < 8:
        return None
    xy = p[:, :2] - p[:, :2].mean(axis=0)
    _, _, vt = np.linalg.svd(xy, full_matrices=False)
    yaw = math.atan2(vt[0, 1], vt[0, 0])
    c, s_ = math.cos(-yaw), math.sin(-yaw)
    rot = xy @ np.array([[c, -s_], [s_, c]]).T
    size = [float(np.ptp(rot[:, 0])), float(np.ptp(rot[:, 1])), float(np.ptp(p[:, 2]))]
    mid_xy = p[:, :2].mean(axis=0)
    centre = [float(mid_xy[0]), float(mid_xy[1]), float((p[:, 2].min() + p[:, 2].max()) / 2)]
    return {"centre": [round(v, 3) for v in centre], "size": [round(max(v, 0.05), 3) for v in size],
            "yaw_deg": round(math.degrees(yaw), 1)}


def floor_height(points):
    """The floor's height: the middle of the lowest band of the room's points."""
    p = np.asarray(points, float)
    if len(p) < 100:
        return None
    z = p[:, 2]
    return float(np.median(z[z <= np.percentile(z, 12)]))


def box_points(depth, lens, azimuth_deg, elevation_deg, focal_px, box, ok=None, step=4,
               floor_z=None):
    """The points inside a thing's box in the picture: its shape. Not the floor in front
    of it, which is nearer than a closet's face and put four big things on the ground
    (2026-11-06), and not the wall behind it."""
    depth = np.asarray(depth, float)
    h, w = depth.shape
    x1, y1, x2, y2 = (int(max(0, min(v, lim - 1))) for v, lim in
                      zip(box, (w, h, w, h)))
    vv, uu = np.mgrid[y1:y2 + 1:step, x1:x2 + 1:step]
    uu, vv = uu.ravel(), vv.ravel()
    z = depth[vv, uu]
    good = np.isfinite(z) & (z > 0.15) & (z < MAX_DEPTH_M)
    if ok is not None:
        good &= ok[vv, uu]
    pts = np.asarray(lens, float)[None, :] + z[:, None] * rays(
        azimuth_deg, elevation_deg, focal_px, w, h, uu, vv)
    if floor_z is not None:
        good &= pts[:, 2] > floor_z + FLOOR_GAP_M
    # The thing itself: depths near those in the middle of its box, not the wall behind
    # it or whatever is in front.
    cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    inner = good & (np.abs(uu - cx) <= (x2 - x1) / 4.0 + step) \
        & (np.abs(vv - cy) <= (y2 - y1) / 4.0 + step)
    if inner.sum() >= 4:
        mid = float(np.median(z[inner]))
        good &= (z > mid * NEAR_BAND[0]) & (z < mid * NEAR_BAND[1])
    return pts[good]


class Things:
    """Every thing seen, with where and when. A scan replaces what it saw again."""

    def __init__(self, rows=None, clock=time.time):
        self.rows = list(rows or [])
        self.clock = clock

    def seen(self, label, where, aim, now=None, points=None, moved_from=None):
        """A sighting. Merges with the same thing close by; its shape comes from all the
        points it's been seen with lately."""
        now = self.clock() if now is None else now
        for r in self.rows:
            if same_name(r["label"], label) and _dist(r["where"], where) < SAME_THING_M:
                n = min(r.get("n", 1), KEEP_SIGHTINGS)
                r["where"] = [round((a * n + b) / (n + 1), 3) for a, b in zip(r["where"], where)]
                r.update(n=r.get("n", 1) + 1, last_seen=now, aim=aim, gone=False, missed=0)
                if points is not None and len(points):
                    old = np.asarray(r.get("points") or np.zeros((0, 3)))
                    pts = np.concatenate([old, np.asarray(points)])[-SHAPE_POINTS:]
                    r["points"] = np.round(pts, 3).tolist()
                    r["shape"] = shape_of(pts)
                return r
        row = {"label": label, "where": where, "aim": aim, "first_seen": now,
               "last_seen": now, "n": 1, "gone": False, "missed": 0}
        if points is not None and len(points):
            pts = np.asarray(points)[-SHAPE_POINTS:]
            row["points"] = np.round(pts, 3).tolist()
            row["shape"] = shape_of(pts)
        self.rows.append(row)
        return row

    def looked(self, visible, found_labels, now=None):
        """After a look at part of the room: things that should have been in view
        (`visible(where)` says so) but weren't found are missed; missed MISSES_GONE
        looks in a row, they're gone from there. His things move."""
        now = self.clock() if now is None else now
        found = list(found_labels)
        for r in self.rows:
            if r.get("gone") or not visible(r["where"]):
                continue
            if any(same_name(r["label"], f) for f in found):
                continue
            r["missed"] = r.get("missed", 0) + 1
            if r["missed"] >= MISSES_GONE:
                r["gone"], r["gone_at"] = True, now

    def tidy(self, planes=(), min_n=None):
        """After a scan: one thing per real thing. The same name where the shapes touch,
        or closer than half the bigger one's length (one bed seen at both ends is still
        one bed), becomes one; a thing outside the room's walls goes; and a thing seen
        fewer than `min_n` times goes (a misread like "doothbrush", 2026-11-06)."""
        min_n = SURE_SIGHTINGS if min_n is None else min_n
        rows = [r for r in self.rows if not r.get("gone")]
        if planes:
            ok = inside_room(planes, [r["where"] for r in rows]) if rows else []
            rows = [r for r, k in zip(rows, ok) if k]

        def reach(r):
            size = (r.get("shape") or {}).get("size") or [0, 0, 0]
            return max(size[:2]) / 2.0

        def big(label):
            words = WORDS.findall(label.lower())
            return max([BIG_THINGS_M.get(w.rstrip("s"), 0.0) for w in words] + [0.0])

        merged = True
        while merged:
            merged = False
            for i, a in enumerate(rows):
                for b in rows[i + 1:]:
                    if same_name(a["label"], b["label"]) and _dist(a["where"], b["where"]) < max(
                            SAME_THING_M, reach(a) + reach(b), big(a["label"])):
                        na, nb = a.get("n", 1), b.get("n", 1)
                        a["where"] = [round((x * na + y * nb) / (na + nb), 3)
                                      for x, y in zip(a["where"], b["where"])]
                        a["n"] = na + nb
                        a["last_seen"] = max(a["last_seen"], b["last_seen"])
                        if na < nb:
                            a["label"], a["aim"] = b["label"], b["aim"]
                        pts = [x for x in (a.get("points"), b.get("points")) if x]
                        if pts:
                            both = np.concatenate([np.asarray(x) for x in pts])
                            keep = np.random.default_rng(0).permutation(len(both))[:SHAPE_POINTS]
                            a["points"] = np.round(both[keep], 3).tolist()
                            a["shape"] = shape_of(both)
                        rows.remove(b)
                        merged = True
                        break
                if merged:
                    break
        self.rows = [r for r in rows if r.get("n", 1) >= min_n]

    def finish_scan(self, started):
        """Things this scan should have seen again but didn't have moved: gone from there."""
        for r in self.rows:
            if r["last_seen"] < started:
                r["gone"] = True

    def sure(self):
        """Things two looks agree on. The views overlap so much that anything real is
        seen at least twice; once is how the vision model's mistakes look."""
        return [r for r in self.rows if not r.get("gone") and r.get("n", 1) >= SURE_SIGHTINGS]

    def find(self, name):
        """The most recent place `name` was seen, sure things first, or None."""
        hits = [r for r in self.rows if same_name(r["label"], name)]
        here = ([r for r in hits if not r.get("gone") and r.get("n", 1) >= SURE_SIGHTINGS]
                or [r for r in hits if not r.get("gone")] or hits)
        return max(here, key=lambda r: (r.get("n", 1), r["last_seen"])) if here else None

    def words(self, limit=40):
        live = sorted(self.sure(), key=lambda r: -r["last_seen"])
        return [f"{r['label']} at {r['where']}" for r in live[:limit]]


def _dist(a, b):
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


def plan(yaw_range, wrists, step):
    """Scan stops (yaw, wrist): rows of wrist tilt, each a sweep across, alternating
    direction so the arm never travels the whole width back."""
    lo, hi = yaw_range
    n = max(1, int(math.ceil((hi - lo) / step)))
    yaws = [round(lo + i * (hi - lo) / n, 1) for i in range(n + 1)]
    out = []
    for i, w in enumerate(wrists):
        row = yaws if i % 2 == 0 else yaws[::-1]
        out += [(y, round(w, 1)) for y in row]
    return out


# --- photos for him -------------------------------------------------------------------
PHOTO_THUMB = (64, 36)      # what two photos are compared at
PHOTO_SAME = 6.0            # mean grey difference (0-255) under which two are repeats
PHOTO_DARK = 25.0           # mean grey under which a photo shows nothing


def distinct_photos(thumbs, same=PHOTO_SAME, dark=PHOTO_DARK):
    """Indices of the photos worth keeping, in order: not dark, and not a repeat of one
    already kept. Thumbs are small grey images; None is a missing photo."""
    kept, out = [], []
    for i, t in enumerate(thumbs):
        if t is None:
            continue
        t = np.asarray(t, dtype=np.float32)
        if t.mean() < dark:
            continue
        if any(np.abs(t - k).mean() < same for k in kept):
            continue
        kept.append(t)
        out.append(i)
    return out


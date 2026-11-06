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

    def __init__(self, depth, lens, azimuth, elevation, focal, size, base_yaw=None):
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


def mismatch(views, pairs, de=0.0, scales=None, yaw_gain=1.0, sample=1500, seed=0):
    """How badly the views disagree: the median |log| ratio between where one view puts
    a surface and the depth another view saw at that same spot. 0 is perfect."""
    rng = np.random.default_rng(seed)
    scales = scales if scales is not None else [1.0] * len(views)
    errs = []
    for i, j in pairs:
        a, b = views[i], views[j]
        if len(b.z) == 0:
            continue
        pick = rng.choice(len(b.z), size=min(sample, len(b.z)), replace=False)
        sub = View.__new__(View)
        sub.__dict__.update(b.__dict__)
        sub.uu, sub.vv, sub.z = b.uu[pick], b.vv[pick], b.z[pick]
        pts = sub.world(de, scales[j], az=b.azimuth * yaw_gain)
        pu, pv, zf, inside = a.project(pts, de, az=a.azimuth * yaw_gain)
        if inside.sum() < 30:
            continue
        val, good = a.depth_at(pu[inside], pv[inside])
        if good.sum() < 30:
            continue
        seen = scales[i] * val[good]
        errs.append(np.abs(np.log(zf[inside][good] / seen)))
    return float(np.median(np.concatenate(errs))) if errs else float("inf")


def depth_scales(views, pairs, de=0.0, yaw_gain=1.0):
    """Each view's depth scale relative to the others (a depth model's scale wanders
    from picture to picture), solved over every overlapping pair, mean log 0. For a
    pair, b's points seen by a: log s_a - log s_b = median log(b's depth / a's depth)."""
    n = len(views)
    rows, rhs = [], []
    for i, j in pairs:
        a, b = views[i], views[j]
        pts = b.world(de, 1.0, az=b.azimuth * yaw_gain)
        pu, pv, zf, inside = a.project(pts, de, az=a.azimuth * yaw_gain)
        if inside.sum() < 50:
            continue
        val, good = a.depth_at(pu[inside], pv[inside])
        if good.sum() < 50:
            continue
        rows.append((i, j))
        rhs.append(float(np.median(np.log(zf[inside][good] / val[good]))))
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
    """The camera's real tilt and the views' depth scales, from the room itself: where
    the views agree best. Returns (elevation offset, yaw gain, scales, mismatch before,
    after). The body model's tilt was about 10-15 degrees off on 2026-11-06."""
    pairs = _pairs(views, hfov_deg)
    before = mismatch(views, pairs)
    if not pairs or not math.isfinite(before):
        return 0.0, 1.0, [1.0] * len(views), before, before
    best_de = min(np.arange(de_range[0], de_range[1] + 0.01, 1.0),
                  key=lambda d: mismatch(views, pairs, d, sample=600))
    best_g = min(np.arange(0.85, 1.151, 0.025),
                 key=lambda g: mismatch(views, pairs, best_de, yaw_gain=g, sample=600))
    best_de = min(np.arange(best_de - 1.5, best_de + 1.51, 0.25),
                  key=lambda d: mismatch(views, pairs, d, yaw_gain=best_g, sample=900))
    scales = depth_scales(views, pairs, best_de, best_g)
    after = mismatch(views, pairs, best_de, scales, best_g)
    return float(best_de), float(best_g), scales, before, after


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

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

VOXEL_M = 0.05
GRID = (96, 54)               # depth samples across and down each picture
MAX_DEPTH_M = 6.0             # past this a small room has no walls: noise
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
    """Points kept as 5 cm cells: the mean position and colour of what fell in each."""

    def __init__(self, size=VOXEL_M):
        self.size = size
        self.cells = {}

    def add(self, pts, cols):
        keys = np.floor(np.asarray(pts) / self.size).astype(np.int64)
        for k, p, c in zip(map(tuple, keys), pts, cols):
            s = self.cells.get(k)
            if s is None:
                self.cells[k] = [p.astype(float), c.astype(float), 1]
            else:
                s[0] += p
                s[1] += c
                s[2] += 1

    def arrays(self):
        if not self.cells:
            return np.zeros((0, 3), np.float32), np.zeros((0, 3), np.uint8)
        vals = list(self.cells.values())
        pts = np.array([s[0] / s[2] for s in vals], np.float32)
        cols = np.clip(np.array([s[1] / s[2] for s in vals]), 0, 255).astype(np.uint8)
        return pts, cols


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


class Things:
    """Every thing seen, with where and when. A scan replaces what it saw again."""

    def __init__(self, rows=None, clock=time.time):
        self.rows = list(rows or [])
        self.clock = clock

    def seen(self, label, where, aim, now=None):
        """A sighting this scan. Merges with the same thing close by."""
        now = self.clock() if now is None else now
        for r in self.rows:
            if same_name(r["label"], label) and _dist(r["where"], where) < SAME_THING_M:
                n = r.get("n", 1)
                r["where"] = [round((a * n + b) / (n + 1), 3) for a, b in zip(r["where"], where)]
                r.update(n=n + 1, last_seen=now, aim=aim, gone=False)
                return r
        row = {"label": label, "where": where, "aim": aim, "first_seen": now,
               "last_seen": now, "n": 1, "gone": False}
        self.rows.append(row)
        return row

    def finish_scan(self, started):
        """Things this scan should have seen again but didn't have moved: gone from there."""
        for r in self.rows:
            if r["last_seen"] < started:
                r["gone"] = True

    def find(self, name):
        """The most recent place `name` was seen, or None."""
        hits = [r for r in self.rows if same_name(r["label"], name)]
        here = [r for r in hits if not r.get("gone")] or hits
        return max(here, key=lambda r: r["last_seen"]) if here else None

    def words(self, limit=40):
        live = sorted((r for r in self.rows if not r.get("gone")),
                      key=lambda r: -r["last_seen"])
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

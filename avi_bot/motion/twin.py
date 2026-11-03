"""AVI's digital twin: its real shape, moved by its joint angles, without moving at all.

`body.py` is the arm as lines. This is the arm as a cloud of points taken from a 3D scan,
cut into the parts that move together. Turning the joints turns the parts, so AVI can try
any pose or whole move here first: does it hit the desk, does it hit itself, where does
the camera end up. That costs milliseconds and no wear on the servos, which is how it can
learn the shape of what it can reach without moving (`sweep`).

What the twin knows is geometry. It doesn't know backlash, sag or whether a servo has
power, and it can't see the room, so it can't teach any of that. Only the real arm can.

Numpy only. The points live in config/twin.npz, built by scripts/build_twin.py.
"""
from pathlib import Path

import numpy as np

from . import aim_tilt, poses

TWIN_PATH = Path(__file__).resolve().parents[2] / "config" / "twin.npz"
DESK_MARGIN_M = 0.015       # the scan is good to a centimetre or so
# REST is a real pose it has held, and its head sits 0.23 cm from its upper arm here, so
# the scan's own error sets how fine this can be.
SELF_MARGIN_M = 0.002
CARE_M = 0.05               # parts further apart than this are just "far apart"
# Parts that can't collide because a joint holds them together.
TOUCHING = {("base", "turret"), ("turret", "upper"), ("upper", "fore"), ("fore", "head"),
            ("base", "upper")}
PARTS = ("base", "turret", "upper", "fore", "head")
STEP_DEG = 5.0              # how finely a move's path is checked


def _rotate(pts, pivot, deg):
    """Rotate in the arm's plane (x forward, z up). Positive psi leans forward."""
    a = np.radians(deg)
    c, s = np.cos(a), np.sin(a)
    out = pts.copy()
    dx, dz = pts[:, 0] - pivot[0], pts[:, 2] - pivot[2]
    out[:, 0] = pivot[0] + c * dx + s * dz
    out[:, 2] = pivot[2] - s * dx + c * dz
    return out


def _looks(row):
    """A sweep row's elevation: measured if the fit covers it, else what the table holds."""
    got = aim_tilt.measured({"shoulder": row[0], "elbow": row[1], "wrist": row[2]})
    return row[5] if got is None else got


class Twin:
    def __init__(self, parts, pivots, reference, body):
        """parts: {name: Nx3 metres at the reference pose}; pivots: shoulder, elbow, wrist
        and the base shaft, in the same frame; body: motion/body.py's gains and limits."""
        self.parts = parts
        self.pivots = pivots
        self.reference = dict(reference)
        self.body = body
        self.ref_angles = body.angles(reference)
        self.ref_yaw = body.azimuth(reference)

    def place(self, joints):
        """{part: Nx3} for this pose: the shape of the whole arm, in metres."""
        psi_u, psi_f, psi_c = self.body.angles(joints)
        ru, rf, rc = self.ref_angles
        du, df, dc = psi_u - ru, psi_f - rf, psi_c - rc
        shoulder = self.pivots["shoulder"]
        elbow = _rotate(self.pivots["elbow"][None, :], shoulder, du)[0]
        # The wrist hangs off the forearm, which turned about the moved elbow.
        wrist = _rotate((self.pivots["wrist"] - self.pivots["elbow"] + elbow)[None, :], elbow, df)[0]
        out = {"base": self.parts["base"], "turret": self.parts["turret"]}
        out["upper"] = _rotate(self.parts["upper"], shoulder, du)
        out["fore"] = _rotate(self.parts["fore"] - self.pivots["elbow"] + elbow, elbow, df)
        out["head"] = _rotate(self.parts["head"] - self.pivots["wrist"] + wrist, wrist, dc)
        yaw = np.radians(self.body.azimuth(joints) - self.ref_yaw)
        if abs(yaw) > 1e-9:
            c, s = np.cos(yaw), np.sin(yaw)
            sx, sy = self.pivots["shaft"][0], self.pivots["shaft"][1]
            for name in ("turret", "upper", "fore", "head"):
                p = out[name].copy()
                dx, dy = p[:, 0] - sx, p[:, 1] - sy
                p[:, 0] = sx + c * dx + s * dy
                p[:, 1] = sy - s * dx + c * dy
                out[name] = p
        return out

    def check(self, joints):
        """{"desk_m", "self_m", "ok", "why"} for one pose."""
        placed = self.place(joints)
        desk = min(float(placed[n][:, 2].min()) for n in ("upper", "fore", "head"))
        closest, pair = float("inf"), None
        # Pairs nearest first by their boxes, and a pair whose boxes are already further
        # apart than the closest found can't be closer, so it's skipped. The answer is
        # the same; a dance's rehearsal went from about 1.2 s to a fraction of that.
        lo = {n: placed[n].min(axis=0) for n in PARTS}
        hi = {n: placed[n].max(axis=0) for n in PARTS}
        boxes = []
        names = list(PARTS)
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                if (a, b) in TOUCHING:
                    continue
                apart = np.maximum(0.0, np.maximum(lo[a] - hi[b], lo[b] - hi[a]))
                boxes.append((float(np.sqrt((apart * apart).sum())), a, b))
        for box_gap, a, b in sorted(boxes):
            if box_gap >= min(closest, CARE_M):
                break
            # Only points near the other part's box can be the closest pair.
            pa = placed[a][np.all((placed[a] >= lo[b] - CARE_M) & (placed[a] <= hi[b] + CARE_M), axis=1)]
            pb = placed[b][np.all((placed[b] >= lo[a] - CARE_M) & (placed[b] <= hi[a] + CARE_M), axis=1)]
            if not len(pa) or not len(pb):
                continue
            d = pa[:, None, :] - pb[None, :, :]
            gap = float(np.sqrt((d * d).sum(axis=2).min()))
            if gap < closest:
                closest, pair = gap, (a, b)
        if closest > CARE_M:
            closest, pair = CARE_M, pair     # far enough: how far doesn't matter
        why = None
        if desk < DESK_MARGIN_M:
            why = f"the arm would be {desk * 100:.0f} cm from the desk"
        elif closest < SELF_MARGIN_M:
            why = f"its {pair[0]} and {pair[1]} would be {closest * 100:.0f} cm apart"
        return {"desk_m": round(desk, 4), "self_m": round(closest, 4), "ok": why is None, "why": why}

    def check_path(self, start, end, step=STEP_DEG):
        """The first problem on the way from one pose to another, joints moving together,
        or None. A pose can be fine while the way there isn't."""
        full = {j: float(start[j]) for j in poses.JOINTS}
        to = dict(full, **{j: float(end[j]) for j in end if j in full})
        n = max(1, int(np.ceil(max(abs(to[j] - full[j]) for j in poses.JOINTS) / step)))
        was = self.check(full)
        for k in range(1, n + 1):
            pose = {j: full[j] + (to[j] - full[j]) * k / n for j in poses.JOINTS}
            got = self.check(pose)
            # Already too close is allowed to get further away, so it can always climb out.
            if not got["ok"] and (got["desk_m"] < was["desk_m"] or got["self_m"] < was["self_m"]):
                return dict(got, at=pose)
        return None

    def rehearse(self, start, move):
        """Play a keyframe move here first. The first problem in it, or None."""
        start = {j: float(start[j]) for j in poses.JOINTS}
        was = self.check(start)
        last = dict(start)
        for _, off in getattr(move, "keys", []):
            pose = {j: start[j] + float(off.get(j, 0.0)) for j in poses.JOINTS}
            mid = {j: (pose[j] + last[j]) / 2.0 for j in poses.JOINTS}
            for p in (mid, pose):
                got = self.check(p)
                if not got["ok"] and (got["desk_m"] < was["desk_m"] or got["self_m"] < was["self_m"]):
                    return dict(got, at=p)
            last = pose
        return None

    def sweep(self, limits, step=12.0, yaw=None):
        """Learn what it can reach, by trying it here. Rows of pose, safety and where the
        camera looks: the table `aim` reads. No servo moves."""
        yaw = self.reference["base_yaw"] if yaw is None else yaw
        rows = []
        for s in np.arange(limits("shoulder")[0], limits("shoulder")[1] + 0.1, step):
            for e in np.arange(limits("elbow")[0], limits("elbow")[1] + 0.1, step):
                for w in np.arange(limits("wrist")[0], limits("wrist")[1] + 0.1, step):
                    pose = {"base_yaw": yaw, "shoulder": float(s), "elbow": float(e), "wrist": float(w)}
                    got = self.check(pose)
                    rows.append((float(s), float(e), float(w), got["desk_m"], got["self_m"],
                                 self.body.elevation(pose), bool(got["ok"])))
        return np.array(rows, dtype=np.float64)

    def aim(self, table, azimuth, elevation, near=None):
        """Joint angles that point the camera there, safely, closest to `near`. Base yaw
        handles azimuth, and the table says which pitch joints reach the elevation."""
        safe = table[(table[:, 6] > 0.5) & (np.abs(table[:, 5]) <= 90.0)]
        if not len(safe):
            return None
        # Where each row really looks. Rows are only ever chosen from the safe ones above,
        # and the table keeps the geometry, so this can't change what counts as safe.
        looks = np.array([_looks(row) for row in safe])
        miss = np.abs(looks - elevation)
        if near is not None:
            miss = miss + 0.02 * (np.abs(safe[:, 0] - near["shoulder"])
                                  + np.abs(safe[:, 1] - near["elbow"])
                                  + np.abs(safe[:, 2] - near["wrist"]))
        best = int(np.argmin(miss))
        row = safe[best]
        return {"base_yaw": self.body.centre_yaw + azimuth / self.body.yaw_gain,
                "shoulder": float(row[0]), "elbow": float(row[1]), "wrist": float(row[2]),
                "elevation": float(looks[best])}


def learn(limits, out, body=None, path=TWIN_PATH):
    """Try every pose here and keep what it found. Takes under a minute on the CPU, and no
    servo moves. Learned again only when the arm's numbers have changed."""
    out = Path(out)
    joints = path.parent / "joints.toml"
    newest = max(p.stat().st_mtime for p in (path, joints) if p.exists())
    if out.exists() and out.stat().st_mtime >= newest:
        return np.load(out)
    twin = load(body, path)
    if twin is None:
        return None
    table = twin.sweep(limits)
    tmp = out.with_suffix(".tmp.npy")
    np.save(tmp, table)
    tmp.replace(out)
    return table


def load(body=None, path=TWIN_PATH):
    """The twin, or None if it hasn't been built."""
    from . import body as body_mod
    body = body if body is not None else body_mod.load()
    if body is None or not Path(path).exists():
        return None
    with np.load(path) as z:
        parts = {n: z["part_" + n].astype(np.float64) for n in PARTS}
        pivots = {n: z["pivot_" + n].astype(np.float64) for n in ("shaft", "shoulder", "elbow", "wrist")}
        reference = {j: float(z["ref_" + j]) for j in poses.JOINTS}
    return Twin(parts, pivots, reference, body)

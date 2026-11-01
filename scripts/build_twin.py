#!/usr/bin/env python3
"""Turn a 3D scan of the arm into the twin's points: config/twin.npz.

    scripts/build_twin.py arm.stl [--scale CM_PER_UNIT]

The scan is one solid with the arm in the ATTENTIVE pose, so it's cut into the parts that
move together. Axles were read off a render of the scan's outer plates, in scan units. The
scale makes the lens at TALL 34.4 cm above the desk, the one ruler number we have. The
webcam's and servos' known sizes put it within a few percent of that.
"""
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from avi_bot.motion import poses                 # noqa: E402

# Scan units. x forward (the camera faces +x), z up from the desk.
SHOULDER = np.array([10.4, 0.0, 15.6])
ELBOW = np.array([-6.4, 0.0, 23.0])
WRIST = np.array([-10.75, 0.0, 35.4])
CM_PER_UNIT = 0.573
VOXEL_UNITS = 1.3                                # one point per voxel: enough to collide with


def read_stl(path):
    with open(path, "rb") as f:
        f.read(80)
        n = int(np.frombuffer(f.read(4), "<u4")[0])
        d = np.frombuffer(f.read(50 * n), dtype=np.dtype([("n", "<3f4"), ("v", "<9f4"), ("a", "<u2")]))
    return d["v"].reshape(-1, 3).astype(np.float64)


def to_segment(p, a, b):
    ab = b - a
    t = np.clip(((p - a) @ ab) / (ab @ ab), 0.0, 1.0)
    return np.linalg.norm(p - (a + t[:, None] * ab), axis=1)


def split(v):
    """Each point goes to the moving part it's nearest, with the base below the shoulder."""
    head_mid = WRIST + np.array([3.0, 0.0, 10.0])
    d_upper = to_segment(v, SHOULDER, ELBOW)
    d_fore = to_segment(v, ELBOW, WRIST)
    d_head = to_segment(v, WRIST, head_mid)
    near = np.argmin(np.stack([d_upper, d_fore, d_head], axis=1), axis=1)
    parts = {"upper": near == 0, "fore": near == 1, "head": near == 2}
    # Above the wrist is the head, whatever it's near: the bracket and the camera.
    parts["head"] |= v[:, 2] > WRIST[2]
    parts["fore"] &= v[:, 2] <= WRIST[2]
    parts["upper"] &= v[:, 2] <= WRIST[2]
    low = v[:, 2] < 12.8
    base = low & (v[:, 2] < 5.2)
    turret = low & ~base
    for name in ("upper", "fore", "head"):
        parts[name] &= ~low
    parts["base"], parts["turret"] = base, turret
    return parts


def thin(p, voxel=VOXEL_UNITS):
    cells = np.floor(p / voxel).astype(np.int64)
    _, keep = np.unique(cells, axis=0, return_index=True)
    return p[np.sort(keep)]


def build(stl, out, scale=CM_PER_UNIT):
    v = read_stl(stl)
    shaft_band = v[(np.abs(v[:, 1]) < 3.0) & (v[:, 2] > 5.5) & (v[:, 2] < 12.0)]
    shaft = np.array([float(np.median(shaft_band[:, 0])), 0.0, 0.0])
    m = scale / 100.0
    saved = {}
    for name, mask in split(v).items():
        saved["part_" + name] = (thin(v[mask]) * m).astype(np.float32)
        print(f"{name:7} {mask.sum():8d} points -> {len(saved['part_' + name]):5d}")
    for name, p in (("shaft", shaft), ("shoulder", SHOULDER), ("elbow", ELBOW), ("wrist", WRIST)):
        saved["pivot_" + name] = (p * m).astype(np.float32)
    for j, deg in poses.get_pose("ATTENTIVE").items():
        saved["ref_" + j] = np.float32(deg)
    np.savez_compressed(out, **saved)
    print("shaft x", round(float(shaft[0]), 2), "units; saved", out, Path(out).stat().st_size // 1024, "KB")


if __name__ == "__main__":
    args = sys.argv[1:]
    k = float(args[args.index("--scale") + 1]) if "--scale" in args else CM_PER_UNIT
    build(args[0], ROOT / "config" / "twin.npz", scale=k)

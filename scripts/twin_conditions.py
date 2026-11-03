#!/usr/bin/env python3
"""The twin under conditions the real arm might have, and what to measure next.

The real servos don't move as the 3D model says: their gains differ, the shoulder sags
under the arm's weight, and gears have slack. None of that is known exactly, so this
draws thousands of possible arms (each a different set of those hidden errors), keeps
the ones that agree with what was actually measured, and asks where they still
disagree. That is where the next measurements should go: the few poses that would
settle the most about where the camera really points, everywhere AVI aims.

No servo moves. Run on the Mac: .venv/bin/python scripts/twin_conditions.py [out.json]
"""
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from avi_bot.motion import body as body_mod, poses, twin as twin_mod   # noqa: E402

# Measured camera elevation, from image roll during base turns (/probe_pitch), 2026-11-01.
# (shoulder, elbow, wrist) -> degrees above level.
MEASURED = [((78.4, 88.0, 176.0), 17.7),      # TALL
            ((84.0, 95.0, 147.9), -17.0),     # OBSERVE
            ((45.0, 85.0, 125.0), 20.7),
            ((70.0, 115.0, 150.0), -13.6),
            ((45.0, 140.0, 125.0), -19.1)]
NOISE_DEG = 2.0       # the probe's own error
SLACK_DEG = 1.5       # gear slack per joint, either way depending on the approach
SAMPLES = 40000
PROBES = 6
PROBE_MAX_DEG = 35.0  # the roll probe needs the camera looking roughly level
SEED = 7


def torque(s, e, w, body, gs, ge):
    """How far forward the arm's weight hangs: what makes the shoulder sag."""
    psi_u = np.radians(gs * (s - body.upright))
    psi_f = psi_u + np.radians(ge * (e - body.elbow_straight))
    return np.sin(psi_u) + 0.7 * np.sin(psi_f)


def elevation(x, th, body):
    """x: (..., 3) joints; th: dict of arrays (samples,). Camera elevation, degrees."""
    s, e, w = x[..., 0], x[..., 1], x[..., 2]
    gs, ge, gw = th["gs"][:, None], th["ge"][:, None], th["gw"][:, None]
    psi_c = (gs * (s - body.upright) + ge * (e - body.elbow_straight)
             - gw * (w - body.wrist_mount))
    sag = th["sag"][:, None] * torque(s, e, w, body, gs, ge) / 1.7
    return 90.0 - psi_c - sag + th["cam"][:, None]


def draw(n, rng):
    """Possible real arms: each a different set of the errors nobody has measured."""
    return {"gs": rng.uniform(0.6, 1.7, n), "ge": rng.uniform(0.5, 1.3, n),
            "gw": rng.uniform(0.85, 1.2, n), "sag": rng.uniform(0.0, 8.0, n),
            "cam": rng.uniform(-25.0, 25.0, n)}


def main(out=None):
    rng = np.random.default_rng(SEED)
    body, tw, cfg = body_mod.load(), twin_mod.load(), poses.load()
    th = draw(SAMPLES, rng)
    xs = np.array([m[0] for m in MEASURED])
    ys = np.array([m[1] for m in MEASURED])
    pred = elevation(xs[None, :, :], th, body)
    sigma = np.sqrt(NOISE_DEG ** 2 + 3 * SLACK_DEG ** 2)
    logw = -0.5 * (((pred - ys) / sigma) ** 2).sum(axis=1)
    wts = np.exp(logw - logw.max())
    wts /= wts.sum()
    ess = 1.0 / (wts ** 2).sum()
    mean = {k: float((v * wts).sum()) for k, v in th.items()}
    std = {k: float(np.sqrt(((v - mean[k]) ** 2 * wts).sum())) for k, v in th.items()}
    print(f"{SAMPLES} possible arms drawn; {ess:.0f} effectively agree with the 5 measurements")
    for k in th:
        print(f"  {k:4s} {mean[k]:7.2f} +- {std[k]:.2f}")

    # Where AVI aims: every pose the twin calls safe, looking within 45 degrees of level.
    table = tw.sweep(cfg.soft_limits, step=8.0)
    safe = table[table[:, 6] > 0.5][:, :3]
    keep = rng.choice(len(safe), size=min(1500, len(safe)), replace=False)
    cand = safe[keep]
    # A resample of the agreeing arms, to see where they still disagree.
    pick = rng.choice(SAMPLES, size=4000, p=wts)
    sub = {k: v[pick] for k, v in th.items()}
    p = elevation(cand[None, :, :], sub, body)                 # (4000, cand)
    targets = np.abs(p.mean(axis=0)) <= 45.0
    before = float(np.sqrt(p[:, targets].var(axis=0).mean()))
    print(f"\nWhere AVI aims ({int(targets.sum())} poses), the arms still disagree by "
          f"{before:.1f} deg on average")

    # Only poses the pitch probe can read: looking roughly level, and joints well inside
    # their range, where a probe move is an ordinary move.
    mid = p.mean(axis=0)
    probeable = ((np.abs(mid) <= PROBE_MAX_DEG) & (cand[:, 0] >= 35) & (cand[:, 0] <= 120)
                 & (cand[:, 1] >= 50) & (cand[:, 1] <= 150) & (cand[:, 2] >= 60))
    # Choose probes greedily: each one the pose whose answer would most narrow the
    # disagreement everywhere else (a linear fit to the agreeing arms' predictions).
    chosen, cov = [], np.cov(p, rowvar=False)
    var_noise = sigma ** 2
    for _ in range(PROBES):
        gain = (cov[:, targets] ** 2).sum(axis=1) / (np.diag(cov) + var_noise)
        gain[~probeable] = -1
        if chosen:
            gain[chosen] = -1
        best = int(np.argmax(gain))
        chosen.append(best)
        c = cov[:, best:best + 1]
        cov = cov - (c @ c.T) / (cov[best, best] + var_noise)
    after = float(np.sqrt(np.clip(np.diag(cov)[targets], 0, None).mean()))
    print(f"After measuring these {PROBES}, it would be about {after:.1f} deg:\n")
    rows = []
    for i in chosen:
        s, e, w = cand[i]
        rows.append({"shoulder": round(float(s), 1), "elbow": round(float(e), 1),
                     "wrist": round(float(w), 1),
                     "expected_elevation": round(float(p[:, i].mean()), 1),
                     "spread_now": round(float(p[:, i].std()), 1)})
        print(f"  shoulder {s:5.1f}  elbow {e:5.1f}  wrist {w:5.1f}   expect about "
              f"{p[:, i].mean():+5.1f} deg, unsure by {p[:, i].std():.1f}")
    print("\nMeasure each one twice: once coming from above and once from below, so the "
          "gears' slack shows up instead of hiding in the answer.")
    if out:
        Path(out).write_text(json.dumps({"agreeing_arms": round(ess), "mean": mean, "std": std,
                                         "disagree_now_deg": before,
                                         "disagree_after_deg": after, "probes": rows},
                                        indent=1))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)

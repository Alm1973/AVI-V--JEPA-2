#!/usr/bin/env python3
"""Twin run, no servos: turning to face him from where AVI might be, then gesturing while
it talks. How long the turns take at the arm's measured speed, whether any path or gesture
would hit the desk or itself, and the quick turn face_him really makes (base and wrist
only). Run on the Mac: .venv/bin/python scripts/twin_face_sim.py [out.json]"""
import sys, json, time, itertools
sys.path.insert(0, ".")
import numpy as np
from avi_bot.motion import twin as T, poses, gestures, body as body_mod
from avi_bot.brain import tools as arm_tools
cfg = poses.load(); body = body_mod.load(); tw = T.load()
t0 = time.perf_counter()
table = tw.sweep(cfg.soft_limits, step=8.0)
print(f"sweep: {len(table)} poses, {int(table[:,6].sum())} safe, {time.perf_counter()-t0:.1f}s")
speed = cfg.achievable
starts = {n: poses.get_pose(n) for n in ("ATTENTIVE", "TALL", "OBSERVE", "REST") if n in poses.POSES}
spots = [(az, el) for az in range(-60, 61, 20) for el in (-10, 0, 10, 20, 30)]
rows, gest = [], {g: [0, 0] for g in arm_tools.ARM_GESTURES}
why = {}
for (sname, start), (az, el) in itertools.product(starts.items(), spots):
    target = tw.aim(table, az, el, near=start)
    if target is None:
        rows.append((sname, az, el, None, None, "no pose reaches it")); continue
    tgt = {j: target[j] for j in poses.JOINTS}
    lo, hi = cfg.soft_limits("base_yaw"); tgt["base_yaw"] = max(lo, min(hi, tgt["base_yaw"]))
    secs = max(abs(tgt[j] - start[j]) for j in poses.JOINTS) / speed
    bad = tw.check_path(start, tgt)
    rows.append((sname, az, el, round(secs, 2), round(abs(target["elevation"] - el), 1),
                 bad["why"] if bad else "ok"))
    if bad: continue
    for g in arm_tools.ARM_GESTURES:
        try:
            mv = gestures.make(g)
        except Exception as exc:
            continue
        b = tw.rehearse(tgt, mv)
        gest[g][0] += 1
        if b:
            gest[g][1] += 1
            why.setdefault(g, b["why"])
ok = [r for r in rows if r[5] == "ok"]
print(f"facing: {len(ok)}/{len(rows)} start+spot pairs reachable and safe")
secs = [r[3] for r in ok]
print(f"turn time: median {np.median(secs):.2f}s, 90% {np.percentile(secs,90):.2f}s, max {max(secs):.2f}s (at {speed:.0f} deg/s)")
miss = [r[4] for r in ok]
print(f"aim miss (twin's own model): median {np.median(miss):.1f} deg, max {max(miss):.1f} deg")
for r in rows:
    if r[5] != "ok": print("  blocked:", r)
print("gestures unsafe from a facing pose (unsafe/tried):")
for g, (n, b) in sorted(gest.items(), key=lambda kv: -kv[1][1]):
    print(f"  {g:15s} {b}/{n}" + (f"  e.g. {why[g]}" if g in why else ""))
quick = [abs(az) / body.yaw_gain / speed for az, _ in spots]
print(f"face_him's turn (base and wrist only): median {np.median(quick):.2f}s, max {max(quick):.2f}s")
if len(sys.argv) > 1:
    json.dump({"rows": rows, "gestures": gest}, open(sys.argv[1], "w"))

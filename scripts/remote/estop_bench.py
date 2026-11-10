"""Milestone 2 bench check: firmware v3 stop, acknowledgements and watchdog.

RUN ONLY WITH SERVO POWER SWITCHED OFF and V off. Opening COM5 resets the Uno.
Every P it sends repeats the angles the firmware already reports, except one
sent during the stop, which must be ignored. Nothing here reads a real position:
the angles are what the firmware is outputting.

    python estop_bench.py [COM5]
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.environ["USERPROFILE"], "avi"))
from avi_bot.motion import backends, poses   # noqa: E402

PORT = sys.argv[1] if len(sys.argv) > 1 else "COM5"
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}", flush=True)


def status(be):
    t = time.time()
    be._write("?")
    end = t + 1.5
    while time.time() < end:
        if be.status_at >= t:
            return dict(be.status)
        time.sleep(0.02)
    return None


def stream(be, pose, seconds):
    end = time.time() + seconds
    while time.time() < end:
        be.send(pose)
        time.sleep(0.02)


be = backends.SerialBackend(PORT, poses.load()).open()
s0 = status(be)
check("firmware answers ?", s0 is not None, s0 and s0["version"])
check("firmware is v3", bool(s0) and s0["version"] == "v3")
here = dict(s0["angles"]) if s0 else {j: 90.0 for j in poses.JOINTS}
check("not stopped at start", bool(s0) and s0["estop"] is False)

stream(be, here, 1.0)
check("link ok while streaming", be.link()["ok"], be.link())

t = time.time()
check("E acknowledged", be.estop(), f"{(time.time() - t) * 1000:.0f} ms")
s1 = status(be)
check("status shows the stop", bool(s1) and s1["estop"] is True)

away = dict(here)
j0 = poses.JOINTS[0]
away[j0] = here[j0] + 5.0
stream(be, away, 1.0)
s2 = status(be)
check("P ignored while stopped", bool(s2) and abs(s2["angles"][j0] - here[j0]) < 0.05,
      s2 and s2["angles"])

refused = be.refused
be.home()
time.sleep(0.3)
s3 = status(be)
check("H refused while stopped", be.refused == refused + 1)
check("H did not clear the stop", bool(s3) and s3["estop"] is True)

check("R acknowledged", be.clear_estop())
time.sleep(1.0)
s4 = status(be)
check("no jump after R (old target dropped)",
      bool(s4) and s4["estop"] is False and abs(s4["angles"][j0] - here[j0]) < 0.05,
      s4 and s4["angles"])

stream(be, here, 0.5)
time.sleep(0.8)
s5 = status(be)
check("watchdog reports holding after 500 ms without P", bool(s5) and s5["watchdog"] is True)

be.status_at = time.time() - backends.LINK_LOST_S - 0.1
lost = []
be.on_link = lost.append
be._beat_at = time.time()          # no heartbeat this send: the link looks silent
be.send(here)
check("host notices a silent link", lost == [False] and not be.link()["ok"])

be.close()
print(f"RESULT: {sum(results)} of {len(results)} passed", flush=True)

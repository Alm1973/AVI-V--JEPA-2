"""One look at the scene by the detector, packed for the mind (Phase 4, 2026-11-11).

Labels, places in the picture and numbers only: no frame leaves the body. Each pack
says when its picture was taken and which held view it was, because the mind counts
it as ONE look: it believes a change only after a second, separate look agrees
(avi_home/observed.py). Whether a person is there is left to the senses, which can
tell a poster from a person, so the detector's "person" is not packed.
"""
GLANCE_S = 120.0     # how often the body looks by itself while it holds still
DARK = 45.0          # mean brightness under which not finding a thing says nothing
                     # (at 39 a mug in plain view scored 0.31-0.34: camera_now)
MOST = 12
PRIVATE = ("person",)


def where(x, y):
    """A place in the PICTURE, as words: the same thirds camera_now uses."""
    side = "left" if x < 0.36 else "right" if x > 0.64 else "centre"
    tier = "top" if y < 0.33 else "bottom" if y > 0.67 else "middle"
    return side if tier == "middle" else f"{tier} {side}"


def pack(detections, width, height, at, view, brightness, frames=3):
    """What one look found. `detections` are the detector's steady ones (label, conf,
    cx, cy in pixels); `at` is when the newest of its frames was taken."""
    seen = []
    for d in sorted(detections, key=lambda d: -d["conf"]):
        if d["label"] in PRIVATE or len(seen) >= MOST:
            continue
        x, y = d["cx"] / float(width), d["cy"] / float(height)
        seen.append({"label": d["label"], "where": where(x, y), "x": round(x, 3),
                     "y": round(y, 3), "conf": round(float(d["conf"]), 2)})
    return {"at": round(float(at), 2), "view": view, "seen": seen,
            "dark": float(brightness) < DARK, "light": round(float(brightness)),
            "frames": int(frames)}


def may_glance(sight, view, scanning=False):
    """(go?, why not). A look is only worth recording from a live camera that is
    holding still on a view it can name."""
    if not (sight or {}).get("ok"):
        return False, "the camera isn't giving new pictures"
    if view is None:
        return False, "the camera is moving"
    if scanning:
        return False, "a room scan is running"
    return True, None


def period(env, default=GLANCE_S):
    """Seconds between looks, from V_GLANCE_S: 0 turns them off, and nothing below
    20 s is allowed (the mind counts looks closer than that as one)."""
    try:
        s = float(env.get("V_GLANCE_S", default))
    except (TypeError, ValueError):
        s = default
    return 0.0 if s <= 0 else max(20.0, s)

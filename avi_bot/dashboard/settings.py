"""Small switches that must survive a dashboard restart.

Every restart used to switch latent recording OFF silently: fifteen restarts
on 2026-10-06 meant an afternoon of V-JEPA data that was never taken, and
nothing said so. A switch someone turned on stays on until someone turns it
off.

No heavy imports, so it is testable on the Mac.
"""
import json
import os
import time


def path():
    d = os.path.join(os.environ.get("USERPROFILE", "."), "avi-remote")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "dashboard-settings.json")


def load(p):
    """The saved switches, or {} -- never raises: a broken settings file
    must not stop the robot starting."""
    try:
        with open(p) as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def save(p, key, value):
    """Set one switch, atomically: a crash mid-write leaves the old file."""
    got = load(p)
    got[key] = value
    tmp = p + ".tmp"
    with open(tmp, "w") as f:
        json.dump(got, f, indent=1)
    os.replace(tmp, p)


# A test mode for the hearing log (hearing-debug.log in this folder): it keeps
# what the microphone heard, in his words, which nothing else ever does. So it
# is stored as the time it ends, never as a plain on, and goes off by itself
# 15 minutes after he turns it on. A hand-edited `true` is treated as "on from
# now". Off by default.
HEARING_DEBUG_S = 15 * 60


def set_hearing_debug(p, on, now=None):
    now = time.time() if now is None else now
    save(p, "hearing_debug", now + HEARING_DEBUG_S if on else False)


def hearing_debug(p, now=None):
    """Is the hearing test mode on right now? Switches itself off when due."""
    now = time.time() if now is None else now
    got = load(p).get("hearing_debug")
    if got is True:
        got = now + HEARING_DEBUG_S
        save(p, "hearing_debug", got)
    if isinstance(got, (int, float)) and not isinstance(got, bool) and got > now:
        return True
    if got:
        save(p, "hearing_debug", False)
    return False

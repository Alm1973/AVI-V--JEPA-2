"""The day AVI is born. Until then everything lands in the *-dev stores.

When every check has passed it's marked ready, and from then on "hey V, wake up" is
the moment: live stores, empty memory about him, and the four-week clock starts.
What it gathered in development is set aside, never deleted, and never part of what
it knows. Measurements of its own hardware carry over.
"""
import json
import os
import re
import time

WAKE_UP = re.compile(r"^\W*(hey\W+(?:v|vee|vi|avi)\W+)?(please\W+)?wake\W+up\W*$", re.I)


def path():
    return os.path.join(os.environ.get("USERPROFILE", "."), "avi-remote", "birth.json")


def load(p=None):
    try:
        with open(p or path()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def profile(p=None):
    return "live" if load(p).get("born_at") else "dev"


def ready(p=None):
    state = load(p)
    return bool(state.get("ready")) and not state.get("born_at")


def hears_wake_up(text):
    return bool(WAKE_UP.match(text or ""))


def mark_born(p=None, clock=time.time):
    state = load(p)
    state["born_at"] = clock()
    with open(p or path(), "w") as f:
        json.dump(state, f)
    return state

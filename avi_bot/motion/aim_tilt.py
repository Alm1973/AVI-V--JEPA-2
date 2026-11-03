"""Where the camera really looks, from measuring it: for aiming and for saying so.

body.py is the arm's geometry, and the servos' real angles don't match it. Measuring the
image's roll during base turns (dashboard probe_pitch) gives the camera's real elevation,
and a straight line through five such poses beats the geometry, 8.9 degrees held out
against 15.6. Its gains are NOT fit for the body: they put REST and LOW under the desk. So
they stay here, and forward kinematics, collisions and the twin's checks never see them.

Only trusted inside the box the five poses span. Outside it, the geometry's answer stands.
"""
from . import poses

_UNREAD = object()
_FIT = _UNREAD


def load(config=None):
    """[aim_tilt] from config/joints.toml, cached. None if it isn't there."""
    global _FIT
    if config is not None:
        return (getattr(config, "raw", {}) or {}).get("aim_tilt")
    if _FIT is _UNREAD:
        _FIT = load(poses.load())
    return _FIT


def measured(joints):
    """Degrees above level by the fit, or None outside what was measured."""
    fit = load()
    if fit is None:
        return None
    s, e, w = float(joints["shoulder"]), float(joints["elbow"]), float(joints["wrist"])
    if not (fit["shoulder_min"] <= s <= fit["shoulder_max"]
            and fit["elbow_min"] <= e <= fit["elbow_max"]
            and fit["wrist_min"] <= w <= fit["wrist_max"]):
        return None
    return (fit["offset_deg"] - fit["shoulder_gain"] * s - fit["elbow_gain"] * e
            + fit["wrist_gain"] * w)


def elevation(model, joints):
    """The fit where it was measured, `model`'s geometry everywhere else."""
    got = measured(joints)
    return model.elevation(joints) if got is None else got

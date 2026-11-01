"""A background sense of its own movement: did the picture slide the way the move says?

The servos report nothing, so AVI only knows what it commanded. On 2026-10-31 the
servo power was off and every move still reported fine. Only the camera can tell.
The old per-move check (Arm.check_moves) cost GPU and delayed the move, so it is off.
This is the cheap version: the CPU only (ORB), after the move has finished, in a
thread of its own that never holds the arm.

Pure logic here, with fakes in the tests. The thread, the camera and ORB are in
dashboard/server.py (Arm.feel_loop).

  Watch  sees a move END from the commanded pose, and hands over the picture from
         before it and from after it.
  Feel   holds each finished move against what the body model says the picture
         should have done, and keeps a rolling record per joint.

What counts, and what does not:
  * A move too small to measure is skipped, not counted.
  * A move it cannot measure (dark room, blank wall, too few features) is "can't
    tell". It is never a failure.
  * Size is judged loosely. ORB reads the slide at the image centre and the model
    gives the turn of the view, but looking well above level a base turn slides the
    picture by only cos(elevation) of its angle (horizon.py), and the unmeasured
    link lengths do not enter at all. So it asks whether the picture moved at all
    and whether it moved the expected way. The measured-to-predicted ratio is kept,
    by joint, as the start of learning what each joint really does.
  * A joint's slack can swallow a small move (base_yaw 18 deg, the rest 4:
    motion/backlash.py), so a still picture after such a move says nothing.
"""
import json
import math
import os
import threading
import time
from collections import deque

from avi_bot.motion import backlash as backlash_mod
from avi_bot.motion import poses
from avi_bot.perception import horizon, selfmodel

JOINTS = poses.JOINTS
# The width PX_PER_DEG is in. A measurement made on a smaller picture is scaled to it.
REF_WIDTH = 1280.0
# ORB works on a picture no wider than this (horizon.register's own size).
ORB_WIDTH = 640

# Under this many degrees of view change a move is skipped. ORB repeats to about
# 1.5 deg (40 px: Arm.PERFORM_BACK_PX), and a slide only twice the noise has no
# direction worth judging.
MIN_VIEW_DEG = 3.0
# Under this share of the expected slide, the picture did not move.
DEAD_FRAC = 0.2
# Within this angle (cosine) of the expected direction counts as the right way.
MIN_COS = 0.5
# A still picture only counts against the arm when the move was clearly bigger
# than the joint's slack.
SLACK_MARGIN = 1.5
# This many measured moves in a row that left the picture alone: the arm is not moving.
DEAD_RUN = 4
# Moves kept per joint.
KEEP = 40

# ORB needs a lit room: the daily self-check's floor.
MIN_LIGHT = selfmodel.CHECK_MIN_LIGHT

# Watch: the commanded pose must hold this long before it counts as a picture to
# compare against, and a move ends this long after the pose stops changing.
REST_S = 1.0
SETTLE_S = 0.5
# A move that took longer than this (tracking, a slider drag) is not one move.
MAX_SPAN_S = 20.0
# Under this many degrees a pose has not changed.
STILL_DEG = 0.1

# At most one ORB run this often: it is CPU the rest of the body is also using.
MIN_GAP_S = 2.0

# felt-moves*.jsonl is rotated to its .1 file at this size.
LOG_CAP_BYTES = 2_000_000


def _gap(a, b):
    return max(abs(float(a[j]) - float(b[j])) for j in JOINTS)


class Watch:
    """Sees a move end, from what was commanded.

    A move is the commanded pose changing or a gesture playing. It has ended once
    that has stopped for SETTLE_S, plus the time the servos need to cover the
    jump. Polled about 5 times a second with the pose, whether a gesture is playing,
    the pose actually being sent (breathing included) and the latest picture,
    which is only held on to: nothing is decoded here.
    """

    def __init__(self, speed_deg_s=27.0, settle_s=SETTLE_S, rest_s=REST_S,
                 max_span_s=MAX_SPAN_S):
        self.speed = max(1.0, float(speed_deg_s))
        self.settle_s = settle_s
        self.rest_s = rest_s
        self.max_span_s = max_span_s
        self.reset()

    def reset(self):
        """Someone else is using the arm (a survey, babbling, a pause): forget
        any move under way and start again from the next still moment."""
        self.rest = None         # (pose, shot) from a still moment
        self._target = None
        self._quiet_since = None
        self._began = None
        self._ready_at = None

    def poll(self, now, target, busy, sent, shot):
        """Returns ((pose, shot) before, (pose, shot) after) when a move has just
        settled, else None."""
        if self._target is None:
            self._target, self._quiet_since = dict(target), now
            return None
        jump = _gap(target, self._target)
        self._target = dict(target)
        if busy or jump > STILL_DEG:
            if self._began is None:
                self._began = now
            self._ready_at = max(self._ready_at or 0.0,
                                 now + jump / self.speed + self.settle_s)
            self._quiet_since = None
            return None
        if self._ready_at is not None:
            if now < self._ready_at:
                return None
            out = None
            if self.rest is not None and now - self._began <= self.max_span_s:
                out = (self.rest, (dict(sent), shot))
            self._began = self._ready_at = None
            self.rest = (dict(sent), shot)
            self._quiet_since = now
            return out
        if self._quiet_since is None:
            self._quiet_since = now
        elif now - self._quiet_since >= self.rest_s:
            self.rest = (dict(sent), shot)
        return None


class Feel:
    """Each finished move held against what the body model expects."""

    def __init__(self, body, slack=None, clock=time.time):
        self.body = body
        self.slack = dict(backlash_mod.SLACK_DEG if slack is None else slack)
        self.clock = clock
        self.moves = 0                 # moves big enough to count
        self.skipped = 0               # too small
        self.dead_run = 0
        self.not_moving = False
        self.last_at = None            # the last move it could measure
        self.record = {j: deque(maxlen=KEEP) for j in JOINTS}
        # The thread adds, the web page and the mind read.
        self._lock = threading.Lock()

    # --- what a move should have done --------------------------------------
    def expect(self, before, after):
        """{"joint", "deg", "px": (dx, dy), "delta"} for a move, or None when
        it is too small to measure (or there is no body model). `px` is how far
        the content should slide; `delta` is the dominant joint's own change."""
        if self.body is None:
            return None
        try:
            daz, del_ = self.body.view_change(before, after)
        except (KeyError, TypeError, ValueError):
            return None
        deg = math.hypot(daz, del_)
        if deg < MIN_VIEW_DEG:
            return None
        joint, size = None, 0.0
        for j in JOINTS:
            if abs(float(after[j]) - float(before[j])) < 1e-6:
                continue
            part = math.hypot(*self.body.view_change(
                before, dict(before, **{j: after[j]})))
            if joint is None or part > size:
                joint, size = j, part
        if joint is None:
            return None
        dx, dy = selfmodel.predicted_px(self.body, before, after)
        return {"joint": joint, "deg": deg, "px": (dx, dy),
                "delta": float(after[joint]) - float(before[joint])}

    def worth(self, before, after):
        """Is this move big enough to spend a measurement on?"""
        return self.expect(before, after) is not None

    # --- a finished move ---------------------------------------------------
    def add(self, before, after, measured=None, why=None, at=None):
        """One finished move: the poses, and the slide ORB read in pixels as
        (dx, dy), or None when it could not. Returns the row to log, or None
        when the move was too small. row["event"] is "arm_not_moving" or
        "arm_moving_again" on the move that changes that, else None."""
        exp = self.expect(before, after)
        if exp is None:
            self.skipped += 1
            return None
        at = self.clock() if at is None else float(at)
        joint, (px, py) = exp["joint"], exp["px"]
        row = {"at": round(at, 1), "joint": joint, "deg": round(exp["deg"], 1),
               "pred": [round(px), round(py)], "meas": None, "ratio": None,
               "verdict": "cant_tell", "dead": False, "why": None,
               "event": None}
        if measured is None:
            row["why"] = why or "no measurement"
        else:
            mx, my = float(measured[0]), float(measured[1])
            want, got = math.hypot(px, py), math.hypot(mx, my)
            row["meas"] = [round(mx), round(my)]
            if got < DEAD_FRAC * want:
                if abs(exp["delta"]) < SLACK_MARGIN * self.slack.get(joint, 0.0):
                    row["why"] = "within the joint's slack"
                else:
                    row["verdict"], row["dead"] = "disagreed", True
                    row["ratio"] = round((mx * px + my * py) / (want * want), 2)
            else:
                row["ratio"] = round((mx * px + my * py) / (want * want), 2)
                cos = (mx * px + my * py) / (got * want)
                row["verdict"] = "agreed" if cos >= MIN_COS else "disagreed"
        with self._lock:
            self.moves += 1
            if measured is not None:
                self.last_at = at
            self.record[joint].append((row["verdict"], row["ratio"]))
            row["event"] = self._run(row)
        return row

    def _run(self, row):
        """Count moves in a row that left the picture alone."""
        if row["dead"]:
            self.dead_run += 1
        elif row["verdict"] != "cant_tell":
            self.dead_run = 0
        was, self.not_moving = self.not_moving, self.dead_run >= DEAD_RUN
        if self.not_moving and not was:
            return "arm_not_moving"
        if was and not self.not_moving:
            return "arm_moving_again"
        return None

    # --- what it reports ---------------------------------------------------
    def summary(self):
        with self._lock:
            return self._summary()

    def _summary(self):
        by_joint, agreed, disagreed, cant = {}, 0, 0, 0
        for j in JOINTS:
            rows = list(self.record[j])
            if not rows:
                continue
            a = sum(1 for v, _ in rows if v == "agreed")
            d = sum(1 for v, _ in rows if v == "disagreed")
            ratios = sorted(r for v, r in rows if r is not None)
            by_joint[j] = {"agreed": a, "disagreed": d,
                           "cant_tell": len(rows) - a - d,
                           "ratio": ratios[len(ratios) // 2] if ratios else None}
            agreed, disagreed, cant = agreed + a, disagreed + d, cant + len(rows) - a - d
        judged = agreed + disagreed
        return {"moves": self.moves, "skipped": self.skipped,
                "agreed": agreed, "disagreed": disagreed, "cant_tell": cant,
                "judged": judged,
                "agree_rate": round(agreed / judged, 2) if judged else None,
                "by_joint": by_joint, "dead_run": self.dead_run,
                "not_moving": self.not_moving, "last_at": self.last_at}

    def brief(self):
        """For the mind: a few numbers, no more."""
        s = self.summary()
        out = {"moves": s["moves"], "not_moving": s["not_moving"],
               "dead_run": s["dead_run"], "last_at": s["last_at"]}
        if s["judged"]:
            out["agreed"] = f"{s['agreed']} of {s['judged']}"
        return out


# --- the picture, with the decoder and ORB handed in --------------------------
def slide(shot_a, shot_b, decode, register, min_light=MIN_LIGHT):
    """How far the content slid between two pictures, in PX_PER_DEG's pixels.

    `shot` is (jpeg, sequence number); `decode` turns a jpeg into a grey picture
    no wider than ORB_WIDTH, `register` is horizon.register. Returns
    ((dx, dy), None), or (None, why) for "can't tell": no new picture (a frozen
    stream looks exactly like an arm that did not move), a dark room, or a view
    ORB cannot read."""
    (ja, sa), (jb, sb) = shot_a, shot_b
    if ja is None or jb is None:
        return None, "no picture"
    if sa == sb:
        return None, "no new picture"
    a, b = decode(ja), decode(jb)
    if a is None or b is None:
        return None, "could not decode"
    if min(float(a.mean()), float(b.mean())) < min_light:
        return None, "dark"
    try:
        reg = register(a, b)
    except horizon.NotMeasurable as exc:
        return None, str(exc)[:40]
    k = REF_WIDTH / float(a.shape[1])
    return (reg["dx_px"] * k, reg["dy_px"] * k), None


# --- the log: numbers only ----------------------------------------------------
def log_row(path, row, before, after, cap=LOG_CAP_BYTES):
    """Append one move to a jsonl file, rotating it to `path`.1 at `cap` bytes
    so it cannot grow without end. No pictures, only numbers."""
    rec = dict(row, ts=round(time.time(), 1),
               before={j: round(float(before[j]), 1) for j in JOINTS},
               after={j: round(float(after[j]), 1) for j in JOINTS})
    try:
        if os.path.getsize(path) >= cap:
            os.replace(path, path + ".1")
    except OSError:
        pass
    with open(path, "a") as f:
        f.write(json.dumps(rec) + "\n")

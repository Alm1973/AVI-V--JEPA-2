"""A small copy of AVI's own decisions, to spend fewer thoughts.

Most moments call for nothing. This learns from the Mind's past decisions which
ones those are, and answers "nothing to do" locally. It only ever saves a thought:
it can't decide to act. It keeps sending a share of even the obvious moments to
the real Mind, so it can't quietly teach itself that waiting is always right.
"""
import random

import numpy as np

MIN_SAMPLES = 150
EXPLORE = 0.2              # share of "obvious" moments still sent to the Mind
SURE = 0.9                 # how sure it has to be that nothing's needed
MIN_ACCURACY = 0.8         # on held-out decisions, or it stays out of the way
FIELDS = ("hour_sin", "hour_cos", "weekend", "here", "minutes_here", "lying",
          "eyes_closed", "lights", "faces", "looking", "voices_recent",
          "since_spoke_min", "last_reward")


def vector(f):
    hour = float(f.get("hour", 0)) * 2 * np.pi / 24.0
    return [1.0, np.sin(hour), np.cos(hour), f.get("weekend", 0), f.get("here", 0),
            min(f.get("minutes_here", 0.0), 480.0) / 480.0, f.get("lying", 0),
            f.get("eyes_closed", 0), f.get("lights", 0), min(f.get("faces", 0), 3),
            f.get("looking", 0), f.get("voices_recent", 0),
            min(f.get("since_spoke_min", 9999.0), 480.0) / 480.0,
            f.get("last_reward", 0.0)]


def _fit(x, y, steps=400, rate=0.3, ridge=1e-3):
    w = np.zeros(x.shape[1])
    for _ in range(steps):
        p = 1.0 / (1.0 + np.exp(-np.clip(x @ w, -30, 30)))
        w -= rate * (x.T @ (p - y) / len(y) + ridge * w)
    return w


class Copy:
    def __init__(self, rng=None):
        self.w = None
        self.accuracy = None
        self.n = 0
        self.rng = rng or random.Random()

    def fit(self, decisions):
        """decisions: [(ts, trigger, features, acted)]. Learns P(the Mind acts)."""
        self.n = len(decisions)
        if self.n < MIN_SAMPLES:
            self.w, self.accuracy = None, None
            return self
        x = np.array([vector(d[2]) for d in decisions], dtype=float)
        y = np.array([float(d[3]) for d in decisions])
        cut = int(self.n * 0.8)      # the most recent fifth is held out
        w = _fit(x[:cut], y[:cut])
        p = 1.0 / (1.0 + np.exp(-np.clip(x[cut:] @ w, -30, 30)))
        self.accuracy = float(((p >= 0.5) == (y[cut:] >= 0.5)).mean())
        self.w = _fit(x, y)
        return self

    def p_act(self, features):
        if self.w is None:
            return None
        z = float(np.array(vector(features)) @ self.w)
        return 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))

    def should_skip(self, features):
        """True to answer "nothing to do" without spending a thought."""
        if self.w is None or (self.accuracy or 0.0) < MIN_ACCURACY:
            return False
        if self.p_act(features) > 1.0 - SURE:
            return False
        return self.rng.random() >= EXPLORE

    def save(self):
        return {"w": None if self.w is None else [float(v) for v in self.w],
                "accuracy": self.accuracy, "n": self.n}

    @classmethod
    def load(cls, data, rng=None):
        out = cls(rng=rng)
        if data and data.get("w"):
            out.w = np.array(data["w"])
            out.accuracy = data.get("accuracy")
            out.n = data.get("n", 0)
        return out

"""Hand shapes AVI found by itself, and what tends to follow them.

Hand vectors are grouped by shape into `gesture_1`, `gesture_2`. What each one
means is learned from what happens next, and only counted if it holds up on days
it hasn't seen.
"""
from collections import Counter

import numpy as np

SAME = 0.92                # cosine to count as the same hand shape
MIN_SEEN = 8               # a shape seen less than this isn't reported
FOLLOW_S = 60.0


def _unit(x):
    x = np.asarray(x, dtype=float)
    return x / max(np.linalg.norm(x), 1e-9)


class Shapes:
    def __init__(self):
        self.centres = []
        self.counts = []
        self.seen_at = []

    def add(self, ts, vector):
        v = _unit(vector)
        if self.centres:
            sims = np.array(self.centres) @ v
            best = int(np.argmax(sims))
            if sims[best] >= SAME:
                n = self.counts[best]
                self.centres[best] = _unit(self.centres[best] * n + v)
                self.counts[best] = n + 1
                self.seen_at[best].append(ts)
                return best
        self.centres.append(v)
        self.counts.append(1)
        self.seen_at.append([ts])
        return len(self.centres) - 1

    def fit(self, rows):
        """rows: [[ts, *vector]]."""
        for row in rows:
            self.add(row[0], row[1:])
        return self

    def known(self):
        return [i for i, n in enumerate(self.counts) if n >= MIN_SEEN]


def followed_by(times, events, window=FOLLOW_S):
    """What tends to come within `window` seconds after these moments."""
    out = Counter()
    for t in times:
        kinds = {k for ts, k, _ in events if 0 < ts - t <= window}
        out.update(kinds)
    return out


def holds_up(times, events, split_ts):
    """Does what followed this shape before `split_ts` follow it after, more than
    it follows random moments? Returns (hit rate, base rate) or None."""
    early = [t for t in times if t < split_ts]
    late = [t for t in times if t >= split_ts]
    if len(early) < 3 or len(late) < 3:
        return None
    usual = followed_by(early, events).most_common(1)
    if not usual:
        return None
    kind = usual[0][0]
    hits = sum(any(0 < ts - t <= FOLLOW_S and k == kind for ts, k, _ in events)
               for t in late)
    span = [e[0] for e in events if e[0] >= split_ts]
    if not span:
        return None
    grid = np.linspace(min(span), max(span), 50)
    base = sum(any(0 < ts - t <= FOLLOW_S and k == kind for ts, k, _ in events)
               for t in grid) / 50.0
    return hits / len(late), base


def summary(shapes, events):
    out = []
    for rank, i in enumerate(sorted(shapes.known(), key=lambda i: -shapes.counts[i])):
        follow = followed_by(shapes.seen_at[i], events).most_common(2)
        out.append({"name": f"gesture_{rank + 1}", "seen": shapes.counts[i],
                    "followed_by": [k for k, _ in follow]})
    return out

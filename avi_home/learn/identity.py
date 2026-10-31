"""Who's who, with no names and no labels.

The same face followed across frames gives free "same person" pairs. From those:
a small linear projection fitted to his faces in his lighting (it shrinks what
varies within one person), then clustering. The clusters are `person_A`, and AVI
can ask him who they are. That's a name, not a training label: the grouping has
already happened.

False identity is measured apart from accuracy: two tracks in one cluster are
fine, but one track split across clusters means it can't tell.
"""
import numpy as np

SAME = 0.55                # cosine in the projected space to join a cluster
MIN_FRAMES = 3             # a track shorter than this isn't trusted yet


def _unit(x):
    n = np.linalg.norm(x, axis=-1, keepdims=True)
    return x / np.maximum(n, 1e-9)


def by_track(rows):
    """rows: [[ts, track, *vector]] -> {track: array of unit vectors}."""
    out = {}
    for row in rows:
        out.setdefault(int(row[1]), []).append(row[2:])
    return {t: _unit(np.asarray(v, dtype=float)) for t, v in out.items()}


def fit_projection(tracks, keep=64, ridge=1e-3):
    """Whitens what varies within a track, so what's left tells people apart."""
    usable = [v for v in tracks.values() if len(v) >= 2]
    if not usable:
        return None
    within = np.concatenate([v - v.mean(axis=0) for v in usable])
    dim = within.shape[1]
    cov = within.T @ within / max(1, len(within)) + ridge * np.eye(dim)
    values, vectors = np.linalg.eigh(cov)
    keep = min(keep, dim)
    return vectors[:, :keep] / np.sqrt(values[:keep])[:, None].T


def project(vectors, proj):
    return _unit(vectors @ proj) if proj is not None else _unit(vectors)


class People:
    def __init__(self):
        self.proj = None
        self.centres = []          # unit vectors in projected space
        self.counts = []

    def fit(self, rows):
        tracks = by_track(rows)
        self.proj = fit_projection(tracks)
        self.centres, self.counts = [], []
        for _, v in sorted(tracks.items()):
            if len(v) < MIN_FRAMES:
                continue
            self._add(project(v, self.proj).mean(axis=0), len(v))
        return self

    def _add(self, vec, n):
        vec = _unit(vec)
        if self.centres:
            sims = np.array(self.centres) @ vec
            best = int(np.argmax(sims))
            if sims[best] >= SAME:
                total = self.counts[best] + n
                self.centres[best] = _unit(
                    (self.centres[best] * self.counts[best] + vec * n) / total)
                self.counts[best] = total
                return best
        self.centres.append(vec)
        self.counts.append(n)
        return len(self.centres) - 1

    def who(self, vector):
        """(cluster index, similarity), or (None, 0)."""
        if not self.centres:
            return None, 0.0
        v = project(np.asarray([vector], dtype=float), self.proj)[0]
        sims = np.array(self.centres) @ v
        best = int(np.argmax(sims))
        return (best, float(sims[best])) if sims[best] >= SAME else (None, float(sims[best]))

    def name(self, index):
        order = sorted(range(len(self.counts)), key=lambda i: -self.counts[i])
        rank = order.index(index)
        return "person_" + chr(ord("A") + rank) if rank < 26 else f"person_{rank}"

    def summary(self):
        order = sorted(range(len(self.counts)), key=lambda i: -self.counts[i])
        return [{"name": self.name(i), "frames": self.counts[i]} for i in order]

    def split_rate(self, rows):
        """How often one tracked face lands in more than one cluster. This is
        the false-identity number: 0 is what it should be."""
        split = total = 0
        for _, v in by_track(rows).items():
            if len(v) < MIN_FRAMES:
                continue
            total += 1
            seen = {self.who(x)[0] for x in v}
            split += len(seen) > 1
        return split / total if total else None

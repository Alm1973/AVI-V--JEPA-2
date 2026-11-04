"""Who has been here before, live, so V knows the moment someone new walks in.

Shaurya asked (2026-11-03): whenever V sees someone new in his room it should
introduce itself and get to know them. The nightly identity model
(avi_home/learn/identity.py) only clusters once a day, which is far too late to
say hello, so this keeps a small gallery of every face seen and fires
`new_person` the first time a face matches nobody in it.

Numbers only: each person is the mean of their SFace vectors, never a picture.
A face is judged only after one track of it has been seen MIN_LOOKS times and
those looks agree with each other, so a blur or a half-turned head doesn't
become a "new person". Shaurya being greeted as a stranger is a false belief,
so every face already in the senses store is learned silently at startup.
"""
import math

from avi_bot.senses.events import Event

# OpenCV's published SFace threshold: cosine >= 0.363 is the same person.
MATCH = 0.363
MIN_LOOKS = 3               # one track seen this many times before it's judged
TRACK_GAP_S = 10.0          # a track not seen this long is dropped unjudged
IN_VIEW_S = 5.0             # seen this recently = in view now
MAX_PEOPLE = 200
MAX_WEIGHT = 50             # a centre keeps adapting to new lighting past this


def _unit(v):
    n = math.sqrt(sum(x * x for x in v)) or 1e-9
    return [x / n for x in v]


def _cos(a, b):
    return sum(x * y for x, y in zip(a, b))


def _mean(vectors):
    return _unit([sum(col) / len(vectors) for col in zip(*vectors)])


def name_of(pid):
    return f"face_{pid}"


class Faces:
    def __init__(self, saved=None):
        saved = saved or {}
        self.people = [dict(p) for p in saved.get("people", [])]
        self.next_id = int(saved.get("next_id", 1 + max(
            [p["id"] for p in self.people], default=0)))
        self.tracks = {}        # track -> {"looks": [...], "ts", "person"}

    def saved(self):
        return {"next_id": self.next_id, "people": self.people}

    def _best(self, vec):
        best, sim = None, -1.0
        for p in self.people:
            s = _cos(p["centre"], vec)
            if s > sim:
                best, sim = p, s
        return best, sim

    def _update(self, person, vec, ts):
        w = min(person["n"], MAX_WEIGHT)
        person["centre"] = _unit([(c * w + v) / (w + 1)
                                  for c, v in zip(person["centre"], vec)])
        person["n"] += 1
        person["last"] = ts

    def seen(self, ts, track, vector):
        """One look at one tracked face. Returns a `new_person` Event the first
        time a face matches nobody known, else None."""
        vec = _unit(vector)
        self.tracks = {t: s for t, s in self.tracks.items()
                       if ts - s["ts"] <= TRACK_GAP_S}
        t = self.tracks.setdefault(track, {"looks": [], "ts": ts, "person": None})
        t["ts"] = ts
        if t["person"] is not None:
            person = self._by_id(t["person"])
            if person is not None and _cos(person["centre"], vec) >= MATCH:
                self._update(person, vec, ts)
            return None
        t["looks"].append(vec)
        if len(t["looks"]) < MIN_LOOKS:
            return None
        looks = t["looks"]
        if min(_cos(a, b) for i, a in enumerate(looks) for b in looks[i + 1:]) < MATCH:
            # The looks disagree (two people swapped boxes, or a bad crop).
            # Keep the latest few and judge again later.
            t["looks"] = t["looks"][-(MIN_LOOKS - 1):]
            return None
        centre = _mean(looks)
        best, sim = self._best(centre)
        if best is not None and sim >= MATCH:
            t["person"] = best["id"]
            for v in t["looks"]:
                self._update(best, v, ts)
            t["looks"] = []
            return None
        person = {"id": self.next_id, "centre": centre, "n": len(t["looks"]),
                  "first": ts, "last": ts}
        self.next_id += 1
        self.people.append(person)
        if len(self.people) > MAX_PEOPLE:
            self.people.sort(key=lambda p: -p["n"])
            self.people = self.people[:MAX_PEOPLE]
        t["person"] = person["id"]
        t["looks"] = []
        return Event(ts, "new_person", {
            "person": name_of(person["id"]),
            "closest_known": round(sim, 2) if best is not None else None,
            "people_known_before": len(self.people) - 1})

    def _by_id(self, pid):
        for p in self.people:
            if p["id"] == pid:
                return p
        return None

    def in_view(self, now):
        """Names of the known people whose faces were seen in the last few seconds."""
        return sorted({name_of(s["person"]) for s in self.tracks.values()
                       if s["person"] is not None and now - s["ts"] <= IN_VIEW_S})

    def learn_quietly(self, rows):
        """Past face vectors [[ts, track, *vector]], oldest first: everyone in them
        becomes known with no event. Run at startup, so nobody already seen is
        greeted as new after a restart or a deploy."""
        for row in rows:
            self.seen(row[0], ("past", int(row[1])), row[2:])
        self.tracks = {}
        return self

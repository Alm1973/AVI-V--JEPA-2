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
MAX_LOOKS = 8               # other looks kept per person: his face from the bed, at night
OWNER_LATELY_S = 900.0      # a "new" face this soon after him is likely him, half-turned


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
            s = max([_cos(p["centre"], vec)] + [_cos(c, vec) for c in p.get("also", [])])
            if s > sim:
                best, sim = p, s
        return best, sim

    def owner(self):
        """Whose room it is: the face seen most, by far the most (Shaurya)."""
        return max(self.people, key=lambda p: p["n"], default=None)

    def merge(self, face, into):
        """face_8 is really face_1 (he said "it's me"): face_8's look joins face_1's
        others, so his face from the bed or in the dark is him next time, and face_8
        is gone. Returns what happened, for the tool's answer."""
        src, dst = self._by_name(face), self._by_name(into)
        if src is None or dst is None or src is dst:
            return {"error": f"no such pair: {face}, {into}",
                    "known": [name_of(p["id"]) for p in self.people][:20]}
        dst["also"] = (dst.get("also", []) + [src["centre"]] + src.get("also", []))[-MAX_LOOKS:]
        dst["n"] += src["n"]
        dst["last"] = max(dst.get("last", 0), src.get("last", 0))
        self.people.remove(src)
        for t in self.tracks.values():
            if t["person"] == src["id"]:
                t["person"] = dst["id"]
        return {"merged": face, "into": into, "looks": 1 + len(dst["also"])}

    def _by_name(self, name):
        try:
            return self._by_id(int(str(name).rsplit("_", 1)[-1]))
        except ValueError:
            return None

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
            if person is not None and max([_cos(person["centre"], vec)] + [
                    _cos(c, vec) for c in person.get("also", [])]) >= MATCH:
                if _cos(person["centre"], vec) >= MATCH:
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
        owner = self.owner()
        owner_ago = round(ts - owner["last"], 1) if owner is not None else None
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
            "people_known_before": len(self.people) - 1,
            # Seen this many seconds ago, the room's owner: a "new" face right after
            # him was him on his bed, asked his name twice (2026-11-06).
            **({"his_face": name_of(owner["id"]), "him_seconds_ago": owner_ago}
               if owner is not None and owner_ago is not None else {})})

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

"""What V has observed, in separate layers (Phase 4, plan 4.6; 2026-11-11).

Raw pictures never leave the body and are never stored. What reaches here is kept in
layers that are not allowed to stand in for each other:

  observations   what one sense reported at one moment. Three kinds:
                   detection    an entity the detector named, and where in the picture
                   event        something the body's senses reported happening
                   description  the vision model's words about one frame
  env_changes    a hypothesis that something changed: "maybe" after one look,
                 "confirmed" once it has been seen again, "dismissed" when the next
                 look contradicts it, "lapsed" when nobody looked again in time
  env_beliefs    what V believes is there now. Written ONLY when a change is confirmed.

Every row carries its source, its time and a confidence. The rule that matters: one
look is never certainty. A single frame, however sure the detector was, opens a
"maybe"; it takes a second, separate look (APART_S later, so it cannot be the same
frame read twice) to make it a belief. A look that disagrees dismisses the maybe, and
a subject that keeps flickering needs more looks, not fewer. The body's senses events
(arrived, left, the lights) were already held over seconds of frames there, so one of
those counts as confirmed.

Words made from this say how it is known: "maybe" for one look, the number of looks
and how long ago for the rest, and a belief not looked at lately is worded as the past.
"""
import json
import math
import time

# source: (the most one report from it can be trusted, on its own)
SOURCES = {"senses": 0.9, "detector": 0.8, "vlm": 0.4}
CONFIRM_LOOKS = 2        # separate looks before a change is believed
MAX_LOOKS = 4            # the most a flickering subject is asked for
APART_S = 20.0           # looks closer together than this are one look
WINDOW_S = 1800.0        # a maybe not seen again within this lapses
FLAKY_S = 3600.0         # dismissals this recent make a subject need more looks
STALE_S = 60.0           # a report about a picture older than this is not used
BASELINE_S = 600.0       # what turns up this soon after a view is first seen is how
                         # the room already was, not a change
MOVED = 0.15             # of the picture: closer than this is the same place
ABSENT = 0.5             # how much one look that doesn't find a thing says it's gone
CAP = 0.95
HALF_LIFE_S = 6 * 3600.0     # a belief nobody has looked at loses half its confidence in this
CHANGES_S = 6 * 3600.0       # how far back changes are worth telling
KEEP_S = 7 * 86400.0         # observations older than this are dropped
# A confirmed change that is worth a thought of its own (his decision, 2026-11-12: it
# should wake V, and visual noise should not). Everything else waits for the next thought.
WAKE_CONF = 0.7          # less sure than this: not worth waking for
WAKE_MOVED = 0.3         # of the picture: a smaller move is a nudge, not news
WAKE_SUBJECT_S = 1800.0  # one wake about the same thing in this long
WAKE_HOUR = 4            # and this many wakes an hour in all
GONE = "gone"
# Whether a person is there is the senses' call (it knows a poster from a person, and
# who is at the desk is the state line's to say). The detector's "person" is not kept.
PRIVATE = ("person", "man", "woman", "boy", "girl", "face", "people")
EVENTS = {"arrived": ("someone at the desk", "yes"), "left": ("someone at the desk", "no"),
          "lights_on": ("the lights", "on"), "lights_off": ("the lights", "off"),
          "camera_lost": ("the camera", "lost"), "camera_back": ("the camera", "back")}

_BELIEF = ("view", "subject", "value", "confidence", "source", "first_seen", "last_seen",
           "looks", "detail")
_CHANGE = ("id", "view", "subject", "old", "new", "state", "looks", "first_ts", "last_ts",
           "confidence", "source", "baseline", "detail")
_OBS = ("id", "ts", "kind", "subject", "value", "confidence", "source", "view", "detail")


def _ago(now, ts):
    s = max(0.0, now - (ts or now))
    return ("just now" if s < 60 else f"{s / 60:.0f} min ago" if s < 5400
            else f"{s / 3600:.0f} h ago" if s < 2 * 86400 else f"{s / 86400:.0f} days ago")


def _both(a, b):
    """Two independent reports that agree."""
    return min(CAP, 1.0 - (1.0 - a) * (1.0 - b))


def _loads(text):
    try:
        return json.loads(text) if text else {}
    except ValueError:
        return {}


def _same_place(value, detail, other_value, other_detail):
    if GONE in (value, other_value):
        return value == other_value
    a, b = detail or {}, other_detail or {}
    if all(k in d for d in (a, b) for k in ("x", "y")):
        return math.hypot(a["x"] - b["x"], a["y"] - b["y"]) < MOVED
    return value == other_value


def phrase(change):
    """One change in plain words, with no claim about how sure."""
    s, old, new = change["subject"], change.get("old"), change["new"]
    if s == "someone at the desk":
        return "someone came to the desk" if new == "yes" else "whoever was at the desk left"
    if s == "the lights":
        return f"the lights went {new}"
    if s == "the camera":
        return ("your camera stopped giving pictures" if new == "lost"
                else "your camera came back")
    if new == GONE:
        return f"the {s} is gone from the {old} of your view"
    if old is None:
        return f"a {s} turned up at the {new} of your view"
    if old == GONE:
        return f"the {s} is back, at the {new} of your view"
    return f"the {s} moved from the {old} to the {new} of your view"


class Observed:
    def __init__(self, memory, clock=time.time):
        self.memory = memory
        self.clock = clock

    # --- the raw record -----------------------------------------------------
    def record(self, kind, subject, value, confidence, source, at=None, view="", detail=None):
        """One thing one sense reported at one moment. Never a belief by itself."""
        at = self.clock() if at is None else float(at)
        cur = self.memory._exec(
            "INSERT INTO observations (ts, kind, subject, value, confidence, source, view, "
            "detail) VALUES (?,?,?,?,?,?,?,?)",
            (at, kind, str(subject or "")[:120], str(value or "")[:400],
             round(min(float(confidence), SOURCES.get(source, 0.5)), 3), source, view or "",
             json.dumps(detail) if detail else None))
        return cur.lastrowid

    def observations(self, since=0.0, kind=None, limit=200):
        where, args = "ts >= ?", [float(since)]
        if kind:
            where += " AND kind = ?"
            args.append(kind)
        rows = self.memory._all(
            f"SELECT {', '.join(_OBS)} FROM observations WHERE {where} ORDER BY ts DESC, "
            "id DESC LIMIT ?", (*args, int(limit)))
        return [dict(zip(_OBS, r), detail=_loads(r[-1])) for r in rows]

    def prune(self, now=None):
        now = self.clock() if now is None else now
        return self.memory._exec("DELETE FROM observations WHERE ts < ?", (now - KEEP_S,)).rowcount

    # --- beliefs and the hypotheses that feed them --------------------------
    def belief(self, view, subject):
        r = self.memory._all(
            f"SELECT {', '.join(_BELIEF)} FROM env_beliefs WHERE view = ? AND subject = ?",
            (view or "", subject))
        return dict(zip(_BELIEF, r[0]), detail=_loads(r[0][-1])) if r else None

    def beliefs(self, view=None, now=None):
        """What it believes is there, each with its confidence as of now: a belief
        nobody has looked at since loses confidence with time."""
        now = self.clock() if now is None else now
        rows = self.memory._all(
            f"SELECT {', '.join(_BELIEF)} FROM env_beliefs"
            + (" WHERE view = ?" if view is not None else "") + " ORDER BY last_seen DESC",
            (view,) if view is not None else ())
        out = []
        for r in rows:
            b = dict(zip(_BELIEF, r), detail=_loads(r[-1]))
            b["now"] = round(b["confidence"] * 0.5 ** (max(0.0, now - b["last_seen"]) / HALF_LIFE_S), 3)
            out.append(b)
        return out

    def _changes(self, where, args=()):
        rows = self.memory._all(
            f"SELECT {', '.join(_CHANGE)} FROM env_changes WHERE {where}", args)
        return [dict(zip(_CHANGE, r), detail=_loads(r[-1])) for r in rows]

    def _maybe(self, view, subject):
        got = self._changes("view = ? AND subject = ? AND state = 'maybe' ORDER BY id DESC",
                            (view or "", subject))
        return got[0] if got else None

    def _close(self, change, state):
        self.memory._exec("UPDATE env_changes SET state = ? WHERE id = ?", (state, change["id"]))

    def expire(self, now=None):
        """A maybe nobody looked at again in time is let go: it never became a belief."""
        now = self.clock() if now is None else now
        return self.memory._exec("UPDATE env_changes SET state = 'lapsed' WHERE state = 'maybe' "
                                 "AND last_ts < ?", (now - WINDOW_S,)).rowcount

    def need(self, view, subject, now=None):
        """Separate looks a change of this subject needs. One that was contradicted
        lately has earned doubt: each recent dismissal asks for one more."""
        now = self.clock() if now is None else now
        flaky = self.memory._all(
            "SELECT count(*) FROM env_changes WHERE view = ? AND subject = ? AND "
            "state = 'dismissed' AND last_ts >= ?", (view or "", subject, now - FLAKY_S))[0][0]
        return min(MAX_LOOKS, CONFIRM_LOOKS + flaky)

    def _first_look(self, view, at):
        """When this view was first looked at (kept): what is found right after is
        how the room already was."""
        views = self.memory.get("observed_views") or {}
        if view not in views:
            views[view] = at
            self.memory.put("observed_views", views)
        return views[view]

    def look(self, subject, value, confidence, source, at=None, view="", detail=None,
             sure=False):
        """One look at one subject. Returns {"state": same | maybe | confirmed,
        "change": the hypothesis it touched, or None}.

        `sure` is for a report its source already held over time (the senses' events):
        it is believed at once. Nothing from a single frame may pass it."""
        at = self.clock() if at is None else float(at)
        view = view or ""
        confidence = min(float(confidence), SOURCES.get(source, 0.5))
        self.expire(at)
        b, open_ = self.belief(view, subject), self._maybe(view, subject)
        seen_as_believed = (b is not None and _same_place(value, detail, b["value"], b["detail"])) \
            or (b is None and value == GONE)
        if seen_as_believed:
            if open_:
                self._close(open_, "dismissed")     # it looked changed once; it isn't
            if b is not None:
                again = at - b["last_seen"] >= APART_S
                self.memory._exec(
                    "UPDATE env_beliefs SET last_seen = ?, looks = looks + ?, confidence = ? "
                    "WHERE view = ? AND subject = ?",
                    (max(at, b["last_seen"]), int(again),
                     _both(b["confidence"], confidence) if again else b["confidence"],
                     view, subject))
            return {"state": "same", "change": None}
        if open_ and not _same_place(value, detail, open_["new"], open_["detail"]):
            self._close(open_, "dismissed")         # a third story: start over
            open_ = None
        if open_ is None:
            if detail and b and all(k in (b["detail"] or {}) for k in ("x", "y")):
                detail = dict(detail, was={"x": b["detail"]["x"], "y": b["detail"]["y"]})
            cur = self.memory._exec(
                "INSERT INTO env_changes (view, subject, old, new, state, looks, first_ts, "
                "last_ts, confidence, source, baseline, detail) VALUES (?,?,?,?,'maybe',1,?,?,?,?,0,?)",
                (view, subject, b["value"] if b else None, value, at, at, confidence, source,
                 json.dumps(detail) if detail else None))
            open_ = self._changes("id = ?", (cur.lastrowid,))[0]
        elif at - open_["last_ts"] >= APART_S:
            open_["looks"] += 1
            open_["confidence"] = _both(open_["confidence"], confidence)
            open_["last_ts"] = at
            self.memory._exec(
                "UPDATE env_changes SET looks = ?, confidence = ?, last_ts = ? WHERE id = ?",
                (open_["looks"], open_["confidence"], at, open_["id"]))
        if not sure and open_["looks"] < self.need(view, subject, at):
            return {"state": "maybe", "change": open_}
        # Seen again: now it is believed.
        baseline = int(not sure and open_["old"] is None
                       and at - self._first_look(view, at) < BASELINE_S)
        self.memory._exec("UPDATE env_changes SET state = 'confirmed', baseline = ? WHERE id = ?",
                          (baseline, open_["id"]))
        self.memory._exec(
            "INSERT OR REPLACE INTO env_beliefs (view, subject, value, confidence, source, "
            "first_seen, last_seen, looks, detail) VALUES (?,?,?,?,?,?,?,?,?)",
            (view, subject, value, open_["confidence"], source, open_["first_ts"], at,
             open_["looks"],
             json.dumps({k: v for k, v in detail.items() if k != "was"}) if detail else None))
        return {"state": "confirmed", "change": dict(open_, state="confirmed", baseline=baseline)}

    # --- what the body reports ----------------------------------------------
    def event(self, ev):
        """A senses event from the body's bus. Kept as an event, and believed at once:
        the body only reports these after seconds of frames agreed."""
        known = EVENTS.get(ev.get("kind"))
        if known is None:
            return None
        subject, value = known
        at, detail = ev.get("ts") or self.clock(), ev.get("detail") or {}
        self.record("event", subject, value, SOURCES["senses"], "senses", at,
                    detail={k: detail[k] for k in ("minutes", "state", "blind_s", "for_s")
                            if k in detail} or None)
        return self.look(subject, value, SOURCES["senses"], "senses", at, sure=True)

    def scene(self, detail, now=None):
        """One look by the detector: {"at": when the picture was taken, "view": the
        held view, "seen": [{"label", "where", "x", "y", "conf"}], "dark": bool}.
        Returns the changes this look confirmed (never one on a first look)."""
        now = self.clock() if now is None else now
        detail = detail or {}
        view, at = detail.get("view"), float(detail.get("at") or now)
        if not view:
            return {"used": False, "why": "the camera was moving", "confirmed": []}
        if now - at > STALE_S:
            return {"used": False, "why": "the picture was old", "confirmed": []}
        self._first_look(view, at)
        confirmed, names = [], set()
        for d in detail.get("seen") or []:
            label = str(d.get("label") or "").strip().lower()
            if not label or label in PRIVATE or label in names:
                continue
            names.add(label)
            where = str(d.get("where") or "middle")
            conf = max(0.3, min(SOURCES["detector"], float(d.get("conf") or 0.0)))
            place = {k: round(float(d[k]), 3) for k in ("x", "y") if d.get(k) is not None}
            got = self.look(label, where, conf, "detector", at, view, place or None)
            if got["state"] != "same":
                self.record("detection", label, where, conf, "detector", at, view, place or None)
            if got["state"] == "confirmed":
                confirmed.append(got["change"])
        # Not finding a thing is evidence too, but only in a picture it could be found in.
        if not detail.get("dark"):
            for b in self.beliefs(view, now):
                if b["source"] != "detector" or b["value"] == GONE or b["subject"] in names:
                    continue
                got = self.look(b["subject"], GONE, ABSENT, "detector", at, view)
                self.record("detection", b["subject"], GONE, ABSENT, "detector", at, view)
                if got["state"] == "confirmed":
                    confirmed.append(got["change"])
            for c in self._changes("view = ? AND state = 'maybe' AND old IS NULL", (view,)):
                if c["subject"] not in names:
                    self._close(c, "dismissed")     # it was there in one look only
        self.prune(now)
        return {"used": True, "confirmed": [c for c in confirmed if not c["baseline"]]}

    def described(self, question, answer, at=None):
        """The vision model's words about one frame. Kept as a description; it is one
        look by the least reliable source, and never becomes a belief by itself."""
        return self.record("description", str(question or "")[:120], str(answer or "")[:400],
                           SOURCES["vlm"], "vlm", at)

    # --- as words ------------------------------------------------------------
    def changes(self, now=None, since_s=CHANGES_S, limit=6):
        """Confirmed changes worth telling and open maybes, the newest first."""
        now = self.clock() if now is None else now
        self.expire(now)
        got = self._changes(
            "((state = 'confirmed' AND baseline = 0) OR state = 'maybe') AND last_ts >= ? "
            "ORDER BY last_ts DESC, id DESC LIMIT ?", (now - since_s, int(limit)))
        return got

    def line(self, c, now=None):
        """One change as one line that says how it is known."""
        now = self.clock() if now is None else now
        when = _ago(now, c["last_ts"])
        if c["state"] == "maybe":
            need = self.need(c["view"], c["subject"], now)
            return f"maybe {phrase(c)} ({when}; {c['looks']} of {need} looks, not confirmed)"
        if c["source"] == "senses":
            return f"{phrase(c)} ({when})"
        return f"{phrase(c)} ({when}; seen in {c['looks']} separate looks)"

    def words(self, now=None, limit=6, since_s=CHANGES_S):
        now = self.clock() if now is None else now
        return [self.line(c, now) for c in self.changes(now, since_s, limit)]

    # --- which changes are worth a thought -----------------------------------
    def minor(self, change, now=None):
        """Why this confirmed change is not worth waking for, or None when it is.
        Noise is kept out by what it takes to get here (two separate looks, a real
        distance, a lit picture) and by these."""
        if change.get("state") != "confirmed" or change.get("baseline"):
            return "not a confirmed change"
        if change["source"] == "senses":
            return "the body already reported it as an event"
        if change["confidence"] < WAKE_CONF:
            return "not sure enough"
        if change["looks"] > CONFIRM_LOOKS:
            return "it has been flickering"        # it needed extra looks to be believed
        d = change.get("detail") or {}
        was = d.get("was")
        if was and GONE not in (change.get("old"), change["new"]) and all(k in d for k in ("x", "y")):
            if math.hypot(d["x"] - was["x"], d["y"] - was["y"]) < WAKE_MOVED:
                return "a small move"
        return None

    def wake(self, changes, now=None):
        """The ones worth a thought now, noted so the same thing can't wake it again
        soon and all of them together can't wake it often."""
        now = self.clock() if now is None else now
        woke = [w for w in (self.memory.get("observed_woke") or []) if now - w[0] < 3600.0]
        out = []
        for c in changes:
            if self.minor(c, now):
                continue
            if len(woke) >= WAKE_HOUR or any(
                    w[1] == c["subject"] and now - w[0] < WAKE_SUBJECT_S for w in woke):
                continue
            woke.append([now, c["subject"]])
            out.append(c)
        if out:
            self.memory.put("observed_woke", woke)
        return out

    def believed(self, now=None, limit=8):
        """The things it believes are in view, worded by how sure it still is."""
        now = self.clock() if now is None else now
        out = []
        for b in self.beliefs(now=now):
            if not b["view"] or b["value"] == GONE:
                continue
            when = _ago(now, b["last_seen"])
            out.append(
                f"{b['subject']} at the {b['value']} (seen {when})" if b["now"] >= 0.7 else
                f"{b['subject']} probably still at the {b['value']} (last seen {when})"
                if b["now"] >= 0.4 else
                f"{b['subject']} was at the {b['value']} when you last looked, {when}")
            if len(out) >= limit:
                break
        return out

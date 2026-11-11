"""What V found that can wait (Phase 3, 2026-11-11): discoveries worth sharing but not
worth interrupting him for. They are kept in V's memory file, so they survive a
restart, and offered back to V at a natural break: he sits down, a conversation winds
down, he asks what's new. V still decides whether to say any of it.

Not a ration on speaking. Deferring is V's own choice (`defer`), and an offer is only
that. What plain code does here: keep the list small, not offer the same thing over
and over, notice when V has said it, and let stale ones go.
"""
import time

import recall as recall_mod

KEEP_S = 14 * 86400.0       # one that has waited this long is stale
MAX_WAITING = 40            # the least important, oldest ones make room past this
MAX_OFFERS = 3              # offered at this many breaks, then only listed in its own time
SAME = 0.6                  # this much of the words in common: the same discovery
TOLD = 0.5                  # this much of an offered one in what it said: it's been told
TOLD_S = 7 * 86400.0        # told him this recently: not new again
LEVELS = ((0.75, "important"), (0.45, "worth a mention"), (0.0, "minor"))


def _ago(now, ts):
    s = max(0.0, now - (ts or now))
    return (f"{s / 60:.0f} min ago" if s < 3600 else f"{s / 3600:.0f} h ago" if s < 86400
            else recall_mod.age(now, ts))


def _overlap(a, b):
    a, b = set(recall_mod.tokens(a)), set(recall_mod.tokens(b))
    return len(a & b) / len(a) if a else 0.0


class Deferred:
    def __init__(self, memory, clock=time.time):
        self.memory = memory
        self.clock = clock

    def _rows(self, where, args=()):
        rows = self.memory._all(
            "SELECT id, ts, text, source, importance, state, offered, offered_at, closed_at, "
            f"outcome FROM deferred WHERE {where}", args)
        keys = ("id", "ts", "text", "source", "importance", "state", "offered", "offered_at",
                "closed_at", "outcome")
        return [dict(zip(keys, r)) for r in rows]

    def expire(self, now=None):
        now = self.clock() if now is None else now
        cur = self.memory._exec(
            "UPDATE deferred SET state='expired', closed_at=?, outcome='too old' "
            "WHERE state='waiting' AND ts < ?", (now, now - KEEP_S))
        return cur.rowcount

    def waiting(self, now=None):
        """Still waiting, the most important first, then the longest-waiting."""
        self.expire(now)
        return self._rows("state='waiting' ORDER BY importance DESC, ts, id")

    def add(self, text, importance=None, source="you"):
        text = " ".join(str(text or "").split())[:400]
        if not text:
            return {"error": "defer what?"}
        try:
            importance = min(1.0, max(0.0, float(0.5 if importance is None else importance)))
        except (TypeError, ValueError):
            return {"error": "importance is a number from 0 to 1"}
        now = self.clock()
        waiting = self.waiting(now)
        for r in waiting:
            if max(_overlap(text, r["text"]), _overlap(r["text"], text)) >= SAME:
                # The same thing again: one entry, at the higher importance.
                self.memory._exec("UPDATE deferred SET importance=? WHERE id=?",
                                  (max(importance, r["importance"]), r["id"]))
                return {"id": r["id"], "deferred": True, "same_as": r["id"]}
        for r in self._rows("state='shared' AND closed_at >= ?", (now - TOLD_S,)):
            if max(_overlap(text, r["text"]), _overlap(r["text"], text)) >= SAME:
                return {"deferred": False, "already_told": _ago(now, r["closed_at"])}
        cur = self.memory._exec(
            "INSERT INTO deferred (ts, text, source, importance, state, offered) "
            "VALUES (?,?,?,?, 'waiting', 0)", (now, text, str(source or "you")[:40], importance))
        extra = len(waiting) + 1 - MAX_WAITING
        for r in (waiting[-extra:] if extra > 0 else []):       # the least important
            self.close(r["id"], "made room for newer ones", state="dropped")
        return {"id": cur.lastrowid, "deferred": True}

    def close(self, did, outcome="told", state="shared"):
        cur = self.memory._exec(
            "UPDATE deferred SET state=?, closed_at=?, outcome=? WHERE id=? AND state='waiting'",
            (state, self.clock(), str(outcome)[:80], int(did)))
        return {"done": cur.rowcount > 0}

    def offer(self, limit=3, now=None):
        """The ones to put in front of V at a natural break, marked as offered. One that
        has been offered MAX_OFFERS times is left for its own time."""
        now = self.clock() if now is None else now
        rows = [r for r in self.waiting(now) if r["offered"] < MAX_OFFERS][:limit]
        for r in rows:
            self.memory._exec("UPDATE deferred SET offered=offered+1, offered_at=? WHERE id=?",
                              (now, r["id"]))
            r["offered"] += 1
        return rows

    def offerable(self, now=None):
        return sum(1 for r in self.waiting(now) if r["offered"] < MAX_OFFERS)

    def note_spoken(self, lines):
        """It said something aloud: any offered discovery those words carried is told,
        and comes off the queue. Returns the ids."""
        said = " ".join(l for l in lines if l)
        if not said.strip():
            return []
        told = [r["id"] for r in self.waiting() if r["offered"] and _overlap(r["text"], said) >= TOLD]
        for did in told:
            self.close(did, "told")
        return told

    @staticmethod
    def words(rows, now, limit=None, line=None):
        out = []
        for r in rows[:limit] if limit else rows:
            level = next(name for floor, name in LEVELS if r["importance"] >= floor)
            text = r["text"] if not line else r["text"][:line]
            out.append(f"[{r['id']}] {text} ({level}, saved {_ago(now, r['ts'])})")
        return out

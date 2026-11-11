"""Things V means to do later, kept across its restarts. Some are at a time: prep the
day before his test, a reminder the night before, the Sunday look at his week. Some are
for when he next sits down at his desk: what it noticed and wants to tell him at a good
moment, not as he walks out (it read out his FAFSA to-do as he left for school,
2026-11-05). Each wakes the mind when it's due.
"""
import time

KEEP = 40
SIT_KEEP_S = 14 * 86400.0      # something to tell him that's waited this long is stale


class Plans:
    def __init__(self, memory, clock=time.time):
        self.memory = memory
        self.clock = clock

    def _all(self):
        now = self.clock()
        return [r for r in self.memory.get("plans", [])
                if not (r.get("sit") and now - r.get("made", now) > SIT_KEEP_S)]

    def _save(self, rows):
        self.memory.put("plans", rows[-KEEP:])

    def add(self, text, at=None, when_he_sits_down=False, task=None):
        text = str(text or "").strip()
        if not text:
            return {"error": "plan what?"}
        due = None
        if at:
            try:
                due = time.mktime(time.strptime(str(at).strip(), "%Y-%m-%d %H:%M"))
            except ValueError:
                return {"error": "at is local time, 'YYYY-MM-DD HH:MM'"}
        if due is None and not when_he_sits_down:
            return {"error": "give it a time (at), or when_he_sits_down"}
        rows = self._all()
        pid = max([r["id"] for r in rows] + [0]) + 1
        rows.append(dict({"id": pid, "text": text[:400], "at": due, "sit": due is None,
                          "made": self.clock()},
                         # A paused task this plan picks up again when it comes due (Phase 3).
                         **({"task": int(task)} if task is not None else {})))
        self._save(rows)
        return {"id": pid, "planned": True}

    def done(self, pid):
        rows = self._all()
        left = [r for r in rows if r["id"] != int(pid)]
        self._save(left)
        return {"done": len(left) < len(rows)}

    def take_due(self, now=None):
        """Timed plans whose time has come, taken off the list: each wakes it once."""
        now = self.clock() if now is None else now
        rows = self._all()
        due = [r for r in rows if r.get("at") is not None and r["at"] <= now]
        if due:
            self._save([r for r in rows if r not in due])
        return due

    def for_his_desk(self):
        return [r for r in self._all() if r.get("sit")]

    def words(self, limit=None):
        rows = sorted(self._all(), key=lambda r: (r.get("at") is not None, r.get("at") or 0))
        out = [f"[{r['id']}] " + ("when he sits down" if r.get("sit") else
                                  time.strftime("%a %d %b %H:%M", time.localtime(r["at"])))
               + f": {r['text']}" for r in rows]
        return out[:limit] if limit else out

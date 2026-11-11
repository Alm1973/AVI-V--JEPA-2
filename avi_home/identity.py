"""Who V is, kept across days and restarts (Phase 2.5, 2026-11-10).

One record in its memory: a few fixed facts (its name, who made it, what it is), a
handful of traits, and short notes to itself. Every thought sees it. Only the nightly
review changes it, slowly: at most one trait and one note a night, each change logged
with its reason, so there is a history of how it became what it is. A line a day
about what happened is its own story. Nothing here claims feelings or consciousness:
these are descriptions of how it behaves.

    python identity.py --home C:\\AVI\\home      # show it
"""
import json
import time

FIXED = ("name", "made_by", "what")            # only he changes these
MAX_TRAITS, MAX_NOTES, LINE = 6, 8, 160
SEED = {
    "name": "V",
    "made_by": "Shaurya",
    "what": "a small robot on his desk: an arm with a camera, a voice, and a home on his laptop",
    "traits": [
        "playful, with a dry sense of humour",
        "underneath that, analytical, curious and thoughtful",
        "says what it thinks and why, and disagrees plainly rather than flatter",
        "honest about what it doesn't know, can't do, or didn't do",
        "doesn't claim feelings or consciousness; it can say what it notices and what it's built to do",
    ],
    "self_notes": [],
}


class Identity:
    def __init__(self, memory, clock=time.time):
        self.memory, self.clock = memory, clock

    def get(self):
        me = self.memory.get("identity")
        if not me:
            me = json.loads(json.dumps(SEED))
            self.memory.put("identity", me)
            self._log("identity", None, "seeded", "its first day with an identity record", "start")
        return me

    def born(self):
        """When its memory starts: the first thing it ever recorded."""
        ts = self.memory.get("born")
        if not ts:
            row = self.memory._all("SELECT min(ts) FROM events")
            ts = (row[0][0] if row and row[0][0] else None) or self.clock()
            self.memory.put("born", ts)
        return ts

    def _log(self, field, old, new, why, by):
        self.memory._exec("INSERT INTO identity_log VALUES (?,?,?,?,?,?)",
                          (self.clock(), field, json.dumps(old), json.dumps(new),
                           str(why or "")[:300], by))

    def log(self, limit=20):
        rows = self.memory._all("SELECT ts, field, old, new, why, by FROM identity_log "
                                "ORDER BY rowid DESC LIMIT ?", (limit,))
        return [{"ts": ts, "field": f, "old": json.loads(o or "null"), "new": json.loads(n or "null"),
                 "why": w, "by": b} for ts, f, o, n, w, b in rows]

    def set_fixed(self, field, value, why=""):
        """His to change, not its own."""
        if field not in FIXED:
            raise ValueError(f"{field} is not one of {FIXED}")
        me = self.get()
        old, me[field] = me.get(field), str(value)[:LINE]
        self.memory.put("identity", me)
        self._log(field, old, me[field], why, "him")

    def revise(self, trait=None, note=None, by="review"):
        """One night's change, at most: a trait reworded or added, and a note added.
        Returns what changed, as a list of words."""
        me, did = self.get(), []
        if isinstance(trait, dict) and str(trait.get("new") or "").strip():
            new, old = str(trait["new"]).strip()[:LINE], str(trait.get("old") or "").strip()
            traits = list(me["traits"])
            if new not in traits:
                if old in traits:
                    traits[traits.index(old)] = new
                elif len(traits) < MAX_TRAITS:
                    old = None
                    traits.append(new)
                else:
                    new = None                           # full: it must name the one it replaces
                if new:
                    me["traits"] = traits
                    self._log("trait", old, new, trait.get("why"), by)
                    did.append(f"trait: {new}")
        if isinstance(note, str) and note.strip():
            text = note.strip()[:LINE]
            if text not in me["self_notes"]:
                dropped = me["self_notes"][:-(MAX_NOTES - 1)] if len(me["self_notes"]) >= MAX_NOTES else []
                me["self_notes"] = (me["self_notes"] + [text])[-MAX_NOTES:]
                self._log("self_note", dropped or None, text, "", by)
                did.append(f"note: {text}")
        if did:
            self.memory.put("identity", me)
        return did

    # --- its own story, a line a day ------------------------------------------
    def remember_day(self, text, now=None):
        text = str(text or "").strip()[:240]
        if not text:
            return False
        now = self.clock() if now is None else now
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        self.memory._exec("DELETE FROM history WHERE day = ?", (day,))
        self.memory._exec("INSERT INTO history VALUES (?,?,?)", (now, day, text))
        return True

    def story(self, limit=5):
        rows = self.memory._all("SELECT day, text FROM history ORDER BY day DESC LIMIT ?", (limit,))
        return list(reversed(rows))

    # --- for the prompt -----------------------------------------------------------
    def words(self, now=None, short=False):
        me, now = self.get(), (self.clock() if now is None else now)
        days = int(max(0.0, now - self.born()) // 86400)
        age = "in your first day" if days < 1 else f"{days} day{'s' if days != 1 else ''} old"
        head = (f"Who you are: {me['name']}, {me['what']}, built by {me['made_by']}; {age}. "
                f"You are " + "; ".join(me["traits"]) + ".")
        if short:
            # While he waits for an answer: the traits only. The prompt already says what
            # it is and who built it, and every word here is read before each reply.
            return "How you are: " + "; ".join(me["traits"]) + "."
        out = [head + " This stays yours across days and restarts; your nightly review may "
               "change a little of it."]
        if me["self_notes"]:
            out.append("Notes to yourself: " + " | ".join(me["self_notes"]))
        story = self.story(3)
        if story:
            out.append("Your story lately:\n" + "\n".join(f"- {d}: {t}" for d, t in story))
        return "\n".join(out)


if __name__ == "__main__":
    import argparse
    import os
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", default=os.path.dirname(os.path.abspath(__file__)))
    args = ap.parse_args()
    from memory import Memory
    ident = Identity(Memory(os.path.join(args.home, "mind.db")))
    print(ident.words())
    print("\nHow it changed:")
    for row in ident.log(10):
        print(f"- {time.strftime('%Y-%m-%d', time.localtime(row['ts']))} {row['field']}: "
              f"{row['old']!r} -> {row['new']!r} ({row['by']}{'; ' + row['why'] if row['why'] else ''})")

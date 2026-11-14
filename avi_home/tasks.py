"""Work of V's own that takes more than one thought (Phase 3, 2026-11-11): bounded,
resumable, and kept in its memory file. Beside plans.py: a plan is one thing at one
time; a task is a piece of work done a step at a time, with a checkpoint after each
step, so a conversation, a pause or a restart costs it nothing but the wait.

Every task stops by itself. The stopping conditions, all in plain code:
- its step limit (DEFAULT_STEPS unless V asks for more; never past HARD_STEPS);
- its time limit (`until`, or KEEP_S after it was made);
- two steps in a row with no checkpoint saved, or the same checkpoint three times:
  it isn't getting anywhere, so it is paused for V to look at;
- DAILY_STEPS across all tasks in a day, and MAX_OPEN tasks at once;
- `stop_when`, in V's own words, shown to it at every step: the one it judges itself.
The runtime decides when a step may run at all (runtime.may("task")).
"""
import time

DEFAULT_STEPS = 8
HARD_STEPS = 30             # no task gets more thoughts than this, however it's extended
MAX_OPEN = 5
STEP_GAP_S = 60.0           # between two steps of the same task
KEEP_S = 3 * 86400.0        # with no `until`, a task has this long
MAX_KEEP_S = 14 * 86400.0
BLANK_STOP = 2              # steps in a row with nothing saved
SAME_STOP = 3               # the same checkpoint this many times
DAILY_STEPS = 24            # task steps a day, all tasks together
ENDED_SHOWN_S = 86400.0     # a task that stopped itself is shown this long
FIELDS = ("id", "made", "updated", "text", "why", "state", "checkpoint", "steps", "max_steps",
          "stop_when", "stop_at", "next_at", "blank", "same", "ended_why", "result", "calls")


def _clean(text, limit):
    return " ".join(str(text or "").split())[:limit]


class Tasks:
    def __init__(self, memory, clock=time.time):
        self.memory = memory
        self.clock = clock

    def _rows(self, where, args=()):
        rows = self.memory._all(f"SELECT {', '.join(FIELDS)} FROM tasks WHERE {where}", args)
        return [dict(zip(FIELDS, r)) for r in rows]

    def _set(self, tid, **fields):
        fields["updated"] = self.clock()
        cols = ", ".join(f"{k}=?" for k in fields)
        self.memory._exec(f"UPDATE tasks SET {cols} WHERE id=?", (*fields.values(), int(tid)))

    def get(self, tid):
        try:
            rows = self._rows("id=?", (int(tid),))
        except (TypeError, ValueError):
            return None
        return rows[0] if rows else None

    def open(self):
        return self._rows("state IN ('active','paused') ORDER BY id")

    # --- starting and ending -----------------------------------------------
    def add(self, text, why=None, max_steps=None, stop_when=None, until=None):
        text = _clean(text, 300)
        if not text:
            return {"error": "what is the task?"}
        if len(self.open()) >= MAX_OPEN:
            return {"error": f"you have {MAX_OPEN} tasks open already: finish or drop one first"}
        now = self.clock()
        try:
            steps = DEFAULT_STEPS if max_steps is None else max(1, min(HARD_STEPS, int(max_steps)))
        except (TypeError, ValueError):
            return {"error": "max_steps is a whole number"}
        stop_at = now + KEEP_S
        if until:
            try:
                stop_at = time.mktime(time.strptime(str(until).strip(), "%Y-%m-%d %H:%M"))
            except ValueError:
                return {"error": "until is local time, 'YYYY-MM-DD HH:MM'"}
            if stop_at <= now:
                return {"error": "until is in the past"}
            stop_at = min(stop_at, now + MAX_KEEP_S)
        cur = self.memory._exec(
            "INSERT INTO tasks (made, updated, text, why, state, steps, max_steps, stop_when, "
            "stop_at, next_at) VALUES (?,?,?,?, 'active', 0, ?,?,?,?)",
            (now, now, text, _clean(why, 200) or None, steps, _clean(stop_when, 200) or None,
             stop_at, now))
        return {"id": cur.lastrowid, "task": True, "max_steps": steps,
                "until": time.strftime("%a %d %b %H:%M", time.localtime(stop_at))}

    def _end(self, tid, state, **fields):
        t = self.get(tid)
        if t is None or t["state"] not in ("active", "paused"):
            return {"error": f"no open task {tid}"}
        self._set(tid, state=state, **fields)
        return {"id": t["id"], state: True}

    def finish(self, tid, result=None):
        return self._end(tid, "done", result=_clean(result, 400) or None, ended_why="finished")

    def stop(self, tid, why):
        return self._end(tid, "stopped", ended_why=_clean(why, 160))

    def pause(self, tid, why=None):
        t = self.get(tid)
        if t is None or t["state"] != "active":
            return {"error": f"no active task {tid}"}
        self._set(tid, state="paused", ended_why=_clean(why, 160) or "you paused it")
        return {"id": t["id"], "paused": True}

    def resume(self, tid, max_steps=None):
        """Go on with a paused task, or one that stopped at its step limit (with more
        steps, up to HARD_STEPS in all)."""
        t = self.get(tid)
        if t is None or t["state"] not in ("paused", "stopped"):
            return {"error": f"no paused or stopped task {tid}"}
        now = self.clock()
        if t["stop_at"] and t["stop_at"] <= now:
            return {"error": "its time ran out; start a new task with what you learned"}
        try:
            limit = max(t["max_steps"], min(HARD_STEPS, int(max_steps))) if max_steps is not None \
                else t["max_steps"]
        except (TypeError, ValueError):
            return {"error": "max_steps is a whole number"}
        if t["steps"] >= limit:
            if t["steps"] >= HARD_STEPS:
                return {"error": f"it has had all {HARD_STEPS} steps a task can have: finish it "
                                 "with what you have, or tell him where it stands"}
            return {"error": f"it has used {t['steps']} steps: resume it with a higher "
                             f"max_steps (up to {HARD_STEPS})"}
        self._set(tid, state="active", max_steps=limit, blank=0, same=0, ended_why=None,
                  next_at=now)
        return {"id": t["id"], "resumed": True, "steps_left": limit - t["steps"]}

    # --- working on one ------------------------------------------------------
    def checkpoint(self, tid, note, next_in_min=None):
        """Where it is and what's next, saved so the next step starts from here."""
        t = self.get(tid)
        if t is None or t["state"] not in ("active", "paused"):
            return {"error": f"no open task {tid}"}
        note = _clean(note, 600)
        if not note:
            return {"error": "the checkpoint is what's done and what's next, in a line or two"}
        fields = {"checkpoint": note, "same": t["same"] + 1 if note == t["checkpoint"] else 0}
        if next_in_min is not None:
            try:
                fields["next_at"] = self.clock() + max(STEP_GAP_S, float(next_in_min) * 60.0)
            except (TypeError, ValueError):
                return {"error": "next_in_min is a number"}
        self._set(tid, **fields)
        return {"id": t["id"], "saved": True, "steps_left": t["max_steps"] - t["steps"] - 1}

    def _day(self, now):
        today = time.strftime("%Y-%m-%d", time.localtime(now))
        used = self.memory.get("task_steps") or {}
        return today, (used.get("n", 0) if used.get("day") == today else 0)

    def steps_left_today(self, now=None):
        return DAILY_STEPS - self._day(self.clock() if now is None else now)[1]

    def expire(self, now=None):
        """Tasks whose time ran out stop. Returns them."""
        now = self.clock() if now is None else now
        late = self._rows("state IN ('active','paused') AND stop_at IS NOT NULL AND stop_at <= ?", (now,))
        for t in late:
            self._set(t["id"], state="stopped", ended_why="its time ran out")
        return late

    def due(self, now=None):
        """The task whose next step is due: the one left alone longest. None when
        nothing is due or today's steps are used up."""
        now = self.clock() if now is None else now
        self.expire(now)
        if self.steps_left_today(now) <= 0:
            return None
        rows = self._rows("state='active' AND next_at <= ? ORDER BY updated, id LIMIT 1", (now,))
        return rows[0] if rows else None

    def step_done(self, tid, saved, now=None, calls=0):
        """One thought was spent on it. Counts the step and applies the stopping
        conditions. Returns the task as it now stands, or None if it's gone."""
        now = self.clock() if now is None else now
        t = self.get(tid)
        if t is None:
            return None
        today, used = self._day(now)
        self.memory.put("task_steps", {"day": today, "n": used + 1})
        spent = (t["calls"] or 0) + max(0, int(calls or 0))      # model calls, for accounting
        if t["state"] != "active":              # finished, paused or stopped in that thought
            self._set(tid, steps=t["steps"] + 1, calls=spent)
            return self.get(tid)
        steps, blank = t["steps"] + 1, 0 if saved else t["blank"] + 1
        fields = {"steps": steps, "blank": blank, "calls": spent,
                  "next_at": max(t["next_at"] or 0, now + STEP_GAP_S)}
        if blank >= BLANK_STOP:
            fields.update(state="paused", ended_why=f"{blank} steps in a row saved no checkpoint")
        elif t["same"] >= SAME_STOP - 1:
            fields.update(state="paused", ended_why="the same checkpoint three times: it's stuck")
        elif steps >= t["max_steps"]:
            fields.update(state="stopped", ended_why=f"it reached its {t['max_steps']}-step limit")
        self._set(tid, **fields)
        return self.get(tid)

    # --- telling V -----------------------------------------------------------
    def ended_lately(self, now=None):
        """Tasks that stopped themselves in the last day, for V to deal with."""
        now = self.clock() if now is None else now
        return self._rows("state='stopped' AND updated >= ? ORDER BY updated", (now - ENDED_SHOWN_S,))

    @staticmethod
    def line(t, short=None):
        """One task in a line. `short`: just what it is and how far, cut to that length."""
        head = f"[{t['id']}] {t['text']}"
        if short:
            return f"{head[:max(20, short - 22)]} (step {t['steps']} of {t['max_steps']})"
        out = f"{head} (step {t['steps']} of {t['max_steps']}"
        if t["state"] == "paused":
            out += f"; paused: {t['ended_why']}"
        elif t["state"] == "stopped":
            out += f"; stopped: {t['ended_why']}"
        out += ")"
        if t["checkpoint"]:
            out += f"; where it is: {t['checkpoint'][:240]}"
        if t["stop_when"] and t["state"] != "stopped":
            out += f"; stop when: {t['stop_when']}"
        return out

    @staticmethod
    def step_words(t):
        """What V is told when it's woken to do the next step."""
        return (f"Your task now: [{t['id']}] {t['text']}."
                + (f" Why: {t['why']}." if t["why"] else "")
                + f" This is step {t['steps'] + 1} of {t['max_steps']}. "
                + (f"Where you left off: {t['checkpoint']}" if t["checkpoint"]
                   else "You haven't started it yet.")
                + (f" Stop when: {t['stop_when']}." if t["stop_when"] else "")
                + f"\nDo the next piece with your tools, then save where you are: `task` id: "
                  f"{t['id']}, checkpoint: what's done and what's next. Or `task` done: {t['id']} "
                  "with the result. A step that saves nothing counts against it. It waits "
                  "whenever he talks to you. What you find for him: `defer` it, or say it if "
                  "the moment is right; that's your call.")

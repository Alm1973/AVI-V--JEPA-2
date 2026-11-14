"""V's attention (Phase 3, 2026-11-11): one place that knows what V is on, what he is
doing, what each new event is worth, and what it would cost him to be spoken to now.

It informs; it does not ration. His decision, 2026-11-10 ("Model decides"): there is no
cap, quota or minimum gap on how often V speaks up by itself. Nothing here counts
toward a limit or refuses a `say`; how often it has spoken up is shown to V as a fact,
and what to make of it is V's. What this does decide, with plain code:
- the order events are shown in, and which few are shown while he's talking;
- holding a low-urgency event for a moment while he is mid-exchange with V, so its
  thought doesn't cut across the conversation (bounded by HOLD_LULL_S and HOLD_MAX_S,
  and never his words, his stop, or anything urgent);
- when a natural break has come, so what was saved for one can be offered.
His stop and every safety rule sit above all of it.
"""
import re
import time

HOUR = 3600.0
LIVE_S = 120.0          # his words this fresh: he is talking with it now
CONVO_GAP_S = 900.0     # the same silence that ends a conversation in the mind
LULL_S = 60.0           # a conversation quiet this long has wound down
HOLD_LULL_S = 45.0      # mid-exchange: the last line, his or its own, under this ago
HOLD_MAX_S = 180.0      # no event waits longer than this for a lull
HOLD_BELOW = 0.6        # only events less urgent than this are ever held
URGENT = 0.8            # this urgent interrupts anything, a pause included
SETTLED_MIN = 20.0      # at the desk this long without a word to it: probably working

# kind: (urgency, importance). Urgency is how soon it needs a thought; importance is how
# much it matters at all. Anything not listed is ordinary.
SCORES = {
    "reply": (1.0, 1.0), "stopped": (1.0, 1.0),
    "new_person": (0.8, 0.7), "arm_not_moving": (0.8, 0.8), "camera_lost": (0.8, 0.8),
    "plan_due": (0.7, 0.7), "alarm_ringing": (0.7, 0.6),
    "code_done": (0.6, 0.7), "new_day": (0.6, 0.6), "sat_down": (0.6, 0.5),
    "job_ended": (0.5, 0.6), "approved": (0.5, 0.6), "good_moment": (0.4, 0.5), "arrived": (0.4, 0.4),
    "mail": (0.3, 0.5), "arm_moving_again": (0.3, 0.4), "room_surprise": (0.3, 0.4),
    "camera_back": (0.3, 0.4), "saw_change": (0.4, 0.5),
    "task_step": (0.2, 0.5), "curious": (0.2, 0.4), "question_closed": (0.2, 0.5), "left": (0.2, 0.3), "room_scanned": (0.1, 0.2),
}
ORDINARY = (0.3, 0.3)
FAILURE = re.compile(r"fault|fail|lost|estop|overheat|error", re.I)   # system trouble
ASKS_NEWS = re.compile(
    r"\b(what'?s (new|up)|anything (new|for me|i should know|to tell me)|what did you "
    r"(find|do|get up to)|what have you been|catch me up|any news)\b", re.I)
GREETS = re.compile(r"\b(i'?m (back|home)|good (morning|afternoon|evening)|hello|hey|hi)\b", re.I)


def _text(ev):
    return str((ev.get("detail") or {}).get("text") or "")


class Attention:
    def __init__(self, memory, clock=time.time):
        self.memory = memory
        self.clock = clock

    # --- what it is on ----------------------------------------------------
    def focus(self):
        return self.memory.get("focus") or {"kind": "own", "what": "your own time", "since": self.clock()}

    def set_focus(self, kind, what, task=None):
        """Kept across restarts. `since` moves only when the focus really changes; the
        one before is kept too, so it can say what it left to do this."""
        now, cur = self.clock(), self.memory.get("focus")
        if cur and cur.get("kind") == kind and cur.get("what") == what:
            return cur
        new = {"kind": kind, "what": str(what)[:160], "since": now}
        if task is not None:
            new["task"] = int(task)
        if cur and cur.get("kind") != kind:
            new["before"] = {k: cur[k] for k in ("kind", "what", "since", "task") if k in cur}
        self.memory.put("focus", new)
        return new

    def forget_before(self):
        """The one before is gone (a task that ended or was removed): not shown again."""
        cur = self.memory.get("focus")
        if cur and cur.pop("before", None) is not None:
            self.memory.put("focus", cur)
        return cur

    # --- what he is doing -------------------------------------------------
    def _turns(self, now):
        turns = self.memory.conversation(now, CONVO_GAP_S)
        his = [t["ts"] for t in turns if t["who"] == "him" and t.get("via") != "quick"]
        return (now - turns[-1]["ts"] if turns else None), (now - his[-1] if his else None)

    def interaction(self, state, pending, now=None):
        """The user interaction state: talking (with V, now), conversation (one is open
        but has gone quiet), asleep, company, busy, present, away."""
        now = self.clock() if now is None else now
        last, his = self._turns(now)
        fresh = any(e["kind"] == "reply" and now - (e.get("ts") or now) < LIVE_S for e in pending)
        if fresh or (his is not None and his < LIVE_S):
            return "talking"
        if not state.get("here"):
            return "away"
        if state.get("lying") or state.get("eyes_closed"):
            return "asleep"
        if last is not None:
            return "conversation"
        if (state.get("faces") or 0) >= 2:
            return "company"
        voices, heard = state.get("voices_at"), state.get("heard_at")
        to_it = bool(voices and heard and heard - 60.0 <= voices <= heard + 5.0)
        if voices and now - voices < 300.0 and not to_it:
            return "busy"
        return "present"

    def cost(self, state, interaction, now=None):
        """What speaking up unprompted would cost him right now, 0 to 1, and why in
        words. A fact for V to weigh. It is never compared against a limit."""
        now = self.clock() if now is None else now
        since = state.get("here_since")
        mins = (now - since) / 60.0 if since and state.get("here") else 0.0
        value, why = {
            "talking": (0.1, "he's talking with you already"),
            "conversation": (0.2, "your conversation has gone quiet but isn't over"),
            "asleep": (0.95, "he looks asleep"),
            "company": (0.7, "he has company"),
            "busy": (0.8, "there's sound that may be a call or a video"),
            "present": ((0.5, f"he's been at the desk {mins:.0f} min without a word to you, "
                              "probably working") if mins >= SETTLED_MIN
                        else (0.3, "he's at the desk and not long settled")),
            "away": ((0.9, "it's dark and nobody is seen: he may be asleep right there")
                     if state.get("lights_on") is False
                     else (0.3, "nobody is seen: he may not hear it")),
        }[interaction]
        spoke = self.spoke_up(now)
        if spoke["count"] and (spoke.get("last_reward") or 0.0) < 0:
            value, why = min(1.0, value + 0.2), why + "; he didn't welcome the last time you spoke up"
        if state.get("muted"):
            value, why = max(value, 0.9), why + "; quiet mode is on"
        if state.get("stopped_for_s"):
            value, why = 1.0, "he pressed stop"
        return round(value, 2), why

    def spoke_up(self, now=None):
        """How often it has spoken unprompted in the past hour, and how the last one
        landed. Shown to V; nothing reads it as a quota."""
        now = self.clock() if now is None else now
        rows = [a for a in self.memory.actions(since=now - HOUR)
                if a["kind"] in ("say", "ask")
                and "reply" not in str(a.get("trigger") or "").split(", ")]
        if not rows:
            return {"count": 0}
        last = rows[-1]
        return {"count": len(rows), "last_min": round((now - last["ts"]) / 60.0, 1),
                "last_reaction": last.get("reaction"), "last_reward": last.get("reward")}

    # --- what an event is worth --------------------------------------------
    def score(self, ev, counts=None, now=None):
        """urgency, importance and novelty (0 to 1 each) for one event, and one number
        to order by. Novelty falls as the same kind repeats within the hour."""
        now = self.clock() if now is None else now
        kind, detail = ev.get("kind") or "", ev.get("detail") or {}
        urgency, importance = SCORES.get(kind, ORDINARY)
        if FAILURE.search(kind):
            urgency, importance = max(urgency, URGENT), max(importance, 0.8)
        if detail.get("urgent"):
            urgency = max(urgency, 0.9)
        if counts is None:
            counts = self.counts(now)
        novelty = round(1.0 / max(1, counts.get(kind, 0)), 2)
        return {"urgency": urgency, "importance": importance, "novelty": novelty,
                "priority": round(0.5 * urgency + 0.3 * importance + 0.2 * novelty, 3)}

    def counts(self, now=None):
        now = self.clock() if now is None else now
        out = {}
        for _, kind, _ in self.memory.events(since=now - HOUR):
            out[kind] = out.get(kind, 0) + 1
        return out

    def rank(self, events, now=None):
        """[(event, score)], the most pressing first; equal ones stay in time order."""
        now = self.clock() if now is None else now
        counts = self.counts(now)
        scored = [(e, self.score(e, counts, now)) for e in events]
        return sorted(scored, key=lambda p: -p[1]["priority"])

    def urgent(self, ev, now=None):
        return self.score(ev, now=now)["urgency"] >= URGENT

    # --- deciding when, not whether ----------------------------------------
    def hold(self, pending, now=None):
        """Should what's pending wait a moment? Only when he is mid-exchange with V
        (his words under LIVE_S ago and the last line under HOLD_LULL_S ago), every
        pending event is less urgent than HOLD_BELOW, and none has waited HOLD_MAX_S.
        They stay pending: his next line, or the lull, brings them into a thought."""
        now = self.clock() if now is None else now
        if not pending:
            return False
        last, his = self._turns(now)
        if his is None or his >= LIVE_S or last is None or last >= HOLD_LULL_S:
            return False
        counts = self.counts(now)
        return all(self.score(e, counts, now)["urgency"] < HOLD_BELOW
                   and now - (e.get("ts") or now) < HOLD_MAX_S for e in pending)

    def natural_break(self, state, pending, now=None):
        """Why now is a good moment for what was saved, or None. He sat down, his day is
        starting, he greeted it or asked what's new, or a conversation has wound down
        with him still there."""
        now = self.clock() if now is None else now
        if state.get("stopped_for_s") or state.get("muted"):
            return None
        kinds = {e["kind"] for e in pending}
        if "sat_down" in kinds:
            return "he just sat down"
        if "new_day" in kinds:
            return "his day is starting"
        words = [_text(e) for e in pending
                 if e["kind"] == "reply" and now - (e.get("ts") or now) < LIVE_S]
        if any(ASKS_NEWS.search(w) for w in words):
            return "he asked what's new"
        if any(GREETS.search(w) for w in words):
            return "he just greeted you"
        last, _ = self._turns(now)
        if (last is not None and last >= LULL_S and not words and state.get("here")
                and not (state.get("lying") or state.get("eyes_closed"))):
            return "your conversation has wound down and he's still here"
        return None

    # --- the whole picture -------------------------------------------------
    def picture(self, state, pending, now=None):
        now = self.clock() if now is None else now
        interaction = self.interaction(state, pending, now)
        value, why = self.cost(state, interaction, now)
        last, his = self._turns(now)
        return {"now": now, "focus": self.focus(), "interaction": interaction,
                "cost": value, "cost_why": why, "spoke_up": self.spoke_up(now),
                "last_turn_s": last, "his_last_s": his,
                "quiet": bool(state.get("muted")), "stopped": bool(state.get("stopped_for_s")),
                "break": self.natural_break(state, pending, now)}

    @staticmethod
    def words(picture, plain=None):
        """The lines V reads in its own time: what it's on, what he's doing, what
        speaking up would cost, and what it has already said. Facts, then its call."""
        f, now = picture["focus"], picture["now"]
        mins = max(0.0, (now - f.get("since", now)) / 60.0)
        out = f"Your attention: {f['what']}" + (f" (for {mins:.0f} min)" if mins >= 1 else "") + "."
        before = f.get("before")
        if before and before.get("kind") == "task":
            out += f" Before that: {before['what']}."
        level = ("low" if picture["cost"] < 0.35 else "moderate" if picture["cost"] < 0.65 else "high")
        out += f" Speaking up unprompted now would cost him: {level} ({picture['cost_why']})."
        s = picture["spoke_up"]
        if s["count"]:
            reaction = (plain or {}).get(s.get("last_reaction"), s.get("last_reaction") or "nothing yet")
            out += (f" You've spoken up on your own {s['count']} time{'s' if s['count'] != 1 else ''} "
                    f"in the past hour (the last {s['last_min']:.0f} min ago -> {reaction}).")
        return out + " Whether to speak, and when, is your call."

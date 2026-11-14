"""What V wonders about (Phase 5.1, 2026-11-13): questions it could look into, where
each came from, why it matters, what it would cost, and how it ended. Kept in its
memory file, so a question survives a restart and an answer is never lost.

A question comes from four places:
- what it observed (its looks at a thing keep disagreeing);
- a gap in what it knows (a belief it isn't sure of, a face with no name, a gesture
  it can't read);
- something that keeps failing for it;
- its own interests (`wonder` with a question of its own).

Each is scored in plain code from named factors (WEIGHTS: how new it is, how useful,
what it expects to learn, what it costs in steps, whether it needs him), so V and he
can see why one came first. V decides what to pursue; pursuing one starts a bounded
task (tasks.py), and when the task ends the question is closed with what was found,
or with why it stopped. A closed question is not looked into again unless there is
new evidence: that is the rule against researching the same thing in circles.

Not a ration on curiosity. What plain code decides here: the scores, the risk class
(a question whose pursuit would send, buy, delete, install or move needs his yes),
whether a question is the same as one already asked, and how many are kept.
"""
import re
import time

import recall as recall_mod

KEEP_S = 30 * 86400.0       # an open question nobody pursued in this long is let go
MAX_OPEN = 30               # the lowest-scoring open ones make room past this
SAME = 0.6                  # this much of both questions' words in common: the same one
NEW_EVIDENCE = 0.6          # evidence sharing less than this with the old is new
DEFAULT_STEPS = 4           # what looking into a question costs, unless V says
MAX_STEPS = 12
CLOSED_SHOWN_S = 2 * 86400.0
SHOWN = 4                   # open questions listed in its own time
# Each factor is 0..1. Cost and interruption count against. Change these to change
# what comes first; explain() shows each one.
WEIGHTS = {"novelty": 0.3, "usefulness": 0.3, "gain": 0.2, "cost": -0.15, "interrupt": -0.15}
SOURCES = {   # source: (usefulness, gain) when V doesn't say
    "observation": (0.4, 0.5), "memory gap": (0.5, 0.5), "failure": (0.8, 0.7),
    "interest": (0.5, 0.6), "you": (0.5, 0.6)}
OPEN, PURSUING = "open", "pursuing"
CLOSED = ("answered", "unanswered", "stopped", "dropped")
ENDS = {"answered": "answered", "unanswered": "no answer found", "stopped": "stopped",
        "dropped": "dropped", "stale": "let go"}
# Pursuing these would have an effect outside V's own memory and workspace (plan 5.2):
# never started by V alone. The question can still be kept, and asked of him.
NEEDS_YES = re.compile(
    r"\b(send|e-?mail|message|post|publish|tweet|buy|pay|purchase|order|subscribe|"
    r"delete|erase|wipe|install|uninstall|firmware|servo|motor|move (the|your|my) arm|"
    r"password|credential|token|api key)\w*", re.I)
# About people: looked into with what V already has, never put into a web search.
PERSONAL = re.compile(r"\b(he|him|his|shaurya|person|people|someone|face|voice|who is)\b", re.I)
# People it sees (his rule, 2026-11-14): basic questions about the moment are fine; no
# identity hunting, no inferring sensitive traits, no profiling. Refused in code.
ABOUT_PEOPLE = re.compile(r"\b(face|faces|person|people|someone|somebody|stranger|visitor|guest|"
                          r"who (?:is|was|are|were)|voice|unknown (?:face|person)|they|them|their)\b", re.I)
SENSITIVE = re.compile(
    r"\b(health|ill|illness|sick|disease|diagnos\w*|disab\w*|medic\w*|mental|pregnan\w*|"
    r"religio\w*|faith|church|mosque|temple|ethnic\w*|race|racial|skin colou?r|nationality|"
    r"immigra\w*|citizenship|visa|sexual\w*|gay|lesbian|orientation|gender identity|politic\w*|"
    r"vote[sd]?|voting|income|salary|debt|wealth|criminal|arrest\w*|age|how old)\b", re.I)
HUNTING = re.compile(
    r"\b(real name|full name|identify|identity|look (?:them|him|her|it) up|search (?:for )?(?:them|him|her)|"
    r"social media|instagram|facebook|linkedin|profile|where (?:they|he|she) (?:live|lives|work|works)|"
    r"home address|phone number|track|follow (?:them|him|her)|background check|everything about)\b", re.I)
PEOPLE_RULE = ("not kept: about someone you see, ask only what helps in the moment (who's at "
               "the desk, do they need something). No finding out who they are from outside, "
               "no guessing sensitive things (health, beliefs, origin, money, age), no profile.")


def about_people(text):
    return bool(ABOUT_PEOPLE.search(text or ""))


def people_rule(text):
    """Why a question breaks his rule about people, or None."""
    if not (about_people(text) or PERSONAL.search(text or "")):
        return None
    if SENSITIVE.search(text) or HUNTING.search(text):
        return PEOPLE_RULE
    return None


ASKS_HIM = re.compile(r"\b(ask (him|shaurya)|he (could|can|would) (tell|say))\b", re.I)
FIELDS = ("id", "made", "updated", "question", "source", "trigger", "why", "evidence",
          "next_step", "novelty", "usefulness", "gain", "cost_steps", "interrupt", "risk",
          "privacy", "score", "state", "task", "tries", "again_of", "outcome", "ended_why",
          "closed_at", "steps_used", "calls_used")


def _clean(text, limit):
    return " ".join(str(text or "").split())[:limit]


def _overlap(a, b):
    a, b = set(recall_mod.tokens(a)), set(recall_mod.tokens(b))
    return len(a & b) / len(a) if a else 0.0


def same(a, b):
    """The same question: the words they share, against the words of both (Dice). A
    one-word question isn't the same as every longer one that contains its word."""
    a, b = set(recall_mod.tokens(a)), set(recall_mod.tokens(b))
    if not a or not b:
        return a == b
    return 2 * len(a & b) / (len(a) + len(b)) >= SAME


def _unit(x, default):
    try:
        return min(1.0, max(0.0, float(default if x is None else x)))
    except (TypeError, ValueError):
        return None


def _ago(now, ts):
    s = max(0.0, now - (ts or now))
    return (f"{s / 60:.0f} min ago" if s < 3600 else f"{s / 3600:.0f} h ago" if s < 86400
            else recall_mod.age(now, ts))


def score(f):
    """The weighted sum of a question's factors, 0..1 each."""
    cost = min(1.0, f["cost_steps"] / MAX_STEPS)
    return round(WEIGHTS["novelty"] * f["novelty"] + WEIGHTS["usefulness"] * f["usefulness"]
                 + WEIGHTS["gain"] * f["gain"] + WEIGHTS["cost"] * cost
                 + WEIGHTS["interrupt"] * f["interrupt"], 3)


class Curious:
    def __init__(self, memory, clock=time.time):
        self.memory = memory
        self.clock = clock

    def _rows(self, where, args=()):
        rows = self.memory._all(f"SELECT {', '.join(FIELDS)} FROM curiosities WHERE {where}", args)
        return [dict(zip(FIELDS, r)) for r in rows]

    def _set(self, cid, **fields):
        fields["updated"] = self.clock()
        cols = ", ".join(f"{k}=?" for k in fields)
        self.memory._exec(f"UPDATE curiosities SET {cols} WHERE id=?", (*fields.values(), int(cid)))

    def get(self, cid):
        try:
            rows = self._rows("id=?", (int(cid),))
        except (TypeError, ValueError):
            return None
        return rows[0] if rows else None

    def expire(self, now=None):
        now = self.clock() if now is None else now
        return self.memory._exec(
            "UPDATE curiosities SET state='stale', ended_why='nobody pursued it', closed_at=? "
            "WHERE state='open' AND updated < ?", (now, now - KEEP_S)).rowcount

    def open(self, now=None):
        """Open questions, the highest score first."""
        self.expire(now)
        return self._rows("state='open' ORDER BY score DESC, id")

    def pursuing(self):
        return self._rows("state='pursuing' ORDER BY id")

    def novelty(self, question):
        """How new it is to V: 1 minus how much of it is already in what it believes
        or has already found out."""
        known = [f"{b['key'].replace('_', ' ')} {b['value']}" for b in self.memory.beliefs(limit=300)]
        known += [r["question"] + " " + (r["outcome"] or "")
                  for r in self._rows("state='answered' ORDER BY id DESC LIMIT 200")]
        return round(1.0 - max([_overlap(question, k) for k in known] or [0.0]), 2)

    # --- adding --------------------------------------------------------------
    def add(self, question, source="you", why=None, evidence=None, trigger=None, next_step=None,
            usefulness=None, gain=None, steps=None):
        question = _clean(question, 240)
        if not question:
            return {"error": "what's the question?"}
        broke = people_rule(f"{question} {next_step or ''}")
        if broke:
            return {"added": False, "refused": broke}
        source = source if source in SOURCES else "you"
        use0, gain0 = SOURCES[source]
        use, gain = _unit(usefulness, use0), _unit(gain, gain0)
        if use is None or gain is None:
            return {"error": "usefulness and gain are numbers from 0 to 1"}
        try:
            steps = max(1, min(MAX_STEPS, int(DEFAULT_STEPS if steps is None else steps)))
        except (TypeError, ValueError):
            return {"error": "steps is a whole number"}
        why, evidence = _clean(why, 200) or None, _clean(evidence, 300) or None
        next_step, trigger = _clean(next_step, 200) or None, _clean(trigger, 120) or None
        now = self.clock()
        for r in self._rows("state IN ('open','pursuing')"):
            if same(question, r["question"]):
                # Asked again: one entry. New evidence is added to it.
                if evidence and (not r["evidence"] or _overlap(evidence, r["evidence"]) < NEW_EVIDENCE):
                    self._set(r["id"], evidence=_clean(f"{r['evidence'] or ''}; {evidence}", 300).strip("; "))
                else:
                    self._set(r["id"])
                return {"id": r["id"], "same_as": r["id"], "state": r["state"]}
        again_of = None
        for r in self._rows("state IN ('answered','unanswered','stopped','dropped') "
                            "ORDER BY id DESC"):
            if not same(question, r["question"]):
                continue
            if evidence and (not r["evidence"] or _overlap(evidence, r["evidence"]) < NEW_EVIDENCE):
                again_of = r["id"]        # new evidence: it may be asked again
                break
            return {"added": False, "already": ENDS[r["state"]], "id": r["id"],
                    "when": _ago(now, r["closed_at"]),
                    "found": (r["outcome"] or r["ended_why"] or "")[:160],
                    "again": "only with new evidence: give `evidence` that wasn't there before"}
        text = " ".join(x for x in (question, why or "", next_step or "") if x)
        risk = "needs his yes" if NEEDS_YES.search(text) else "safe"
        privacy = "personal" if PERSONAL.search(question) or source == "memory gap" else "public"
        f = {"novelty": self.novelty(question), "usefulness": use, "gain": gain,
             "cost_steps": steps, "interrupt": 0.7 if ASKS_HIM.search(text) else 0.1}
        cur = self.memory._exec(
            "INSERT INTO curiosities (made, updated, question, source, trigger, why, evidence, "
            "next_step, novelty, usefulness, gain, cost_steps, interrupt, risk, privacy, score, "
            "state, tries, again_of) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'open', 0, ?)",
            (now, now, question, source, trigger, why, evidence, next_step, f["novelty"],
             f["usefulness"], f["gain"], f["cost_steps"], f["interrupt"], risk, privacy,
             score(f), again_of))
        out = {"id": cur.lastrowid, "added": True, "score": score(f), "risk": risk}
        if again_of:
            out["again_of"] = again_of
        rows = self.open(now)
        for r in rows[MAX_OPEN:]:                      # the lowest scores make room
            self._set(r["id"], state="stale", ended_why="made room for newer ones", closed_at=now)
        return out

    # --- pursuing and ending ---------------------------------------------------
    def pursue(self, cid, tasks):
        """Start looking into it: a bounded task, linked to the question."""
        c = self.get(cid)
        if c is None or c["state"] != OPEN:
            return {"error": f"no open question {cid}"}
        if c["risk"] != "safe":
            return {"error": "pursuing this would act outside your own memory and workspace: "
                             "ask him first (`defer` it, or ask at a good moment)"}
        start = f" Start: {c['next_step']}" if c["next_step"] else ""
        local = (" It's about people: use what you have and ask him; nothing about him goes "
                 "into a web search." if c["privacy"] == "personal" else "")
        got = tasks.add(f"Find out: {c['question']}{start}{local}",
                        why=f"your question [{c['id']}]: {c['why'] or c['source']}",
                        max_steps=c["cost_steps"],
                        stop_when="you have an answer, or know it can't be found with what you have")
        if "error" in got:
            return got
        self._set(cid, state=PURSUING, task=got["id"], tries=c["tries"] + 1)
        return {"id": c["id"], "pursuing": True, "task": got["id"], "max_steps": got["max_steps"]}

    def close(self, cid, outcome, found=True, tasks=None, checked=None):
        """It found out (found), or looked and couldn't (a negative result, kept too).
        An answer needs `checked`: how it was verified (Phase 6.1). Before calling a thing
        found, it checks it."""
        c = self.get(cid)
        if c is None or c["state"] not in (OPEN, PURSUING):
            return {"error": f"no open question {cid}"}
        outcome = _clean(outcome, 400)
        if not outcome:
            return {"error": "what did you find? If nothing, say what you tried"}
        checked = _clean(checked, 160)
        if found and not checked:
            return {"error": "how did you check it? Give `checked`: a test that passed, code "
                             "output, a source you read. If you can't check it, close it with "
                             "found: false and say what you have"}
        if found:
            outcome = f"{outcome} [checked: {checked}]"[:560]
        state = "answered" if found else "unanswered"
        used = calls = None
        if tasks is not None and c["task"]:
            t = tasks.get(c["task"])
            if t and t["state"] in ("active", "paused"):
                tasks.finish(c["task"], outcome)
            used = (tasks.get(c["task"]) or {}).get("steps")
            calls = (tasks.get(c["task"]) or {}).get("calls")
        if calls is not None or cid in self._extra():
            calls = (calls or 0) + self._extra().get(int(cid), 0)
        self._set(cid, state=state, outcome=outcome, closed_at=self.clock(), steps_used=used,
                  calls_used=calls,
                  ended_why="found" if found else "looked, found nothing")
        return {"id": c["id"], state: True}

    def drop(self, cid, why, tasks=None):
        c = self.get(cid)
        if c is None or c["state"] not in (OPEN, PURSUING):
            return {"error": f"no open question {cid}"}
        if tasks is not None and c["task"]:
            t = tasks.get(c["task"])
            if t and t["state"] in ("active", "paused"):
                tasks.stop(c["task"], "its question was dropped")
        self._set(cid, state="dropped", ended_why=_clean(why, 160) or "not worth it",
                  closed_at=self.clock())
        return {"id": c["id"], "dropped": True}

    def account(self, task):
        """A step of a question's task was counted: what the question used so far, kept
        on it even after it closed (the step that closed it is counted after)."""
        if not task:
            return
        for (cid,) in self.memory._all("SELECT id FROM curiosities WHERE task=?", (task["id"],)):
            self.memory._exec("UPDATE curiosities SET steps_used=?, calls_used=? WHERE id=?",
                              (task["steps"], (task["calls"] or 0) + self._extra().get(cid, 0), cid))

    def _extra(self):
        return {int(k): v for k, v in (self.memory.get("question_calls") or {}).items()}

    def charge(self, cid, calls):
        """Model calls spent on it outside its task's steps (the thought that chose it,
        or answered it outright). Kept apart from the task's count and added to it."""
        extra = self._extra()
        extra[int(cid)] = extra.get(int(cid), 0) + max(0, int(calls or 0))
        self.memory.put("question_calls", {str(k): v for k, v in sorted(extra.items())[-500:]})
        c = self.get(cid)
        task_calls = 0
        if c and c["task"]:
            row = self.memory._all("SELECT calls FROM tasks WHERE id=?", (c["task"],))
            task_calls = (row[0][0] or 0) if row else 0
        self.memory._exec("UPDATE curiosities SET calls_used=? WHERE id=?",
                          (task_calls + extra[int(cid)], int(cid)))

    def settle(self, tasks):
        """A question whose task ended is closed with what the task found: its result,
        or where it got to and why it stopped. Returns the ones closed now."""
        closed = []
        for c in self.pursuing():
            t = tasks.get(c["task"]) if c["task"] else None
            if t is not None and t["state"] in ("active", "paused"):
                continue
            if t is None:
                fields = {"state": "stopped", "ended_why": "its task is gone"}
            elif t["state"] == "done":
                # Its task was marked done, not the question: the answer wasn't checked here.
                fields = {"state": "answered", "outcome": f"{t['result'] or t['checkpoint']} [not checked]",
                          "ended_why": "found"}
            else:
                fields = {"state": "stopped", "outcome": t["checkpoint"],
                          "ended_why": t["ended_why"] or "its task stopped"}
            fields.update(closed_at=self.clock(), steps_used=(t or {}).get("steps"),
                          calls_used=((t or {}).get("calls") or 0) + self._extra().get(c["id"], 0))
            self._set(c["id"], **fields)
            closed.append(self.get(c["id"]))
        return closed

    # --- choosing ---------------------------------------------------------------
    def best(self, now=None, floor=0.0):
        """The open question it could start by itself: safe, the highest score."""
        rows = [r for r in self.open(now) if r["risk"] == "safe" and r["score"] >= floor]
        return rows[0] if rows else None

    # --- telling V ----------------------------------------------------------------
    @staticmethod
    def line(c):
        tags = [f"score {c['score']:.2f}", f"from {c['source']}", f"~{c['cost_steps']} steps"]
        if c["risk"] != "safe":
            tags.append("needs his yes")
        if c["privacy"] == "personal":
            tags.append("about people: keep it local")
        if c["again_of"]:
            tags.append(f"again, new evidence since [{c['again_of']}]")
        return f"[{c['id']}] {c['question']} ({'; '.join(tags)})"

    def explain(self, cid):
        """Why this question, in full: where it came from, the evidence, each factor."""
        c = self.get(cid)
        if c is None:
            return {"error": f"no question {cid}"}
        cost = min(1.0, c["cost_steps"] / MAX_STEPS)
        parts = {"question": c["question"], "from": c["source"], "state": c["state"],
                 "why": c["why"], "trigger": c["trigger"], "evidence": c["evidence"],
                 "next_step": c["next_step"], "risk": c["risk"], "privacy": c["privacy"],
                 "score": c["score"],
                 "factors": {"novelty": c["novelty"], "usefulness": c["usefulness"],
                             "gain": c["gain"], "cost": round(cost, 2),
                             "interrupt": c["interrupt"]},
                 "weights": WEIGHTS, "tries": c["tries"], "task": c["task"],
                 "outcome": c["outcome"], "ended": c["ended_why"],
                 "spent": (f"{c['steps_used'] or 0} of ~{c['cost_steps']} steps, "
                           f"{c['calls_used'] or 0} model calls")
                 if c["steps_used"] or c["calls_used"] else None}
        return {k: v for k, v in parts.items() if v not in (None, "")}

    def words(self, now=None):
        """For its own time: what it could look into, what it is looking into, and what
        it found lately (negative results too)."""
        now = self.clock() if now is None else now
        out = []
        rows = self.open(now)
        if rows:
            more = len(rows) - SHOWN
            out.append("Questions you could look into (`wonder` pursue: id starts one as a task; "
                       "why: id for the reasons; drop: id if it isn't worth it):\n"
                       + "\n".join("- " + self.line(c) for c in rows[:SHOWN])
                       + (f"\n- and {more} more" if more > 0 else ""))
        going = self.pursuing()
        if going:
            out.append("Looking into now: " + "; ".join(
                f"[{c['id']}] {c['question'][:100]} (task {c['task']})" for c in going))
        ended = self._rows("state IN ('answered','unanswered','stopped') AND closed_at >= ? "
                           "ORDER BY closed_at DESC LIMIT 3", (now - CLOSED_SHOWN_S,))
        if ended:
            out.append("What you found out lately:\n" + "\n".join(
                f"- [{c['id']}] {c['question'][:100]} -> {ENDS[c['state']]}"
                + (f": {c['outcome'][:140]}" if c["outcome"] else "")
                + (f" ({c['ended_why']})" if c["state"] == "stopped" else "")
                for c in ended))
        return out


def day_words(memory, since, limit=8):
    """For the nightly review (Phase 5.3): the questions closed since then, with what was
    found or why they stopped, and how many are still open."""
    if not memory._all("SELECT 1 FROM sqlite_master WHERE type='table' AND name='curiosities'"):
        return ""
    rows = memory._all(
        "SELECT id, question, state, outcome, ended_why, steps_used FROM curiosities "
        "WHERE closed_at >= ? AND state IN ('answered','unanswered','stopped','dropped') "
        "ORDER BY closed_at DESC LIMIT ?", (since, limit))
    still = memory._all("SELECT count(*) FROM curiosities WHERE state IN ('open','pursuing')")[0][0]
    if not rows and not still:
        return ""
    lines = [f"- [{i}] {q[:120]} -> {ENDS[st]}" + (f": {o[:160]}" if o else "")
             + (f" ({w})" if st in ("stopped", "dropped") and w else "")
             + (f", {n} steps" if n else "") for i, q, st, o, w, n in rows]
    return ("Questions you looked into today:\n" + "\n".join(lines) + "\n" if lines else "") \
        + f"Questions still open: {still}."


# --- where questions come from (plain code, no model calls) ----------------------
FAILS_TO_ASK = 2            # the same thing failing this often in TROUBLE_S
FLICKERS_TO_ASK = 2         # looks at one thing contradicted this often in a day
FLICKER_S = 86400.0


def from_failures(troubles):
    """`troubles`: Mind's rows ({"what", "out", "ts"}). The same tool failing again."""
    counts, latest = {}, {}
    for r in troubles:
        counts[r["what"]] = counts.get(r["what"], 0) + 1
        latest[r["what"]] = r
    return [dict(question=f"Why does {what} keep failing for you?", source="failure",
                 trigger=f"{what} failed {n} times lately",
                 evidence=f"latest: {latest[what]['out'][:160]}",
                 why="it keeps getting in the way of what you do",
                 next_step="read the error and try the smallest call that should work")
            for what, n in counts.items() if n >= FAILS_TO_ASK]


def from_observations(memory, now):
    """A thing whose looks keep disagreeing: something about it, or the camera, isn't
    what V thinks."""
    rows = memory._all(
        "SELECT subject, view, count(*) FROM env_changes WHERE state='dismissed' AND "
        "last_ts >= ? GROUP BY subject, view", (now - FLICKER_S,))
    return [dict(question=f"Why do your looks at the {subject} keep disagreeing?",
                 source="observation", trigger=f"{n} looks at it contradicted today",
                 evidence=f"{n} dismissed changes in view {view or 'unnamed'}",
                 why="what you believe is in view depends on it",
                 next_step="look again with `robot` observe and compare with your record",
                 usefulness=0.4, steps=3)
            for subject, view, n in rows if n >= FLICKERS_TO_ASK]


def from_gaps(memory, people=None, gestures=None, limit=3):
    """What it half knows: beliefs it isn't sure of, faces with no name, gestures it
    can't read."""
    out = []
    known = {b["key"] for b in memory.beliefs(limit=500)}
    for p in people or []:
        if "who is " + p["name"] not in known:
            out.append(dict(question=f"Who is {p['name']}?", source="memory gap",
                            trigger=f"seen for {p['frames']} frames", why="you meet them",
                            next_step="ask him at a good moment", usefulness=0.6, steps=2))
    for g in gestures or []:
        if "what " + g["name"] + " means" not in known:
            follows = ", ".join(g.get("followed_by") or []) or "nothing in particular"
            out.append(dict(question=f"What does {g['name']} mean?", source="memory gap",
                            trigger=f"seen {g['seen']} times",
                            evidence=f"usually followed by: {follows}",
                            why="he may be telling you something", steps=3))
    unsure = sorted((b for b in memory.beliefs(limit=500) if b["confidence"] < 0.6),
                    key=lambda b: b["confidence"])[:limit]
    for b in unsure:
        key, value = b["key"].replace("_", " "), str(b["value"]).strip().rstrip(".?!")
        if about_people(f"{key} {value}"):
            # Someone it saw: one plain question for him, about the moment, not a search.
            out.append(dict(question=f"Who was it ({key})? I noted: {value[:110]}",
                            source="memory gap", trigger=f"believed at {b['confidence']:.0%}",
                            why="you met them and aren't sure", next_step="ask him at a good moment",
                            usefulness=0.4, steps=1))
            continue
        out.append(dict(question=f"Is my note right? {key}: {value[:160]}",
                        source="memory gap", trigger=f"believed at {b['confidence']:.0%}",
                        evidence=str(b.get("evidence") or "")[:120] or None,
                        why="you act on it, and you're not sure", steps=2))
    return out


def gather(curious, memory, now, troubles=(), people=None, gestures=None):
    """File what the four sources turn up. Duplicates fold into the open question,
    and a closed one comes back only with new evidence (Curious.add)."""
    added = []
    for q in (from_failures(list(troubles)) + from_observations(memory, now)
              + from_gaps(memory, people, gestures)):
        got = curious.add(**q)
        if got.get("added"):
            added.append(got["id"])
    return added


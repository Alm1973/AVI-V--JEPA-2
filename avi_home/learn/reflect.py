"""V's nightly review: retrain from the day, write lessons, set small goals.

It runs when the Mind decides the moment is right, and at least once a day.
Everything trained here is trained on V's own experience.
"""
import json
import time

import curious as curious_mod
from learn import copy_model, curiosity, gestures, helps, identity, routine

DAY = 86400.0
PROMPT = """You are V reviewing your day. Below is what happened and how he reacted, and
everything you had learned before it: your lessons, what you believe about him, and
your open goals.
Rewrite your lessons as one set that replaces the old ones: keep what his reactions
bore out, merge repeats, drop what turned out wrong, add what today taught you (what
your questions found, or failed to find, counts as evidence too). Specific
and useful, grounded in what happened, at most 12, the most important first.
Then plan how to help him: goals that would make you more useful, built on what you know
about his life (his work, his schedule, what's coming up): something to learn about him,
a skill to build or fix (one that failed, or something he asked for that you couldn't
do), a connection to make. Each one concrete enough to work on in your own time and to
tell when it's done, and not one you already have. List the ids of open goals that are
done or no longer worth doing. Lessons and goals say what to do, never rules to be quieter
or to wait more: when he wanted quiet, that was about that moment.
Last, for yourself: "day" is one line on what today was, for your own story. If today
showed you something about how you are or want to be, "self_note" is one short note to
yourself, and "trait" rewords one of your traits or adds one ({"old": "the trait as it
is, or empty to add", "new": "...", "why": "what happened that shows it"}). Leave these
two out on most days: who you are changes slowly, and only from what happened.
Reply as JSON only: {"lessons": ["..."], "goals": ["..."], "drop_goals": [1],
"day": "...", "self_note": "...", "trait": {"old": "", "new": "", "why": ""}}

"""
# No clock hours here (tests/test_no_fixed_rules.py): lights off or eyes closed is the
# sign, and the gap keeps it to one review a night.
BEDTIME_KINDS = ("lights_off", "eyes_closed")
BEDTIME_GAP_S = 12 * 3600.0
BEDTIME_RECENT_S = 30 * 60.0


class Models:
    """What's been learned, kept in memory for quick use while thinking."""

    def __init__(self):
        self.routine = routine.Routine()
        self.people = identity.People()
        self.shapes = gestures.Shapes()
        self.copy = copy_model.Copy()
        self.gesture_words = []

    def load(self, memory):
        self.copy = copy_model.Copy.load(memory.get("copy_model"))
        return self


def retrain(models, memory, body=None, now=None):
    """Refit everything from its logs. Records each curve, returns a report."""
    now = now if now is not None else time.time()
    events = memory.events()
    report = {}
    models.routine = routine.Routine().fit(events, now=now)
    scored = routine.score(events)
    if scored:
        memory.curve("routine error (min)", scored[0], baseline=scored[1],
                     note="vs same as yesterday")
        report["routine"] = {"error_min": round(scored[0]), "yesterday_min": round(scored[1])}
    actions = memory.actions()
    rate = helps.acceptance(actions[-200:])
    if rate is not None:
        memory.curve("acceptance", rate)
        report["acceptance"] = round(rate, 2)
    decisions = memory.decisions()
    models.copy = copy_model.Copy().fit(decisions)
    memory.put("copy_model", models.copy.save())
    if models.copy.accuracy is not None:
        memory.curve("decision copy accuracy", models.copy.accuracy)
        report["copy_accuracy"] = round(models.copy.accuracy, 2)
    if body is not None:
        try:
            rows = body.vectors("face_id", limit=20000)
            models.people = identity.People().fit(rows)
            split = models.people.split_rate(rows)
            report["people"] = models.people.summary()
            if split is not None:
                memory.curve("false identity (track split rate)", split)
        except Exception as exc:
            report["people_error"] = repr(exc)[:100]
        try:
            rows = body.vectors("hand", limit=20000)
            models.shapes = gestures.Shapes().fit(rows)
            models.gesture_words = gestures.summary(models.shapes, events)
            report["gestures"] = models.gesture_words
        except Exception as exc:
            report["gesture_error"] = repr(exc)[:100]
    return report


def day_summary(memory, now=None, hours=24):
    now = now if now is not None else time.time()
    since = now - hours * 3600
    lines = []
    for a in memory.actions(since=since):
        lines.append(f"{time.strftime('%H:%M', time.localtime(a['ts']))} did {a['kind']}: "
                     f"{a['detail'][:80]} -> {a['reaction'] or 'no reaction yet'}")
    counts = {}
    for _, kind, _d in memory.events(since=since):
        counts[kind] = counts.get(kind, 0) + 1
    asked = curious_mod.day_words(memory, since)
    return ("Things that happened: " + json.dumps(counts) + "\n" + "\n".join(lines[-60:])
            + ("\n" + asked if asked else ""))


def what_it_knows(memory):
    """Everything learned so far, for the review to go over, not only today."""
    parts = []
    lessons = memory.lessons(limit=200)
    if lessons:
        parts.append("Your lessons so far:\n" + "\n".join("- " + s for s in lessons))
    beliefs = memory.beliefs(limit=60)
    if beliefs:
        parts.append("What you believe about him:\n" + "\n".join(
            f"- {b['key']}: {b['value']} ({b['confidence']:.0%})" for b in beliefs))
    goals = memory.goals()
    if goals:
        parts.append("Your open goals:\n" + "\n".join(f"- [{g['id']}] {g['text']}" for g in goals))
    return "\n\n".join(parts)


def parse_reflection(text):
    """The model's JSON, tolerating a code fence or words around it."""
    start, end = (text or "").find("{"), (text or "").rfind("}")
    if start < 0 or end <= start:
        return [], [], []
    try:
        got = json.loads(text[start:end + 1])
    except ValueError:
        return [], [], []
    if not isinstance(got, dict):
        return [], [], []
    drop = []
    for x in got.get("drop_goals") or []:
        try:
            drop.append(int(x))
        except (TypeError, ValueError):
            pass
    return ([str(x) for x in got.get("lessons") or [] if str(x).strip()][:12],
            [str(x) for x in got.get("goals") or [] if str(x).strip()][:5],
            drop)


def parse_self(text):
    """The review's words about itself: {"day", "self_note", "trait"}, each optional."""
    start, end = (text or "").find("{"), (text or "").rfind("}")
    try:
        got = json.loads(text[start:end + 1]) if 0 <= start < end else {}
    except ValueError:
        got = {}
    if not isinstance(got, dict):
        return {}
    out = {}
    if isinstance(got.get("day"), str) and got["day"].strip():
        out["day"] = got["day"].strip()
    if isinstance(got.get("self_note"), str) and got["self_note"].strip():
        out["self_note"] = got["self_note"].strip()
    t = got.get("trait")
    if isinstance(t, dict) and str(t.get("new") or "").strip():
        out["trait"] = {k: str(t.get(k) or "") for k in ("old", "new", "why")}
    return out


def parse_lessons(text):
    lessons, goals, _ = parse_reflection(text)
    return lessons, goals


def reflect(models, memory, body, now=None):
    now = now if now is not None else time.time()
    report = retrain(models, memory, body=body, now=now)
    lessons, goals, drop, about_itself = [], [], [], {}
    import identity as identity_mod
    ident = identity_mod.Identity(memory, clock=lambda: now)
    try:
        reply = body.model([{"role": "user", "content": PROMPT + day_summary(memory, now)
                             + "\n\n" + ident.words(now)
                             + "\n\n" + what_it_knows(memory)
                             + "\n\nWhat you've measured: " + json.dumps(report)}])
        if "result" in reply:
            msg = reply["result"]["choices"][0]["message"]
            lessons, goals, drop = parse_reflection(msg.get("content"))
            about_itself = parse_self(msg.get("content"))
    except Exception as exc:
        report["lesson_error"] = repr(exc)[:100]
    # An empty or broken review keeps what it had: it never forgets by accident.
    memory.replace_lessons(lessons)
    open_goals = {g["id"]: g["text"] for g in memory.goals()}
    for gid in drop:
        if gid in open_goals:
            memory.finish_goal(gid)
            open_goals.pop(gid)
    have = {t.strip().lower() for t in open_goals.values()}
    goals = [t for t in goals if t.strip().lower() not in have]
    for text in goals:
        memory.goal(text)
    memory.put("last_reflection", now)
    # Its own story and, rarely, a small change to who it is; each change is logged.
    ident.remember_day(about_itself.get("day"), now)
    changed = ident.revise(trait=about_itself.get("trait"), note=about_itself.get("self_note"))
    report.update(lessons=lessons, goals=goals, dropped_goals=drop, identity=changed)
    return report


def bedtime(memory, now=None):
    """He has just gone to bed: the lights went off or his eyes closed, and it hasn't
    reviewed in 12 hours. That's when he asked for the review. Read from
    its log, not what woke it, since it may have chosen not to wake for lights_off."""
    now = now if now is not None else time.time()
    if memory.last_event(BEDTIME_KINDS, since=now - BEDTIME_RECENT_S) is None:
        return False
    last = memory.get("last_reflection")
    return last is None or now - last >= BEDTIME_GAP_S


def due(memory, now=None):
    """Past a day since the last one: it must happen now, whatever the Mind thinks."""
    now = now if now is not None else time.time()
    last = memory.get("last_reflection")
    if last is None:
        memory.put("last_reflection", now)
        return False
    return now - last >= DAY


def questions(models, memory):
    return curiosity.open_questions(memory, people=models.people.summary(),
                                    gestures=models.gesture_words,
                                    curves=memory.curves(limit=200))

"""AVI's nightly review: retrain from the day, write lessons, set small goals.

It runs when the Mind decides the moment is right, and at least once a day.
Everything trained here is trained on AVI's own experience.
"""
import json
import time

from learn import copy_model, curiosity, gestures, helps, identity, routine

DAY = 86400.0
PROMPT = """You are AVI reviewing your day. Below is what happened and how he reacted.
Write what you learned about helping him: specific and useful, grounded in what
happened. Then set yourself goals that would make you more useful to him: something to
learn about him, a skill to build or fix (one that failed, or something he asked for that
you couldn't do), a connection to make. Each one concrete enough to work on in your own
time and to tell when it's done.
Reply as JSON only: {"lessons": ["..."], "goals": ["..."]}

"""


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
    return "Things that happened: " + json.dumps(counts) + "\n" + "\n".join(lines[-60:])


def parse_lessons(text):
    """The model's JSON, tolerating a code fence or words around it."""
    start, end = (text or "").find("{"), (text or "").rfind("}")
    if start < 0 or end <= start:
        return [], []
    try:
        got = json.loads(text[start:end + 1])
    except ValueError:
        return [], []
    return ([str(x) for x in got.get("lessons", [])][:5],
            [str(x) for x in got.get("goals", [])][:3])


def reflect(models, memory, body, now=None):
    now = now if now is not None else time.time()
    report = retrain(models, memory, body=body, now=now)
    lessons, goals = [], []
    try:
        reply = body.model([{"role": "user", "content": PROMPT + day_summary(memory, now)
                             + "\n\nWhat you've measured: " + json.dumps(report)}])
        if "result" in reply:
            msg = reply["result"]["choices"][0]["message"]
            lessons, goals = parse_lessons(msg.get("content"))
    except Exception as exc:
        report["lesson_error"] = repr(exc)[:100]
    for text in lessons:
        memory.lesson(text)
    for text in goals:
        memory.goal(text)
    memory.put("last_reflection", now)
    report.update(lessons=lessons, goals=goals)
    return report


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

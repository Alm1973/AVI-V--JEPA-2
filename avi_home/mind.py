"""V's mind: reads what happened, thinks when it's worth it, acts, learns.

It runs in V's own Windows account. The body keeps the camera, the keys, the
goal and his off switch; everything in this folder is V's to change.

    python mind.py [--home DIR]
"""
import difflib
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME))

import alarms as alarms_mod                           # noqa: E402
import attention as attention_mod                     # noqa: E402
import outcomes as outcomes_mod                       # noqa: E402
import plans as plans_mod                             # noqa: E402
import recall as recall_mod                           # noqa: E402
import runtime as runtime_mod                         # noqa: E402
import single as single_mod                           # noqa: E402
import jobs as jobs_mod                               # noqa: E402
import observed as observed_mod                       # noqa: E402
import brief as brief_mod                             # noqa: E402
import curious as curious_mod                         # noqa: E402
import digest as digest_mod                           # noqa: E402
import deferred as deferred_mod                       # noqa: E402
import google_tool                                    # noqa: E402
import identity as identity_mod                       # noqa: E402
import improve as improve_mod                         # noqa: E402
import projects as projects_mod                       # noqa: E402
import state as state_mod                             # noqa: E402
import tasks as tasks_mod                             # noqa: E402
import tools as tools_mod                             # noqa: E402
from body import FAST, MODELS, Body, BodyError        # noqa: E402,F401
from connectors import Connectors                     # noqa: E402
from learn import helps, reflect as reflect_mod       # noqa: E402
from memory import Memory                             # noqa: E402
from skills import Skills                             # noqa: E402

POLL_S = 2.0
LISTEN_S = 0.25             # how often it listens for him while it waits or thinks
MAX_INTERRUPTS = 3          # his new words restart a thought at most this often
HEARTBEAT_S = 20.0
CHECK_IN_MIN = 30.0         # when it gave no time of its own
BACKOFF_S = 120.0           # the models are unreachable
# These happen a lot and rarely need a thought. They still reach the state line
# and count as reactions. V changes this list through `wait`.
QUIET_EVENTS = ("looked_at_avi", "yawn", "eyes_opened", "avi_said", "command",
                "room_brighter", "room_darker",
                "woke_me", "learned_decoy", "mind_note")
# Its own line finishing. It's kept as a turn of the conversation and is never by itself
# a reason to think: a saved `ignore` list from before avi_said existed left the dev
# mind spending a model call on its own echo after every reply (seen live, 2026-11-11).
# avi_unsaid, a line that did not play, still wakes it.
NEVER_WAKE = ("avi_said",)
# His own words and his off switch. No `wait` can drop these: it's how he reaches it.
# new_person: he asked that it always meet anyone new in his room (2026-11-03).
ALWAYS_WAKE = ("reply", "stopped", "code_done", "new_person", "plan_due", "sat_down", "new_day")   # code_done: Claude finished his change
# These are never skipped by the decision copy either.
STRONG = ("reply", "stopped", "new_person")
PEOPLE_FACTS = 6            # what it's shown about each person in view
RUN_ONCE_S = 900.0
STUCK_S = 1800.0            # past any job it would run on purpose
THINK_RETRIES = 2
RETRY_S = 20.0              # when the body can't say how long the models will be out
HURRY_S = 3.0               # the same, with his words waiting
HOLD_S = 10.0               # the longest it holds a thought for a model to come back
HOLD_FOR_HIM_S = 30.0       # and when he's waiting for the answer
RECALL_S = 4 * 3600.0       # how far back it's shown what it did and how it landed
HEARD_S = 12 * 3600.0       # how far back it looks for his last words
STALE_S = 120.0             # words this old aren't a person waiting for an answer
QUICK_S = 1800.0            # how far back it's shown what the quick rules did for him
QUICK_SHOWN = 4
# While he's talking to it a thought is kept small: it's one of few a minute, he's waiting,
# and most of the context is for its own time. This is how much of each block it keeps.
TALK_ACTIONS = 6
TALK_EXPERIENCE = 3
TALK_LESSONS = 3
TALK_BELIEFS = 4
TALK_EVENTS = 4
TALK_LINE = 160             # and the longest a line of it runs
CONVO_S = 600.0             # while he talks, the last this-many seconds of talk are shown
CONVO_TURNS = 8
CONVO_GAP_S = 900.0         # a silence this long ends a conversation; the next line starts a new one
CONVO_CHARS = 2400          # how much of the current conversation it is shown, newest kept
CONVO_LINE = 400            # and the longest one line of it runs
CARRY_THOUGHTS = 6          # what its last thoughts found is carried into the next ones
CARRY_STEPS = 4             # tool results kept from one thought
CARRY_RESULT = 220          # and how much of each result
PROMISE = re.compile(
    r"\bI(?:'ll| will| can)\s+(?:remind|tell|let you know|check|look into|find out|get back|"
    r"have (?:it|that)|send|do (?:it|that)|set (?:it|that)|sort|fix|update)\b[^.?!]*"
    r"\b(?:later|tomorrow|tonight|in the morning|this (?:afternoon|evening)|next \w+|"
    r"when (?:you|he|it|i)|after|before|once|as soon as|in (?:a|an|\d+) (?:minute|min|hour|day)s?|"
    r"at \d|by \d)\b", re.I)
# A reply may carry two lines about its own work: its task, and one thing saved for a
# good moment. Each is at most TALK_LINE long and takes the place of one belief, so a
# reply never grows past the size guard (SmallerThoughts) because of them.
THOUGHT_CALLS = 40          # model calls in one thought, at most
STEP_CALLS = 12             # and in one step of a task
WRAP_UP = ("That's a long thought. Wrap up now: save where you are (`task` checkpoint, "
           "`plan` or `remember`), then `wait`.")
SAVED_SHOWN = 5             # deferred discoveries listed in its own time
NO_SKIP = ("good_moment", "task_step", "curious", "question_closed")   # wakes it made for itself on purpose: the copy can't skip them
RESUME_S = 300.0            # after a restart, his unanswered words this fresh are answered
PROMISE_CHECK_MIN = 20.0    # a promise with nothing saved behind it comes back this soon
KEEPS = ("plan", "set_alarm", "set_goal", "start_job", "task", "defer")   # tools that make a promise real
CARRY_QUIET = ("say", "ask", "wait", "set_goal", "plan", "remember", "lesson", "defer", "task")   # shown elsewhere
# prompt.md marks the parts that are only for its own time between these lines.
OWN_TIME = re.compile(r"^<!--quiet-->\n.*?^<!--/quiet-->\n", re.S | re.M)
MARKS = re.compile(r"^<!--/?quiet-->\n", re.M)
# What he hears when he spoke and it can't think. Said once per stretch of that, not for
# each sentence in it. The body keeps the same words and the same pause (body_api.py), so
# between them it comes out once.
OUT_OF_THINKING = "I heard you, but I'm out of thinking for now."
OUT_OF_THINKING_EVERY_S = 600.0
BAD_CALL = ("That tool call wasn't valid. Your body's tools go through `robot`, like "
            "robot(name=\"lamp\", args={\"action\": \"on\"}). The rest open with `workshop`.")
# Text written about him in the third person is a note to itself, not something to say.
ABOUT_HIM = re.compile(r"\b(he|him|his|he's|Shaurya)\b", re.I)
TEXT_IS_PRIVATE = ("That text reached only you: he hears nothing unless you call `say`. If "
                   "you meant to answer him, say it to him now; if not, `wait`.")
# He asked that it never forget to introduce itself to someone new (2026-11-03). The
# model is told to; if a thought about a new face ends without it, these are said.
INTRO = "Hi, I'm V, a robot Shaurya built. What's your name?"
HIM_LATELY_S = 900.0        # a new face this soon after his is probably his
NEAR_KNOWN = 0.30           # a "new" face this close to a known one may not be new
INTRO_TOO = "I'm V, by the way, a robot Shaurya built."
INTRODUCED = re.compile(r"\b(I'?m|I am|my name is|name's|call me|called)\s+V\b", re.I)
MAX_MESSAGE_CHARS = 28000   # older tool output is dropped past this
SAT_DOWN_S = 45.0           # at his desk this long, face in view: settled, a good moment
NEW_DAY_GAP_S = 3 * 3600.0  # not seen up and about this long, then a new date: his day starts
CONFUSED = re.compile(r"(not sure what you mean|you'?ve lost me|lost me there|i don'?t follow|"
                      r"lost my train of thought|what were you going to say|"
                      r"what do you mean|didn'?t catch|heard about what|not sure what .{0,20} "
                      r"(was|is) about|fill me in)", re.I)
GREETED = re.compile(r"\b(welcome back|hi|hey|hello|good (morning|afternoon|evening))\b", re.I)
WAKE_TALK = re.compile(r"\b(alarm|wake|morning|tomorrow|sleep|bed ?time|get up)\b", re.I)
ASKS_ABOUT_IT = re.compile(r"\b(you (good|ok|okay|alright|all right)|what'?s wrong|what happened|"
                           r"anything (to share|you want|wrong)|how are you|are you (ok|okay|good)|"
                           r"everything (ok|okay|good|alright|fine)|what'?s up with you|problem)", re.I)
# He asks what it saw or what changed: only then is a reply shown its record of changes.
ASKS_SEEN = re.compile(
    r"\b(what (did|do|have|can) you (see|seen|notice|noticed)|(did|have) you (see|seen|notice|noticed)|"
    r"what('?s| is| has)? ?(changed|moved|different)|(anything|something|someone|anyone) "
    r"(change|changed|move|moved|different|come|came)|while i was (gone|away|out)|"
    r"where('?s| is| did| are) (my|the))\b", re.I)
# He asks what it's doing, or why: only then does a reply's task line carry why
# (Phase 5). The size guard has no room for it in every reply.
ASKS_DOING = re.compile(
    r"\b(what (are|were|r) (you|u) (up to|doing|working on|busy with|on)|what'?s (that|this) (task|for)|"
    r"why (are|were|did) you|what for|how come|what(?:'?s| is) your task)\b", re.I)
SEEN_TALK = 3               # changes shown in a reply when he asks
SEEN_OWN = 6                # and in its own time
TROUBLE_S = 6 * 3600.0      # how far back it's shown what went wrong for it
TROUBLE = re.compile(r"^(failed|it failed|error)|\berror\b|\"(found|looked|ok)\": false|"
                     r"couldn'?t|can'?t recognise|traceback|timed out", re.I)
TROUBLE_TOOLS = ("robot", "look", "google", "shell", "python", "run_skill", "start_job",
                 "web_search", "web_fetch", "screen_read", "screen_act", "make_skill")
MAIL_CHECK_S = 300.0        # how often to look for new mail, once it has an account
# Phase 5: questions it could look into (curious.py). Gathered from its own records in
# plain code, no model call; a "curious" wake offers the best safe one when it has time.
GATHER_S = 1800.0           # how often it files what its records turn up
CURIOUS_GAP_S = 3600.0      # between two curious wakes
CURIOUS_DAILY = 3           # curious wakes a day: each may start a task (a budget on model calls)
CURIOUS_FLOOR = 0.3         # a question scoring under this isn't worth a wake by itself


class Mind:
    def __init__(self, body, memory, home, clock=time.time, sleep=time.sleep, log=print):
        self.body = body
        self.memory = memory
        self.home = str(home)
        self.clock = clock
        self.sleep = sleep
        self.log = log
        self.skills = Skills(os.path.join(self.home, "skills"))
        self.jobs = jobs_mod.Jobs(os.path.join(self.home, "jobs"), self.skills, self.home,
                                  clock=clock)
        self.alarms = alarms_mod.Alarms(self.home, memory, clock=clock)
        self.plans = plans_mod.Plans(memory, clock=clock)
        self.attention = attention_mod.Attention(memory, clock=clock)
        self.deferred = deferred_mod.Deferred(memory, clock=clock)
        self.runtime = runtime_mod.Runtime(memory, clock=clock)
        self.tasks = tasks_mod.Tasks(memory, clock=clock)
        self.curious = curious_mod.Curious(memory, clock=clock)
        self.projects = projects_mod.Projects(memory, home, clock=clock)
        self.improve = improve_mod.Improve(memory, clock=clock)
        self.last_gather = 0.0
        self.observed = observed_mod.Observed(memory, clock=clock)
        self.task_saved = set()           # tasks this thought saved a checkpoint for
        self.wondered = set()             # questions this thought started or closed (Phase 5.7)
        self.step_task = None             # the task whose step this thought is (Phase 6.2)
        self.status = None                # its runtime state, set each tick
        self.seated_since = None          # his face at the desk, without a break, since
        self.connectors = Connectors(os.path.join(self.home, "connectors"))
        self.tools = tools_mod.Tools(body, memory, self.skills, self.connectors,
                                     self.home, mind=self)
        # Its own Google connection: the brief fetches off the mind's thread, and the
        # API client isn't safe to share across threads.
        self.brief = brief_mod.Brief(memory, google_tool.Google(self.home), clock)
        self.brief_fetched, self.brief_fetching = None, False
        self.outcomes = outcomes_mod.Outcomes(memory, clock)
        self.models = reflect_mod.Models().load(memory)
        self.after = memory.get("after", 0)
        # The very first look is history from before it existed, not news.
        self.seen_bus = memory.get("after", None) is not None
        # Think once on first waking. After a restart, keep the time it chose: restarts
        # happen for reasons of their own, and each thought is out of a small budget.
        self.next_think = memory.get("next_think", clock())
        self.ignore = set(memory.get("ignore", list(QUIET_EVENTS)))
        # A quiet default added after this memory was made is applied once. A saved list
        # never used to pick new ones up, and what V itself chose to `notice` since is
        # left alone. A memory from before this was tracked starts from today's defaults.
        known = memory.get("quiet_known")
        if known is None:
            memory.put("quiet_known", sorted(QUIET_EVENTS))
        elif set(QUIET_EVENTS) - set(known):
            self.ignore |= set(QUIET_EVENTS) - set(known)
            memory.put("ignore", sorted(self.ignore))
            memory.put("quiet_known", sorted(QUIET_EVENTS))
        self.pending = self.unanswered()  # events that should wake it
        self.heard = []                   # his latest words
        self.not_before = 0.0             # the models are down until then
        self._robot_words = None
        self.restart_wanted = None
        self.last_beat = 0.0
        self.last_tick = clock()
        self.waited = False
        self.told_at = None               # when it last told him it couldn't think
        self.state = {}
        self.next_mail = clock()
        self.mail_seen = set(memory.get("mail_seen", []))

    # --- what wait sets ---------------------------------------------------
    def plan_wait(self, minutes=None, ignore=None, notice=None, why=None):
        minutes = CHECK_IN_MIN if minutes is None else max(0.5, float(minutes))
        self.next_think = self.clock() + minutes * 60.0
        self.memory.put("next_think", self.next_think)
        self.waited = True
        if ignore or notice:
            self.ignore = (self.ignore | set(ignore or ())) - (set(notice or ()) - set(NEVER_WAKE))
            self.memory.put("ignore", sorted(self.ignore))

    # --- reading the world ------------------------------------------------
    def read_events(self):
        got = self.body.events(self.after)
        for ev in got["events"]:
            if ev["kind"] == "scene":
                # One look by its detector (Phase 4). It goes into the record of what
                # it has observed, where a change is believed only once it has been
                # seen again. It is not something to think about, and is not kept twice.
                seen = self.observed.scene(ev.get("detail"), self.clock())
                # A confirmed change that matters wakes it (his decision, 2026-11-12).
                # Minor ones, and any it chose to ignore, wait for its next thought.
                if self.seen_bus and "saw_change" not in self.ignore:
                    worth = self.observed.wake(seen["confirmed"], self.clock())
                    if worth:
                        self.pending.append({"kind": "saw_change", "ts": self.clock(), "detail": {
                            "seen": [self.observed.line(c, self.clock()) for c in worth[:3]]}})
                continue
            self.memory.event(ev)
            self.observed.event(ev)
            self.outcomes.on_event(ev)
            if ev["kind"] == "stopped":
                self.jobs.stop(why="he stopped me")     # his off switch ends them too
            if ev["kind"] in ("reply", "command"):
                self.heard = (self.heard + [str((ev.get("detail") or {}).get("text") or "")])[-3:]
            self.record_turn(ev)
            if ev["kind"] in NEVER_WAKE:
                continue
            if self.seen_bus and (ev["kind"] in ALWAYS_WAKE or ev["kind"] not in self.ignore):
                self.pending.append(ev)
        self.seen_bus = True
        self.after = got["head"]
        self.memory.put("after", self.after)

    def unanswered(self):
        """After a restart: his last words, heard but never answered because the mind
        stopped mid-thought (Phase 2.6). Fresh ones are answered now; older ones are
        still in the conversation it is shown, and he isn't waiting any more."""
        turns = self.memory.conversation(self.clock(), CONVO_GAP_S)
        if not turns or turns[-1]["who"] != "him" or turns[-1]["via"] == "quick":
            return []
        last = turns[-1]
        if self.clock() - last["ts"] > RESUME_S:
            return []
        self.log("picking up his unanswered words from before the restart")
        return [{"seq": 0, "ts": last["ts"], "kind": "reply",
                 "detail": {"text": last["text"], "called": True, "resumed": True}}]

    def keep_promise(self, spoken, kept):
        """It told him it would do something later, and saved nothing to make that
        happen: a commitment that lived only in one thought (Phase 2.5). It becomes a
        plan that wakes it soon, so it is either done, planned for its real time, or
        he is told it can't. Returns the plan made, or None."""
        if kept:
            return None
        said = next((line for line in spoken if PROMISE.search(line or "")), None)
        if not said:
            return None
        at = time.strftime("%Y-%m-%d %H:%M", time.localtime(self.clock() + PROMISE_CHECK_MIN * 60.0))
        out = self.plans.add(f'You told him: "{said[:200]}" and nothing is saved to make it '
                             f"happen. Do it now, or `plan` it for its real time, or tell him "
                             f"you can't.", at=at)
        self.log(f"a promise with nothing behind it became plan {out.get('id')}: {said[:80]}")
        return out

    def carry(self, found):
        """Keep what this thought's tools returned for the next thoughts (Phase 2): each
        thought used to start with nothing of what the last one had just looked up."""
        if not found:
            return
        kept = (self.memory.get("carry", []) or []) + [
            {"ts": self.clock(), "steps": found[-CARRY_STEPS:]}]
        self.memory.put("carry", kept[-CARRY_THOUGHTS:])

    def _carried(self, now):
        """Results from its last thoughts, while the same conversation or work is going."""
        rows = [c for c in (self.memory.get("carry", []) or [])
                if now - c.get("ts", 0) <= CONVO_GAP_S]
        if not rows:
            return None
        out = []
        for c in rows:
            for st in c.get("steps") or []:
                out.append(f"- {time.strftime('%H:%M', time.localtime(c['ts']))} {st['tool']} "
                           f"{st['args']} -> {st['out']}")
        return ("What your last thoughts already found (yours to use; don't look it up "
                "again unless it may have changed):\n" + "\n".join(out[-CARRY_THOUGHTS * 2:]))

    def _open_question(self, now, words):
        """Its own last line was a question he hasn't answered yet."""
        turns = self.memory.conversation(now, CONVO_GAP_S)
        if words or not turns or turns[-1]["who"] != "you":
            return None
        last = turns[-1]["text"].rstrip()
        if not last.endswith("?"):
            return None
        return (f"You asked him {state_mod._ago(now, turns[-1]['ts'])}: {json.dumps(last[:200])} "
                "and he hasn't answered. Don't ask it again; wait, or move on.")

    def record_turn(self, ev):
        """Keep the conversation as it was said (Phase 2): his words meant for it, what
        the quick rules answered, and its own lines once they were actually heard
        (avi_said comes only after the sound finished)."""
        d = ev.get("detail") or {}
        kind, ts = ev.get("kind"), ev.get("ts")
        if kind == "reply":
            self.memory.turn("him", d.get("text"), "typed" if d.get("typed") else "voice",
                             ts, CONVO_GAP_S)
        elif kind == "command":
            self.memory.turn("him", d.get("text"), "quick", ts, CONVO_GAP_S)
            if d.get("said"):
                self.memory.turn("you", str(d["said"]), "quick", (ts or 0) + 0.5, CONVO_GAP_S)
        elif kind == "avi_said":
            self.memory.turn("you", d.get("text"), "voice", ts, CONVO_GAP_S)

    def ring_alarms(self, now):
        """An alarm's job starts on time without a thought: he may be asleep, and a
        thought can wait on the models. It only thinks when one couldn't start or its
        time went by while it was down."""
        for alarm, late in self.alarms.take_due():
            detail = {"id": alarm["id"], "skill": alarm["skill"], "args": alarm["args"]}
            if late:
                self.pending.append({"kind": "alarm_missed", "ts": now, "detail": detail})
                continue
            ok, out = self.jobs.start(alarm["skill"], alarm["args"])
            self.log(f"alarm {alarm['id']}: {out}")
            if not ok:
                self.pending.append({"kind": "alarm_failed", "ts": now,
                                     "detail": dict(detail, why=out)})

    def keep_brief(self):
        """His next events and new important mail, fetched off this thread (a slow Google
        call mustn't hold up his words) and kept on it."""
        if self.brief_fetched is not None:
            self.brief.store(self.brief_fetched)
            self.brief_fetched = None
        if self.brief_fetching or self.talking():
            return
        try:
            due = self.brief.due()
        except Exception:
            return
        if not due:
            return
        self.brief_fetching = True

        def fetch():
            try:
                self.brief_fetched = self.brief.fetch()
            except Exception as exc:
                self.brief_fetched = []
                self.log(f"couldn't make the brief: {exc!r}")
            finally:
                self.brief_fetching = False
        threading.Thread(target=fetch, name="brief", daemon=True).start()

    def check_mail(self):
        """New mail wakes it, like anything else that happens."""
        now = self.clock()
        if now < self.next_mail or not self.tools.mail.ready():
            return
        self.next_mail = now + MAIL_CHECK_S
        try:
            fresh = self.tools.mail.read(limit=10)
        except Exception as exc:
            self.next_mail = now + 3600.0
            self.log(f"couldn't read mail: {exc!r}")
            return
        for m in fresh:
            key = f"{m['from']}|{m['date']}|{m['subject']}"
            if key in self.mail_seen:
                continue
            self.mail_seen.add(key)
            ev = {"ts": now, "kind": "email",
                  "detail": {"from": m["from"], "subject": m["subject"]}}
            self.memory.event(ev)
            self.pending.append(ev)
        self.memory.put("mail_seen", sorted(self.mail_seen)[-500:])

    def run_once(self):
        """A script left in run_once/ runs once, as this account. It's how the body's
        checks find out what this account can and can't reach."""
        folder = os.path.join(self.home, "run_once")
        try:
            names = [n for n in os.listdir(folder) if n.endswith(".py")]
        except OSError:
            return
        for name in names:
            path = os.path.join(folder, name)
            running = path + ".running"
            os.replace(path, running)
            threading.Thread(target=self._run_script, args=(running, path[:-3] + ".out"),
                             daemon=True).start()

    def _run_script(self, script, out):
        with open(out, "w") as f:
            try:
                subprocess.run([sys.executable, script], stdout=f, stderr=subprocess.STDOUT,
                               timeout=RUN_ONCE_S, cwd=self.home,
                               env={**os.environ, "PYTHONIOENCODING": "utf-8:replace"})
            except subprocess.TimeoutExpired:
                f.write("timed out\n")
        os.replace(script, script[:-len(".running")] + ".done")

    def echoes_him(self, text):
        """Is this only his own words coming back? A small model will do that."""
        said = " ".join(str(text or "").lower().split())
        return any(difflib.SequenceMatcher(None, said, " ".join(h.lower().split())).ratio() > 0.8
                   for h in self.heard)

    def memory_view(self):
        now = self.clock()
        recent = self.memory.actions(limit=20)
        spoke = [a for a in recent if a["kind"] in tools_mod.SPOKEN]
        rewards = [a["reward"] for a in recent if a["reward"] is not None]
        return {"since_spoke_min": (now - spoke[-1]["ts"]) / 60.0 if spoke else 9999.0,
                "last_reward": rewards[-1] if rewards else 0.0}

    def predictions(self):
        return self.models.routine.predictions(self.clock())

    def fresh(self, ev):
        """Is this reply recent enough that he is still waiting for it?"""
        return self.clock() - (ev.get("ts") or self.clock()) < STALE_S

    def talking(self):
        """Is he waiting on it? Words just said are on its mind; old ones are not."""
        return any(e["kind"] == "reply" and self.fresh(e) for e in self.pending)

    def tell_outage(self, events):
        """He spoke and it can't think. Silence is the worst answer, so it says so, once
        for the stretch rather than for each thing he says in it. No model call."""
        mine = [e for e in events
                if e["kind"] == "reply" and not e.get("told") and self.fresh(e)]
        for e in mine:
            e["told"] = True
        now = self.clock()
        if not mine or (self.told_at is not None
                        and now - self.told_at < OUT_OF_THINKING_EVERY_S):
            return False
        try:
            out = self.body.say(OUT_OF_THINKING)
        except BodyError as exc:
            self.log(f"couldn't tell him I'm out of thinking: {exc}")
            return False
        said = bool(isinstance(out, dict) and (out.get("said") or out.get("speaking")))
        if said:
            self.told_at = now
        self.log(f"told him I can't think: {out}")
        return said

    # --- deciding whether to think ------------------------------------------
    def notice_his_day(self, now):
        """Good moments it makes for itself. `new_day`: the first sight of him on a new
        date, for its plan for his day. `sat_down`: settled at his desk, face in view for
        SAT_DOWN_S, the moment for what it saved to tell him, and the first of the day."""
        st = self.state
        here = bool(st.get("here"))
        today = time.strftime("%Y-%m-%d", time.localtime(now))
        settled = here and (st.get("faces") or 0) > 0 and not st.get("lying")
        if not settled:
            self.seated_since = None
            return
        # A new date, after a long stretch without him up and about (asleep, or out): his
        # day starts. Up past midnight at the desk isn't a new day.
        last = self.memory.get("settled_at")
        if (last is not None and now - last >= NEW_DAY_GAP_S
                and self.memory.get("new_day") != today):
            self.memory.put("new_day", today)
            self.pending.append({"kind": "new_day", "ts": now, "detail": {
                "day": time.strftime("%A", time.localtime(now)), "date": today}})
        if last is None or now - last >= 60.0:
            self.memory.put("settled_at", now)
        self.seated_since = self.seated_since or now
        visit = st.get("here_since") or 0
        if now - self.seated_since < SAT_DOWN_S or self.memory.get("sat_for") == visit:
            return
        self.memory.put("sat_for", visit)
        to_tell = [f"[{r['id']}] {r['text']}" for r in self.plans.for_his_desk()]
        first = self.memory.get("sat_day") != today
        self.memory.put("sat_day", today)
        saved = self.deferred.offerable(now)          # discoveries kept for a moment like this
        if to_tell or first or saved:
            self.pending.append({"kind": "sat_down", "ts": now, "detail": dict(
                {"to_tell": to_tell} if to_tell else {}, **({"first_today": True} if first else {}),
                **({"saved": saved} if saved else {}))})

    def good_moment(self, now):
        """A conversation has wound down, he's still there, and something is saved for a
        moment like this: one thought, once per conversation, to look at it. Whether
        to say any of it stays V's call. No model call when nothing is saved."""
        if self.pending or not self.deferred.offerable(now):
            return
        turns = self.memory.conversation(now, CONVO_GAP_S)
        if not turns or self.memory.get("break_for") == turns[0]["ts"]:
            return
        why = self.attention.natural_break(self.state, self.pending, now)
        if not why or "wound down" not in why:
            return
        self.memory.put("break_for", turns[0]["ts"])
        self.pending.append({"kind": "good_moment", "ts": now, "detail": {"why": why}})

    def note_trouble(self, name, args, out):
        """What went wrong for it, so it can see a pattern and offer to have it fixed."""
        text = str(out or "")
        if name not in TROUBLE_TOOLS or not TROUBLE.search(text[:400]):
            return
        what = name if name != "robot" else f"robot {args.get('name')}"
        rows = [r for r in self.memory.get("troubles", []) if self.clock() - r["ts"] < TROUBLE_S]
        rows.append({"ts": self.clock(), "what": what,
                     "args": json.dumps(args.get("args", args))[:80], "out": text[:140]})
        self.memory.put("troubles", rows[-20:])

    def troubles(self, limit):
        now = self.clock()
        rows = [r for r in self.memory.get("troubles", []) if now - r["ts"] < TROUBLE_S]
        counts = {}
        for r in rows:
            counts[r["what"]] = counts.get(r["what"], 0) + 1
        latest = {}
        for r in rows:
            latest[r["what"]] = r
        out = sorted(latest.values(), key=lambda r: -r["ts"])[:limit]
        return [f"{r['what']} {r['args']} -> {r['out']}"
                + (f" ({counts[r['what']]} times)" if counts[r["what"]] > 1 else "")
                for r in out]

    def working(self):
        """Work of its own that is going, in a few words, or None."""
        active = [t for t in self.tasks.open() if t["state"] == "active"]
        if active:
            return "your task " + tasks_mod.Tasks.line(active[0], short=90)
        jobs = self.jobs.words()
        return ("jobs running: " + "; ".join(jobs))[:120] if jobs else None

    def next_step(self, now):
        """Resource-aware scheduling of its own work: with nothing else waiting, he not
        talking to it, nothing it needs short and the arm still, the task whose step is
        due gets one thought. Bounded by the task's own limits and DAILY_STEPS."""
        if self.pending or now < self.not_before:
            return None
        if not self.runtime.may("task", self.status)[0]:
            return None
        t = self.tasks.due(now)
        if t is None:
            return None
        self.pending.append({"kind": "task_step", "ts": now, "detail": {
            "id": t["id"], "step": t["steps"] + 1, "of": t["max_steps"]}})
        return t

    def gather(self, now):
        """File the questions its own records turn up (Phase 5.1): no model call."""
        if now - self.last_gather < GATHER_S:
            return []
        self.last_gather = now
        now_troubles = [r for r in self.memory.get("troubles", []) if now - r["ts"] < TROUBLE_S]
        try:
            people, gestures = self.models.people.summary(), self.models.gesture_words
        except Exception:                       # a model that isn't fitted yet
            people, gestures = [], []
        added = curious_mod.gather(self.curious, self.memory, now, now_troubles, people, gestures)
        if added:
            self.log(f"new questions: {added}")
        return added

    def _curious_today(self, now):
        today = time.strftime("%Y-%m-%d", time.localtime(now))
        got = self.memory.get("curious_wakes") or {}
        return today, (got.get("n", 0) if got.get("day") == today else 0), got.get("at", 0.0)

    def wonder_moment(self, now):
        """Phase 5.2: it has time and nothing of its own going: one thought is offered
        to look into the best safe question, or one of its own. V decides. Bounded by
        CURIOUS_DAILY and CURIOUS_GAP_S, and by everything a task step needs."""
        if self.pending or now < self.not_before:
            return None
        if not self.runtime.may("task", self.status)[0]:
            return None
        if any(t["state"] == "active" for t in self.tasks.open()) or self.curious.pursuing():
            return None
        today, n, last = self._curious_today(now)
        if n >= CURIOUS_DAILY or now - last < CURIOUS_GAP_S:
            return None
        best = self.curious.best(now, floor=CURIOUS_FLOOR)
        if best is None:
            return None
        self.memory.put("curious_wakes", {"day": today, "n": n + 1, "at": now})
        self.pending.append({"kind": "curious", "ts": now, "detail": {
            "id": best["id"], "question": best["question"][:120], "score": best["score"]}})
        return best

    def assess(self, now, body_ok=True):
        """Its runtime state for this tick: idle, active, conversation, degraded, paused."""
        self.status = self.runtime.assess(
            self.state, self.attention.interaction(self.state, self.pending, now),
            working=self.working(), body_ok=body_ok,
            models_out_s=max(0.0, self.not_before - now), now=now)
        return self.status

    def wants_to_think(self):
        now = self.clock()
        if now < self.not_before:
            return None
        if self.status and self.status["state"] == "paused":
            # He pressed stop, or paused it. Only his words and what's urgent get a
            # thought; the rest stays pending, and its check-in waits, until it lifts.
            if any(e["kind"] == "reply" or self.attention.urgent(e, now) for e in self.pending):
                return ", ".join(sorted({e["kind"] for e in self.pending}))
            return None
        if self.pending:
            if self.attention.hold(self.pending, now):
                # He's mid-exchange with it and none of this is urgent: it waits for
                # his next line or the lull, rather than a thought cutting across him.
                return None
            return ", ".join(sorted({e["kind"] for e in self.pending}))
        if now >= self.next_think:
            return "your check-in"
        return None

    def tick(self):
        now = self.clock()
        self.last_tick = now
        if now - self.last_beat >= HEARTBEAT_S:
            self.last_beat = now
            answer = self.body.heartbeat(os.getpid())
            if answer.get("enabled") is False:
                return "off"
        self.run_once()
        self.read_events()
        for done in self.jobs.take_ended():
            self.pending.append({"kind": "job_ended", "ts": now, "detail": done})
        self.ring_alarms(now)
        self.check_mail()
        self.keep_brief()
        try:
            self.state = self.body.state()
        except BodyError:
            self.assess(now, body_ok=False)
            return "body"
        self.outcomes.expire(here=bool(self.state.get("here")))
        paused = not self.runtime.may("event", self.assess(now))[0]
        if not paused:
            # Drafts he approved (Phase 6.2): each runs once, as written; V hears how it went.
            for done in self.tools.run_approved():
                self.log(f"ran approved draft {done['id']} ({done['tool']}): {done['result'][:120]}")
                self.pending.append({"kind": "approved", "ts": now, "detail": done})
        self.notice_his_day(now)
        if not paused:
            self.good_moment(now)
        # While paused a plan stays on its list, where a restart can't lose it.
        for p in ([] if paused else self.plans.take_due(now)):
            if p.get("task") is not None:          # a task it paused until now
                self.log(f"picking task {p['task']} up again: {self.tasks.resume(p['task'])}")
            self.pending.append({"kind": "plan_due", "ts": now,
                                 "detail": {"id": p["id"], "plan": p["text"]}})
        for t in self.tasks.expire(now):
            self.log(f"task {t['id']} stopped: its time ran out")
        for c in self.curious.settle(self.tasks):
            self.log(f"question {c['id']} {c['state']}: {(c['outcome'] or c['ended_why'] or '')[:120]}")
            # Event-triggered reflection (Phase 5.3): one thought on what it found, or
            # why it stopped, while it's fresh. What it does with it is its call.
            self.pending.append({"kind": "question_closed", "ts": now, "detail": {
                "id": c["id"], "question": c["question"][:120], "ended": curious_mod.ENDS[c["state"]],
                "found": (c["outcome"] or "")[:200], "why": c["ended_why"]}})
        self.gather(now)
        self.next_step(now)
        self.wonder_moment(now)
        if (reflect_mod.due(self.memory, now)
                or reflect_mod.bedtime(self.memory, now)):
            self.reflect_now()
        if now < self.not_before and self.not_before - now > HOLD_FOR_HIM_S:
            # Not even trying until then, and he has just spoken.
            self.tell_outage(self.pending)
            # Nor can it meet someone new, who may be gone by then.
            self.introduce(self.pending, [])
        trigger = self.wants_to_think()
        if trigger is None:
            return None
        features = state_mod.features(self.state, self.memory_view())
        strong = any(e["kind"] in STRONG + NO_SKIP for e in self.pending)
        # Its own check-ins are where it works on its goals and builds skills, so the
        # copy, which learns that most moments need nothing, never skips those.
        if (not strong and trigger != "your check-in"
                and self.models.copy.should_skip(features)):
            # An obvious moment: nothing to do, and a thought saved.
            self.memory.decision(trigger, features, False, by="copy")
            self.pending = []
            self.next_think = now + CHECK_IN_MIN * 60.0
            return "skipped"
        self.think(trigger, features)
        return "thought"

    # --- thinking -----------------------------------------------------------
    def context(self, trigger, features):
        talking = self.talking()
        cut = (lambda text: text[:TALK_LINE]) if talking else (lambda text: text)
        lines = ["Right now: " + state_mod.describe(self.state, self.predictions()) + "."]
        people = self.people_in_view()
        if people:
            lines.append(people)
        words = [e for e in self.pending if e["kind"] == "reply"]
        others = [e for e in self.pending if e["kind"] != "reply"]
        now = self.clock()
        if others:
            # The most pressing ones when there are more than fit, still in the order
            # they happened (Phase 3: it used to be simply the newest).
            top = self.attention.rank(others, now)[:TALK_EVENTS if talking else 12]
            shown = [e for e in others if any(e is t for t, _ in top)]
            lines.append("What just happened: " + "; ".join(
                f"{e['kind']} ({state_mod._ago(now, e.get('ts') or now)}) "
                f"{json.dumps(e.get('detail') or {})}"
                for e in shown))
        if not talking:
            lines.append("These don't wake you: " + ", ".join(sorted(self.ignore)) + ".")
            # What it's on, what he's doing, what speaking up would cost, what it has
            # already said. Facts for its judgement; nothing here is a limit.
            lines.append(attention_mod.Attention.words(
                self.attention.picture(self.state, self.pending, now), outcomes_mod.PLAIN)
                + "\n" + runtime_mod.Runtime.words(self.status or self.assess(now), now))
        did = self.memory.actions(since=now - RECALL_S)
        if did:
            # The same thing done again in a row, with the same reaction, is one line with
            # a count, not the same words over and over (2026-11-30).
            rows = []
            for a in did[-(TALK_ACTIONS if talking else 10):]:
                at = time.strftime('%H:%M', time.localtime(a['ts']))
                what = (f"{self._did(a)} -> "
                        f"{outcomes_mod.PLAIN.get(a['reaction'], a['reaction'] or 'nothing yet')}")
                if rows and rows[-1][2] == what:
                    rows[-1][1], rows[-1][3] = at, rows[-1][3] + 1
                else:
                    rows.append([at, at, what, 1])
            lines.append("What you did lately, and how he reacted:\n" + "\n".join(
                f"- {first}" + (f"-{last}" if n > 1 else "") + f" {what}"
                + (f" ({n} times)" if n > 1 else "") for first, last, what, n in rows))
            if not words:
                lines.append(self._his_silence(now, did))
        # Shown while the conversation is still going, not only mid-reply: a thought a
        # few minutes later used to start with none of it (Phase 2).
        convo = self._conversation(now, did, words)
        if convo:
            lines.append(convo)
        for more in (self._carried(now), self._open_question(now, words)):
            if more:
                lines.append(more)
        jobs = self.jobs.words()
        if jobs:
            lines.append("Jobs you have running: " + "; ".join(jobs))
        extra = self._task_words(now, talking, words) + self._saved_words(now, talking)
        lines += extra
        seen = self._seen_words(now, talking, words, room=TALK_BELIEFS - 1 - len(extra))
        lines += seen
        # Mid-reply, each change shown is in place of one belief: the size of a reply.
        extra = extra + [None] * (seen[0].count("\n- ") if talking and seen else 0)
        plans = self.plans.words(limit=3 if talking else None)
        if plans:
            lines.append("Plans you made (`plan` done: id when done):\n" + "\n".join(
                "- " + cut(p) for p in plans))
        # While he talks, its own troubles only when he asks how it is: they were tacked
        # onto four replies in a row one morning ("Also, my bed search keeps failing",
        # 2026-11-06), and "sorry about the garbled lines" ran for an hour.
        troubles = self.troubles(2 if talking else 5) if not talking or any(
            ASKS_ABOUT_IT.search((e.get("detail") or {}).get("text") or "")
            for e in words) else []
        if troubles:
            lines.append("What went wrong for you lately:\n" + "\n".join(
                "- " + cut(t) for t in troubles))
        # The real schedule, so it never repeats a stale one ("it won't ring this
        # morning", after it had been fixed, 2026-11-07). Mid-talk only if he's on it.
        if not talking or any(WAKE_TALK.search((e.get("detail") or {}).get("text") or "")
                              for e in words):
            wake = self.state.get("wake_alarm_next")
            lines.append((f"His wake-up alarm next rings: {wake}." if wake
                          else "His wake-up alarm isn't set to ring this week.")
                         # At 3 AM on a Saturday "wake me up at 7 tomorrow" went to Sunday.
                         + (" Past midnight, before he's slept, his \"tomorrow\" is this "
                            "morning." if talking else ""))
        alarms = self.alarms.words()
        if alarms:
            lines.append("Alarms set (each starts its skill as a job then): " + "; ".join(alarms))
        quick = self._quick_rules(now)
        if quick:
            lines.append(quick)
        seen = helps.experience(self.memory.actions(limit=400),
                                state_mod.situation_key(features))
        if seen:
            lines.append("Your experience so far:\n" + "\n".join(
                "- " + cut(s) for s in seen[:TALK_EXPERIENCE if talking else None]))
        # The ones that bear on what's being said, not only the newest (Phase 2.3).
        newest = " ".join(str((e.get("detail") or {}).get("text") or "") for e in words)
        about = " ".join(t["text"] for t in self.memory.conversation(now, CONVO_GAP_S)[-6:])
        lessons = [l for l, _ in recall_mod.rank(
            self.memory.lessons(limit=50), lambda l: l, about, newest,
            limit=TALK_LESSONS if talking else 8, keep_recent=1)]
        if lessons:
            lines.append("Lessons you wrote:\n" + "\n".join("- " + cut(s) for s in lessons))
        beliefs = recall_mod.rank(
            self.memory.beliefs(limit=1000), lambda b: f"{b['key'].replace('_', ' ')} {b['value']}",
            about, newest, limit=max(1, TALK_BELIEFS - len(extra)) if talking else 12,
            keep_recent=1 if talking else 2,
            updated_of=lambda b: b["updated"], now=now)
        if beliefs:
            lines.append(
                ("What you believe:\n" if talking else
                 "What you believe (how sure, how old; the ones closest to what's going on):\n")
                + "\n".join(
                    cut(f"- {b['key']}: {b['value']}")
                    + f" ({b['confidence']:.0%}, {recall_mod.age(now, b['updated'])}"
                    + (f"; from: {str(b['evidence'])[:60]}" if b.get("evidence") and not talking else "")
                    + ")" for b, _ in beliefs))
        if not talking:
            # None of these help answer him; they're for what it does with its own time.
            goals = self.memory.goals()
            if goals:
                lines.append("Your goals: " + "; ".join(f"[{g['id']}] {g['text']}" for g in goals))
            lines += self._curious_words(now)
            lines += self.projects.words(now)
            better = self.improve.words(now)
            if better:
                lines.append(better)
            skills = self.skills.words()
            if skills:
                lines.append("Skills you made:\n" + "\n".join("- " + s for s in skills))
            links = self.connectors.words()
            if links:
                lines.append("Connections you made:\n" + "\n".join("- " + s for s in links))
            left = (self.state.get("thinking") or {}).get("thoughts_left")
            if left is not None:
                lines.append(f"Thinking left today: about {left} thoughts.")
        for e in others:
            d = e.get("detail") or {}
            if e["kind"] == "new_person" and (d.get("him_seconds_ago") or 1e9) < HIM_LATELY_S:
                # His face from his bed at 23:05 got "Hi, I'm V... What's your name?" from
                # its own thought, with the event saying he'd just been seen (2026-11-07).
                lines.append(f"{d.get('person')} may well be Shaurya: you saw his face "
                             f"{int(d['him_seconds_ago'])} s ago, and from his bed or in odd "
                             "light his face can look new. Ask \"Is that you, Shaurya?\" "
                             "before treating them as someone new; if it is, `robot same_person`.")
        if any(e["kind"] in ("sat_down", "arrived") for e in others) and not words:
            lines.append(self._settled_words(did, now))
        if words:
            lines.append(self._his_words(words[-4:], did, now))
            if any(brief_mod.GREETING.search((e.get("detail") or {}).get("text") or "")
                   for e in words if self.fresh(e)):
                worth = self.brief.words()
                lines.append(("Worth telling him, from his calendar and mail (lead with one, "
                              "in a few words):\n" + "\n".join("- " + w for w in worth))
                             if worth else "Nothing new to tell him: greet him back in a few "
                                           "words.")
        elif others:
            lines.append("That's what just happened.")
        else:
            lines.append("Nothing in particular has happened. This is your own time.")
        lines.append("Decide what to do, with your tools. All of this is for you: he can't "
                     "see it, and none of it is a question.")
        return "\n\n".join(lines)

    def _task_words(self, now, talking, words=()):
        """Its tasks (Phase 3). Woken for a step: that task in full. In its own time:
        all open ones, and any that stopped themselves. Mid-reply: one short line, so
        it can say what it was doing."""
        tasks = self.tasks.open()
        if talking:
            active = [t for t in tasks if t["state"] == "active"]
            if not active:
                return []
            t, head, tail = active[0], "You're partway through your task ", "; it waits while you talk."
            plain = head + tasks_mod.Tasks.line(t, short=90) + tail
            if not t["why"] or not any(ASKS_DOING.search((e.get("detail") or {}).get("text") or "")
                                       for e in words):
                return [plain[:TALK_LINE]]
            # He asked what it's doing: with why, so it can say. Never longer than the
            # longest line without it.
            head += tasks_mod.Tasks.line(t, short=70)
            room = len("You're partway through your task ") + 90 - len(head) - len("; why: ")
            why = f"; why: {t['why'][:room]}" if room >= 20 else ""
            return [(head + why + tail)[:TALK_LINE]]
        out = []
        step = next((e for e in self.pending if e["kind"] == "task_step"), None)
        now_on = self.tasks.get(step["detail"]["id"]) if step else None
        if now_on:
            out.append(tasks_mod.Tasks.step_words(now_on))
        rest = [t for t in tasks if not now_on or t["id"] != now_on["id"]]
        if rest:
            may, why = self.runtime.may("task", self.status or self.assess(now))
            # The live check (2026-11-11) saw it write a checkpoint from a thought that
            # wasn't a step, while he was still talking: so this says when, plainly.
            out.append(("Your other tasks" if now_on else "Your tasks") + " (you're woken for each "
                       "step; if you work on one now, `task` checkpoint it: this thought then counts "
                       "as one of its steps" + ("" if may else f"; waiting now: {why}")
                       + "):\n" + "\n".join(
                           "- " + tasks_mod.Tasks.line(t) for t in rest))
        ended = self.tasks.ended_lately(now)
        if ended:
            out.append("Tasks that stopped themselves (`task` resume: id with a higher max_steps "
                       "to go on, or tell him where it stands):\n" + "\n".join(
                           "- " + tasks_mod.Tasks.line(t) for t in ended[-3:]))
        return out

    def _curious_words(self, now):
        """What it wonders about (Phase 5), for its own time only."""
        out = self.curious.words(now)
        if any(e["kind"] == "question_closed" for e in self.pending):
            out.append("A question of yours just closed (above). Look back on it: if it taught "
                       "you something, keep it (`remember`, `lesson`); if he'd want it, `defer` it "
                       "for a good moment; if it stopped short and is still worth it, `wonder` it "
                       "again with what's new; if it points to something small worth making, "
                       "`project` start (question: its id) and tell him what you propose. "
                       "Nothing is also fine.")
        if any(e["kind"] == "curious" for e in self.pending):
            # How `wonder` works is in its tool description; not said twice (2026-11-30).
            out.append("You have time, and nothing of your own going. If one of these questions "
                       "is worth it, `wonder` pursue: id starts it as a bounded task; or ask one "
                       "of your own. Or leave it: that's your call.")
        return [("What you want to find out:\n" if i == 0 else "") + w for i, w in enumerate(out)]

    def _seen_words(self, now, talking, words, room=SEEN_TALK):
        """What it has seen change, from its own record (Phase 4): each line says how
        it is known. In its own time, with what it believes is in view. Mid-reply only
        when he asks what it saw or what changed, and then only as many as there are
        belief lines left to give up (`room`): each is shown in place of one."""
        if talking and not any(ASKS_SEEN.search((e.get("detail") or {}).get("text") or "")
                               for e in words):
            return []
        changes = self.observed.words(
            now, limit=max(1, min(SEEN_TALK, room)) if talking else SEEN_OWN)
        out = []
        if changes and talking:
            out.append("What you've seen change (\"maybe\" = one look, say it as a maybe):\n"
                       + "\n".join("- " + c[:TALK_LINE] for c in changes))
        elif changes:
            out.append("What you've seen change (\"maybe\" = one look, not confirmed: say it "
                       "as a maybe, or look again with `robot` observe; the rest were seen more than once):\n"
                       + "\n".join("- " + c for c in changes))
        elif talking:
            out.append("You've seen nothing change lately. Don't make one up.")
        if not talking:
            there = self.observed.believed(now)
            if there:
                out.append("What you believe is in view, from repeated looks and not a live "
                           "picture: " + "; ".join(there) + ".")
        return out

    def _saved_words(self, now, talking):
        """What it kept for a good moment (Phase 3). In its own time: the list. At a
        natural break: the top ones, marked as offered. Mid-reply only at a break, and
        one line."""
        why = self.attention.natural_break(self.state, self.pending, now)
        if talking:
            rows = self.deferred.offer(1, now) if why else []
            return [(f"Saved for a good moment ({why}): [{rows[0]['id']}] {rows[0]['text']}"
                     )[:TALK_LINE]] if rows else []
        rows = self.deferred.offer(3, now) if why else []
        rest = [r for r in self.deferred.waiting(now) if all(r["id"] != o["id"] for o in rows)]
        out = []
        if rows:
            out.append(f"Saved for a good moment, and now may be one ({why}). Tell him one if it "
                       "still matters; `defer` done: id once told or not worth it:\n" + "\n".join(
                           "- " + w for w in deferred_mod.Deferred.words(rows, now)))
        if rest:
            more = len(rest) - SAVED_SHOWN
            out.append(("Also saved" if rows else "Saved for a good moment") + f" ({len(rest)}; "
                       "you're shown them again at a natural break):\n" + "\n".join(
                           "- " + w for w in deferred_mod.Deferred.words(rest, now, SAVED_SHOWN))
                       + (f"\n- and {more} more" if more > 0 else ""))
        return out

    def people_in_view(self):
        """Whose faces it sees now, and what it has remembered about each, keyed by
        the face's name (face_3). None when it sees no face it has met."""
        names = self.state.get("people") or []
        if not names:
            return None
        rows = []
        his = self.state.get("his_face")
        for name in names:
            facts = [b for b in self.memory.beliefs(query=name, limit=200)
                     if re.search(rf"\b{re.escape(name)}\b", b["key"])][:PEOPLE_FACTS]
            rows.append(f"- {name}" + (" (Shaurya: the face you see most)" if name == his else "")
                        + ": " + ("; ".join(f"{b['key']}: {b['value']}" for b in facts)
                                  if facts else "you know nothing about them yet"))
        # Said here, not only in prompt.md's quiet part, so it's there mid-conversation.
        return ("Faces in view, and what you know about each (get to know anyone new, and "
                "`remember` what they tell you as \"face_N ...\"):\n" + "\n".join(rows))

    WELCOMED_S = 3 * 3600.0     # a welcome this recent needs no other

    def _settled_words(self, did, now):
        """He's sat down or come in: one thing worth his time, or, with nothing new and a
        welcome already said, nothing. "Welcome back, Shaurya" four times one evening and
        nothing else (2026-11-06)."""
        worth = self.brief.words()
        if worth:
            return ("Worth telling him, from his calendar and mail (one, in a few words):\n"
                    + "\n".join("- " + w for w in worth))
        hi = [a for a in did if a["kind"] in tools_mod.SPOKEN and now - a["ts"] < self.WELCOMED_S
              and GREETED.search(a.get("detail") or "")]
        if hi:
            return (f"You welcomed him at {time.strftime('%H:%M', time.localtime(hi[-1]['ts']))}"
                    " and have nothing new: no need to again.")
        return "Nothing new from his calendar or mail."

    CONFUSED_S = 240.0          # its own lost replies this recent
    CONFUSED_N = 2              # this many: he's likely talking to someone else

    def _confused_lately(self, did, now):
        lost = [a for a in did if a["kind"] in tools_mod.SPOKEN
                and 0 <= now - a["ts"] <= self.CONFUSED_S and CONFUSED.search(a.get("detail") or "")]
        return len(lost) >= self.CONFUSED_N

    ANSWERING_S = 45.0          # his words this soon after it spoke are an answer

    def _addressed(self, e, did, now):
        """Did he speak to it: called it ("hey V", its name), answered it, or typed it?
        Events from before the body said so count as spoken to it. After its own replies
        kept not fitting, only its name counts: it answered his phone call line by line,
        "Heard about what?", "You've lost me there" (2026-11-07)."""
        d = e.get("detail") or {}
        if "named" in d and not d.get("named") and not d.get("typed") \
                and self._confused_lately(did, e.get("ts") or now):
            return False
        if "called" not in d or d.get("called") or d.get("typed"):
            return True
        # Right after it spoke, his words answer it only if it asked him something:
        # after "I'm here if you want anything", someone calling "Shaurya!" was answered
        # "Hey, I'm here. What's up?" (2026-11-07).
        ts = e.get("ts") or now
        spoke = [a for a in did if a["kind"] in tools_mod.SPOKEN and 0 <= ts - a["ts"] < self.ANSWERING_S]
        since = d.get("since_v")
        recent = spoke or (since is not None and since < self.ANSWERING_S)
        if not recent:
            return False
        last = spoke[-1] if spoke else None
        if last is None:
            return True                  # the body says it just spoke; nothing to judge by
        try:
            said = json.loads(last.get("detail") or "{}")
        except ValueError:
            said = {}
        text = str(said.get("text") or said.get("question") or "")
        return last["kind"] == "ask" or text.rstrip().endswith("?")

    def _his_words(self, words, did, now):
        """What he said to it. Words more than STALE_S old are given as old: he isn't
        waiting on them the way he is on something just said, and whether they still
        matter is its call."""
        old = [e for e in words if not self.fresh(e)]
        new = [e for e in words if self.fresh(e)]
        out = []
        if old:
            out.append("He said this to you earlier, and you didn't answer then: " + " / ".join(
                f"{json.dumps((e.get('detail') or {}).get('text') or '')} "
                f"({state_mod._ago(now, e['ts'])})" for e in old)
                + ". He may have moved on: decide whether it still matters before you answer."
                + (" You told him at the time that you were out of thinking."
                   if self.told_at is not None and self.told_at >= old[0]["ts"] else ""))
        if new and not any(self._addressed(e, did, now) for e in new):
            out.append("You heard him say: " + " / ".join(
                json.dumps((e.get("detail") or {}).get("text") or "") for e in new)
                + " (not to you by name, and not an answer to you: a half-sentence or "
                  "something for someone else, a call or a video, you let pass. He's busy "
                  "talking, so it's no moment to bring anything up either: `wait`)")
            return "\n".join(out)
        if new:
            line = ("He just said to you, oldest first: " if len(new) > 1
                    else "He just said to you: ") + " / ".join(
                json.dumps((e.get("detail") or {}).get("text") or "")
                + ("" if now - (e.get("ts") or now) < 60 else f" ({state_mod._ago(now, e['ts'])})")
                for e in new)
            first = new[0].get("ts") or now
            asked = [a for a in did if a["kind"] in tools_mod.SPOKEN and 0 <= first - a["ts"] < 300]
            if asked:
                line += f" (right after you said: {self._did(asked[-1]).split(' ', 1)[1]})"
            if any((e.get("detail") or {}).get("typed") for e in new):
                line += (" (he typed this on his dashboard, so he may be somewhere else: "
                         "don't assume he's in the room)")
            # Thinking fast while he waits (no hidden reasoning), the model let a "Bye"
            # go unanswered 3 times in 3; with this it said goodbye 3 in 3, and "shh" or
            # "no I'm good" still got quiet (2026-11-06).
            out.append(line + " (he's waiting for your answer)")
        return "\n".join(out)

    def _conversation(self, now, did, words):
        """The last few minutes of talk, his lines and its own, in order: it couldn't
        follow "the other action of the LED you mentioned" with only his newest words and
        its own lines cut short (2026-11-05). From the conversation record when it has
        one: every line of the conversation still going, whole, newest kept when long."""
        current = {(e.get("detail") or {}).get("text") for e in words}
        newest = min([e.get("ts") or now for e in words] or [now + 1])
        turns = [t for t in self.memory.conversation(now, CONVO_GAP_S)
                 if not (t["who"] == "him" and t["text"] in current and t["ts"] >= newest - 1.0)]
        if len(turns) >= 2 or (turns and words):
            shown, used = [], 0
            for t in reversed(turns):
                line = f"- {t['who']}: {json.dumps(t['text'][:CONVO_LINE])}" + (
                    " (answered by your quick rules)" if t["via"] == "quick" and t["who"] == "you" else "")
                if shown and used + len(line) > CONVO_CHARS:
                    break
                shown.append(line)
                used += len(line)
            earlier = len(turns) - len(shown)
            started = time.strftime("%H:%M", time.localtime(turns[0]["ts"]))
            head = f"This conversation so far (it began at {started}), oldest first"
            if earlier:
                head += f"; {earlier} earlier lines not shown"
            return head + ":\n" + "\n".join(reversed(shown))
        his = [(ts, "him", d.get("text") or "") for ts, _, d in
               self.memory.events(since=now - CONVO_S, kinds=("reply",))
               if (d.get("text") or "").strip()]
        current = {(e.get("detail") or {}).get("text") for e in words}
        his = [h for h in his if h[2] not in current]
        mine = []
        for a in did:
            if a["kind"] in tools_mod.SPOKEN and now - a["ts"] <= CONVO_S:
                try:
                    args = json.loads(a["detail"])
                except ValueError:
                    args = {}
                mine.append((a["ts"], "you", args.get("text") or args.get("question") or ""))
        turns = sorted(his + mine)[-CONVO_TURNS:]
        if len(turns) < 2 or not any(w == "him" for _, w, _ in turns):
            return None
        return "This conversation so far, oldest first:\n" + "\n".join(
            f"- {who}: {json.dumps(text[:TALK_LINE])}" for _, who, text in turns)

    @staticmethod
    def _did(a):
        """One action, short: what was said, or the tool and its arguments."""
        try:
            args = json.loads(a["detail"])
        except ValueError:
            args = {}
        if a["kind"] in tools_mod.SPOKEN:
            return f'{a["kind"]} "{str(args.get("text") or args.get("question") or "")[:90]}"'
        if a["kind"].startswith("robot:"):
            args = args.get("args") or {}
        return f'{a["kind"]} {json.dumps(args)[:60] if args else ""}'.strip()

    def _quick_rules(self, now):
        """What the quick rules did when he asked for something plain, which they take
        without waking it. What was done and said is settled; it mustn't contradict it."""
        rows = self.memory.events(since=now - QUICK_S, kinds=("command",))[-QUICK_SHOWN:]
        out = []
        for ts, _, d in rows:
            did = d.get("did") or [{"tool": t} for t in d.get("tools") or []]
            acts = "; ".join(
                str(x.get("tool")) + (" " + json.dumps(x["args"])[:60] if x.get("args") else "")
                + ("" if x.get("ok", True) else " (didn't work)") for x in did[:3])
            said = f'said "{str(d["said"])[:90]}"' if d.get("said") else "said nothing"
            if d.get("error"):
                said += f" (error: {str(d['error'])[:60]})"
            out.append(f'- {time.strftime("%H:%M", time.localtime(ts))} '
                       f'"{str(d.get("text") or "")[:60]}": did {acts or "nothing"}; {said}')
        if not out:
            return None
        return ("The quick rules took these from him without you, and what they did and "
                "said is done:\n" + "\n".join(out))

    def _his_silence(self, now, did):
        """When he last spoke to it, and how much it has said since."""
        heard = self.memory.last_event(("reply", "command"), now - HEARD_S)
        said = sum(1 for a in did if a["kind"] in tools_mod.SPOKEN
                   and (heard is None or a["ts"] > heard))
        out = (f"He last spoke to you {state_mod._ago(now, heard)}" if heard
               else f"He hasn't spoken to you in {HEARD_S / 3600:.0f} h")
        return out + (f"; you've spoken {said} times since." if said > 1 else ".")

    def robot_words(self):
        if self._robot_words is None:
            try:
                self._robot_words = tools_mod.compact(self.body.tools())
            except BodyError:
                return ""
        return self._robot_words

    def system(self, talking=False):
        """The prompt. While he's talking, the parts only for its own time are left out;
        what it must never do or pretend is not among them."""
        with open(os.path.join(self.home, "prompt.md"), encoding="utf-8") as f:
            text = f.read()
        if talking:
            text = re.sub(r"\n{3,}", "\n\n", OWN_TIME.sub("", text))
        return ("Your goal: " + str(self.state.get("goal")) + "\n\n" + MARKS.sub("", text)
                + "\n\n" + identity_mod.Identity(self.memory, self.clock).words(short=talking)
                + "\n\nYour body's tools, for `robot`:\n" + self.robot_words())

    @staticmethod
    def trim(messages):
        """Drop the oldest tool output once a thought grows long. A free model
        has a small per-minute token allowance, and this is what fills it."""
        total = sum(len(str(m.get("content") or "")) for m in messages)
        for m in messages[2:]:
            if total <= MAX_MESSAGE_CHARS:
                break
            if m.get("role") == "tool" and len(m.get("content") or "") > 200:
                total -= len(m["content"]) - 40
                m["content"] = "(older output dropped)"
        return messages

    def refocus(self, events, now):
        """What its attention is on now, kept across restarts: the conversation while
        there is one, else what it was on before."""
        if any(e["kind"] == "reply" for e in events):
            return self.attention.set_focus("conversation", "talking with him")
        step = next((e for e in events if e["kind"] == "task_step"), None)
        t = self.tasks.get(step["detail"]["id"]) if step else None
        if t:
            return self.attention.set_focus(
                "task", "your task " + tasks_mod.Tasks.line(t, short=110), task=t["id"])
        cur = self.attention.focus()
        over = (cur["kind"] == "conversation" and not self.memory.conversation(now, CONVO_GAP_S)) or (
            cur["kind"] == "task" and (self.tasks.get(cur.get("task")) or {}).get("state") != "active")
        cur = self.attention.set_focus("own", "your own time") if over else cur
        before = cur.get("before") or {}
        if before.get("kind") == "task" and (self.tasks.get(before.get("task")) or {}).get(
                "state") not in ("active", "paused"):
            # Seen live 2026-11-13: a focus kept from a test task that had since been
            # removed sent V checkpointing "task 2", which no longer existed.
            cur = self.attention.forget_before()
        return cur

    def think(self, trigger, features):
        hurry = self.talking()                                    # he's waiting
        self.refocus(self.pending, self.clock())
        messages = [{"role": "system", "content": self.system(hurry)},
                    {"role": "user", "content": self.context(trigger, features)}]
        woke_for, self.pending = self.pending, []
        self.thinking_about = woke_for          # what this thought answers, for the tools
        self.waited = False
        acted, steps, ended, retries, said_any = False, 0, "done", 0, False
        # With his words waiting it's a reply, not a step: the step comes round again.
        step = None if hurry else next((e for e in woke_for if e["kind"] == "task_step"), None)
        self.task_saved = set()
        self.wondered = set()
        self.task_touched = set()        # tasks this thought worked on (Phase 6.1)
        self.step_task = step["detail"]["id"] if step else None
        # A task step is work: it gets every tool at once, not a round through workshop.
        schemas = tools_mod.TALK if hurry else tools_mod.SCHEMAS if step else tools_mod.CORE
        waiting = hurry
        interrupts, asked_to_say = 0, False
        spoken = []                                              # what it said out loud
        found = []                                               # tool results worth carrying
        kept = False                                             # it saved something for later
        cap = STEP_CALLS if step else THOUGHT_CALLS
        while True:
            if steps >= cap:
                # No thought runs on without end, whatever the model does (Phase 3).
                self.log(f"thought stopped at {cap} model calls")
                ended = "long"
                break
            reply, new = self.ask_model(
                self.trim(messages), schemas,
                MODELS if schemas is tools_mod.SCHEMAS or not waiting else FAST,
                listen=interrupts < MAX_INTERRUPTS)
            if new:
                interrupts += 1
                self.pending = [e for e in self.pending if all(e is not n for n in new)]
                if not acted and not said_any:
                    # Nothing done yet, so start again with what he just said, as a
                    # thought about him.
                    # A task step set aside for him isn't lost or counted: the task is
                    # saved, and its step comes round again once he's done talking.
                    self.pending = [e for e in woke_for if e["kind"] != "task_step"] + new + self.pending
                    self.log("he spoke while I was thinking: thinking again with his words")
                    ended = "interrupted"
                    break
                # Halfway through a job for him: he hears an answer, and the job goes on.
                messages.append({"role": "user", "content": "He just said to you: " + " / ".join(
                    json.dumps((e.get("detail") or {}).get("text") or "") for e in new)
                    + ". Answer him, and carry on with what you were doing only if it "
                      "still fits."})
                hurry = waiting = True
                continue
            steps += 1
            choices = (reply.get("result") or {}).get("choices") if "error" not in reply else None
            if "error" not in reply and not (choices and isinstance(choices[0], dict)
                                             and isinstance(choices[0].get("message"), dict)):
                # A reply with no answer in it. The body tries the next model for these,
                # and this keeps one from ever taking the mind down again.
                reply = {"error": "provider", "why": f"no answer: {str(reply)[:120]}"}
            if "error" in reply:
                why = str(reply.get("why") or "")
                pause = self.retry_pause(reply, hurry)
                if reply["error"] == "provider" and retries < THINK_RETRIES and (
                        pause is not None or "validation failed" in why):
                    # Models rate-limit for seconds at a time, and a half-done job
                    # or his words shouldn't be dropped for that.
                    retries += 1
                    self.log(f"model trouble, trying again: {why[:160]}")
                    if "validation failed" in why:
                        messages.append({"role": "user", "content": BAD_CALL})
                    else:
                        self.sleep(pause)
                    continue
                ended = str(reply["error"])
                soon = reply.get("retry_s")
                back = BACKOFF_S if soon is None else max(5.0, min(soon, BACKOFF_S))
                self.next_think = self.clock() + back
                self.not_before = self.clock() + back
                if steps - retries == 1:
                    self.pending = [e for e in woke_for if e["kind"] != "task_step"] + self.pending
                self.log(f"can't think right now: {reply}")
                if not acted and not said_any and back > HOLD_FOR_HIM_S:
                    self.tell_outage(woke_for)
                break
            message = reply["result"]["choices"][0]["message"]
            calls = message.get("tool_calls") or []
            if not calls:
                note = (message.get("content") or "").strip()
                if note:
                    self.log(f"thought: {note[:200]}")
                if note and not said_any and hurry and ABOUT_HIM.search(note):
                    # A note to itself about him, not words for him: Haiku wrote "I stopped
                    # talking after he said..." and he heard it (2026-11-03). It's asked
                    # once to use say if it meant to speak.
                    if not asked_to_say:
                        asked_to_say = True
                        messages.append({"role": "assistant", "content": note})
                        messages.append({"role": "user", "content": TEXT_IS_PRIVATE})
                        continue
                    break
                if note and not said_any and hurry:
                    # He spoke to it and it answered in text, which goes nowhere.
                    # Stronger models do this. He shouldn't get silence for it.
                    words = re.sub(r"[*_`#]+", "", note)
                    self.memory.action("say", json.dumps({"text": words})[:400],
                                       situation=features, trigger=trigger)
                    acted = True
                    spoken.append(words)
                    self.log(f"  -> said it: {self.tools.run('say', {'text': words})[:80]}")
                break
            messages.append({"role": "assistant", "content": message.get("content") or "",
                             "tool_calls": calls})
            spoke, tried, failed = False, False, None
            for call in calls:
                name = call["function"]["name"]
                if name not in tools_mod.CORE_NAMES or name == "workshop":
                    schemas = tools_mod.SCHEMAS
                try:
                    args = json.loads(call["function"].get("arguments") or "{}")
                except ValueError:
                    args = None
                if not isinstance(args, dict):
                    out = "those arguments weren't valid JSON"
                elif spoke and name in tools_mod.SPOKEN:
                    out = "not said: you just spoke, so give him a moment to react"
                elif failed and name in tools_mod.SPOKEN:
                    # Written in the same breath as the tool, before its answer: "Saved
                    # it" can't be said over a save that failed (2026-11-07).
                    out = (f"not said: {failed} didn't work, and that was written before "
                           "you knew. Tell him what actually happened.")
                elif name in tools_mod.SPOKEN and self.echoes_him(
                        args.get("text") or args.get("question")):
                    out = "not said: those are his own words. Answer him, don't repeat him."
                else:
                    if self._acts(name, args):
                        acted = True
                        self.memory.action(self._kind(name, args), json.dumps(args)[:400],
                                           situation=features, trigger=trigger)
                    self.log(f"{name} {json.dumps(args)[:160]}")
                    out = self.tools.run(name, args)
                    self.log(f"  -> {str(out)[:120]}")
                    kept = kept or name in KEEPS
                    if name not in CARRY_QUIET:
                        found.append({"tool": name if name != "robot" else f"robot {args.get('name')}",
                                      "args": json.dumps(args.get("args") if name == "robot" else args)[:80],
                                      "out": str(out)[:CARRY_RESULT]})
                    self.note_trouble(name, args, out)
                    if name not in tools_mod.SPOKEN and name != "wait" and TROUBLE.search(
                            str(out)[:400]):
                        failed = name if name != "robot" else f"robot {args.get('name')}"
                    said_any = said_any or name in tools_mod.SPOKEN
                    if name in tools_mod.SPOKEN:
                        spoken.append(str(args.get("text") or args.get("question") or ""))
                    tried = tried or name != "wait"
                    if name in tools_mod.SPOKEN and not args.get("keep_going"):
                        spoke = True
                messages.append({"role": "tool", "tool_call_id": call.get("id"),
                                 "content": out})
            # A `wait` next to a tool, with his words unanswered, must not throw away
            # what the tool found: he's still waiting to hear it.
            if not step and self.task_touched and cap > STEP_CALLS:
                # Work on a task in an ordinary thought is one of its steps (Phase 6.1):
                # from here it has a step's bound, not a thought's.
                cap = max(STEP_CALLS, steps + 2)
                self.log(f"working on task {sorted(self.task_touched)} in this thought: "
                         f"it counts as a step, at most {cap} model calls")
            if steps == cap - 2:
                messages.append({"role": "user", "content": WRAP_UP})
            holding = self.waited and hurry and tried and not said_any
            if (self.waited and not holding) or self.restart_wanted or spoke:
                break
        if not self.waited and not ended.startswith(("budget", "provider", "interrupted")):
            soon = self.clock() + CHECK_IN_MIN * 60.0
            # A step of a task doesn't pull forward a check-in it chose for later.
            self.next_think = max(self.next_think, soon) if step else soon
        # Someone new and it didn't say who it is. Not when it's about to think about
        # them again in a moment: then it says it itself.
        again = (ended == "interrupted" or (
            any(e is p for e in woke_for for p in self.pending)
            and self.not_before - self.clock() <= HOLD_FOR_HIM_S))
        if not again and self.introduce(woke_for, spoken):
            acted = True
        self.memory.decision(trigger, features, acted)
        self.memory.thought(trigger, steps, ended)
        self.carry(found)
        self.keep_promise(spoken, kept)
        told = self.deferred.note_spoken(spoken)
        if told:
            self.log(f"told him what was saved: {told}")
        # The model calls of a thought that started or closed a question are its cost
        # too, not only its task's steps (seen live: answered in one thought, cost 0).
        step_task = step["detail"]["id"] if step else None
        # Work on a task outside its own step is counted as one of its steps (Phase 6.1;
        # seen live 2026-11-13: the answer was worked out in an `arrived` thought, steps 0).
        adopted = set(self.task_touched) - {step_task}
        if ended != "interrupted":
            for tid in sorted(adopted):
                t = self.tasks.step_done(tid, saved=tid in self.task_saved, calls=steps)
                self.curious.account(t)
                if t:
                    self.log(f"task {tid}: this thought counted as step {t['steps']} "
                             f"({steps} model calls); it is {t['state']}")
        counted = adopted | ({step_task} if step_task is not None else set())
        for cid in self.wondered:
            if (self.curious.get(cid) or {}).get("task") not in counted:
                self.curious.charge(cid, steps)          # a step's calls count via its task
        if step and ended != "interrupted" and (ended in ("done", "long") or steps - retries > 1):
            tid = step["detail"]["id"]
            t = self.tasks.step_done(tid, saved=tid in self.task_saved, calls=steps)
            self.curious.account(t)
            if t and t["state"] != "active":
                self.log(f"task {tid} is {t['state']}: {t['ended_why']}")

    def introduce(self, events, said):
        """Make sure anyone new hears who it is (he asked, 2026-11-03: "make sure you
        introduce yourself, don't forget that"). `said` is what it just said aloud. If
        none of that was an introduction, it says one: the whole greeting if it said
        nothing, else just who it is. Each new face is introduced to once; the event is
        marked so the next thought knows. True when it spoke."""
        new = [e for e in events if e["kind"] == "new_person"
               and not {"introduced", "intro_failed"} & set(e.get("detail") or {})
               # Nearly someone it knows: likely him in odd light, whom a forced
               # "what's your name?" would only annoy. Its own thought decides those.
               and ((e.get("detail") or {}).get("closest_known") or 0.0) < NEAR_KNOWN
               # Him a moment ago: likely him from his bed or in the dark, asked his name
               # twice in one afternoon (2026-11-06). Its own thought asks "is that you?".
               and ((e.get("detail") or {}).get("him_seconds_ago") or 1e9) > HIM_LATELY_S]
        if not new or any(e["kind"] == "stopped" for e in events):
            return False                        # his off switch outranks a greeting
        if any(INTRODUCED.search(s or "") for s in said):
            for e in new:
                e["detail"] = dict(e.get("detail") or {}, introduced=True)
            return False
        line = INTRO_TOO if any(s for s in said) else INTRO
        try:
            out = self.body.say(line)
        except BodyError as exc:
            out = repr(exc)
        if not (isinstance(out, dict) and (out.get("said") or out.get("speaking"))):
            # Tried once, not every tick: the next thought can still greet them itself.
            for e in new:
                e["detail"] = dict(e.get("detail") or {}, intro_failed=True)
            self.log(f"couldn't introduce myself: {out}")
            return False
        for e in new:
            e["detail"] = dict(e.get("detail") or {}, introduced=True)
        self.memory.action("say", json.dumps({"text": line}), trigger="new_person")
        self.log(f"introduced myself: {line}")
        return True

    @staticmethod
    def retry_pause(reply, hurry):
        """How long to hold a thought for the models, or None to let it go. The body
        says when one is usable again; the old flat wait is for when it can't."""
        if "retry_s" not in reply:
            return HURRY_S if hurry else RETRY_S
        soon = reply["retry_s"]
        if soon is None or soon > (HOLD_FOR_HIM_S if hurry else HOLD_S):
            return None
        return max(1.0, soon + 0.5)

    @staticmethod
    def _acts(name, args):
        if name == "robot":
            return args.get("name") not in tools_mod.QUIET_ROBOT
        return name in tools_mod.ACTIONS

    @staticmethod
    def _kind(name, args):
        return f"robot:{args.get('name')}" if name == "robot" else name

    def reflect_now(self):
        report = reflect_mod.reflect(self.models, self.memory, self.body, now=self.clock())
        try:                # what it found and finished, from its records (Phase 5.6)
            report["digests"] = [os.path.basename(p) for p in digest_mod.write(
                self.memory, self.home, self.clock(), self.deferred)]
        except Exception as exc:
            report["digest_error"] = repr(exc)[:100]
        self.log(f"reflected: {json.dumps(report, default=str)[:300]}")
        try:
            self.body.curves(self.memory.curves(limit=400))
        except BodyError as exc:
            self.log(f"couldn't show my curves: {exc}")
        return json.dumps(report, default=str)

    def beat_forever(self, wait=time.sleep):
        """The body's watchdog takes silence to mean this process died. A long job isn't
        that, so this beats from its own thread. If the main loop really is stuck, the
        beating stops and the watchdog does what it's for."""
        while True:
            if self.clock() - self.last_tick < STUCK_S:
                try:
                    self.body.heartbeat(os.getpid())
                except BodyError:
                    pass
            wait(HEARTBEAT_S)

    def nap(self):
        """The pause between ticks, cut short when he speaks: waiting out a whole
        POLL_S before even reading his words added up to two seconds to every reply."""
        for _ in range(int(POLL_S / LISTEN_S)):
            self.sleep(LISTEN_S)
            if self.his_new_words():
                return

    def his_new_words(self):
        try:
            self.read_events()
        except BodyError:
            return []
        return [e for e in self.pending if e["kind"] == "reply"]

    def ask_model(self, messages, schemas, prefer, listen=True):
        """One model call, listening for him while it runs. A background thought on a
        slow model once kept him waiting 30 s for an answer to his question
        (2026-11-01). Returns (reply, his new words); with new words the call is let
        go, and whatever it costs is spent."""
        if listen:
            new = self.his_new_words()
            if new:
                return None, new
        box, done = {}, threading.Event()

        def call():
            try:
                box["reply"] = self.body.model(messages, schemas, prefer=prefer, **(
                    {"quick": True} if prefer is FAST else {}))
            except Exception as exc:        # raised again below, on this thread
                box["error"] = exc
            finally:
                done.set()

        started = time.monotonic()
        threading.Thread(target=call, name="thought", daemon=True).start()
        while not done.wait(LISTEN_S):
            if listen:
                new = self.his_new_words()
                if new:
                    return None, new
        if "error" in box:
            raise box["error"]
        reply = box["reply"]
        if "result" in reply:
            self.log(f"  ({reply.get('provider')} took {time.monotonic() - started:.1f}s)")
        return reply, []

    def run(self):
        reflect_mod.retrain(self.models, self.memory, body=None, now=self.clock())
        while not self.restart_wanted:
            try:
                if self.tick() == "off":
                    self.log("he turned me off")
                    return 0
            except BodyError as exc:
                self.log(f"can't reach the body: {exc}")
                self.sleep(10.0)
            self.nap()
        self.log(f"restarting: {self.restart_wanted}")
        return 3


def main():
    # Windows' default encoding can't print what models write, like a U+2011 hyphen.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    home = HOME
    if "--home" in sys.argv:
        home = Path(sys.argv[sys.argv.index("--home") + 1])
    # In outputs/, which the home's history leaves out.
    if not single_mod.only_one("mind", str(home / "outputs")):
        print(f"[mind {time.strftime('%m-%d %H:%M:%S')}] another mind is already running on "
              "this home: not starting a second", flush=True)
        return 0
    memory = Memory(str(home / "mind.db"))
    ok, why = single_mod.lease_ok(memory)
    if not ok:
        print(f"[mind {time.strftime('%m-%d %H:%M:%S')}] {why}", flush=True)
        memory.close()
        return 0
    mind = Mind(Body(), memory, home,
                log=lambda m: print(f"[mind {time.strftime('%m-%d %H:%M:%S')}] {m}", flush=True))
    threading.Thread(target=mind.beat_forever, daemon=True).start()
    return mind.run()


if __name__ == "__main__":
    sys.exit(main())

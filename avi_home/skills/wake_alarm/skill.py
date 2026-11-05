"""A wake-up alarm that keeps at it until the camera sees him get up.

Each round: say something, shake or wiggle, then hold still and watch, because the
shoulder carries the camera and a moving camera can't tell whether he's there.

He's up when, after the camera has seen him in this alarm, it then sees nobody for
GONE_S of still watching (he left the bed or the desk; GONE_LYING_S if he was last
seen lying, since a face lost in the pillow is not getting up), or he was lying down and is
now seen upright. He ends it himself with his stop word or open palm (the body ends
every job), or by saying "I'm up" or showing an open palm or a thumbs up.

If the camera never sees him at all (it may not see the bed) it can't tell when he's
up, so with blind_min it stops after that many minutes of repeats instead of max_min.

args: text (the reminder), say (the exact words for every round, instead of the
      reminder then nudges), moves (gestures to take turns, default shake and
      excited_wiggle), every_s (start a round every this many seconds, instead of
      watching watch_s after each move), max_min (give up after this long, default 60),
      blind_min (give up sooner if the camera has never seen him),
      watch_s, gone_s, gone_lying_s (seconds; for tests).
"""
import re
import time

WATCH_S = 10.0          # still and watching after each round's move
SETTLE_S = 1.5          # the camera's own wobble after a move
GONE_S = 20.0           # unseen this long while still = he left
GONE_LYING_S = 60.0     # the same, last seen lying: a face lost in a pillow isn't up
UPRIGHT_S = 3.0         # upright this long after lying = he got up
SEEN_S = 2.0            # last_seen this recent counts as seen now
MAX_MIN = 60.0
MOVES = ("shake", "excited_wiggle")
NUDGES = ("Shaurya, time to get up.", "Come on, up you get.",
          "Still in bed? Time to get up.", "Rise and shine, Shaurya.")
ENDS = re.compile(r"\b(i'?m up|i am up|i'?m awake|i am awake|i'?m getting up|getting up|"
                  r"stop|enough|turn (it )?off|okay okay|ok ok)\b", re.I)
END_GESTURES = ("Open_Palm", "Thumb_Up")


def _words(text):
    text = (text or "").strip().rstrip(".")
    return f"Reminder: {text}." if text else "Good morning, Shaurya. Time to get up."


class Watch:
    """What the camera says about him, from the body's state, one look at a time."""

    def __init__(self, gone_s=GONE_S, upright_s=UPRIGHT_S, gone_lying_s=None):
        self.gone_s = gone_s
        self.gone_lying_s = max(gone_s, GONE_LYING_S if gone_lying_s is None else gone_lying_s)
        self.upright_s = upright_s
        self.seen_ever = False
        self.was_lying = False
        self.last_lying = False
        self.unseen_s = 0.0
        self.upright_for = 0.0

    def look(self, st, dt):
        """One still look at the state, dt seconds after the last. Returns why he's up,
        or None."""
        if st.get("view") == "moving":
            return None
        now = float(st.get("now") or time.time())
        last = st.get("last_seen")
        seen = bool(st.get("faces")) or (last is not None and now - float(last) <= SEEN_S)
        if not seen:
            self.upright_for = 0.0
            if self.seen_ever:
                self.unseen_s += dt
                if self.unseen_s >= (self.gone_lying_s if self.last_lying else self.gone_s):
                    return "the camera saw him leave"
            return None
        self.seen_ever = True
        self.unseen_s = 0.0
        self.last_lying = bool(st.get("lying"))
        if st.get("lying"):
            self.was_lying = True
            self.upright_for = 0.0
        elif self.was_lying:
            self.upright_for += dt
            if self.upright_for >= self.upright_s:
                return "the camera saw him get up"
        return None


def _his_end(events):
    for ev in events:
        d = ev.get("detail") or {}
        if ev.get("kind") == "stopped":
            return "he stopped it"
        if ev.get("kind") == "gesture" and d.get("name") in END_GESTURES:
            return f"he showed {d.get('name')}"
        if ev.get("kind") in ("reply", "command") and ENDS.search(str(d.get("text") or "")):
            return f"he said \"{str(d.get('text'))[:60]}\""
    return None


class Feed:
    def __init__(self, body):
        self.body = body
        self.after = body.events(0)["head"]

    def new(self):
        got = self.body.events(self.after)
        evs = got.get("events") or []
        self.after = evs[-1]["seq"] if len(evs) >= 200 else got["head"]
        return evs


def alarm(body, args, clock=time.time, sleep=time.sleep):
    watch_s = float(args.get("watch_s", WATCH_S))
    every_s = float(args["every_s"]) if args.get("every_s") else None
    step = min(1.0, watch_s, every_s or watch_s)
    start = clock()
    end_at = start + float(args.get("max_min", MAX_MIN)) * 60.0
    blind_at = start + float(args["blind_min"]) * 60.0 if args.get("blind_min") else None
    moves = [str(m) for m in (args.get("moves") or MOVES)]
    watch = Watch(gone_s=float(args.get("gone_s", GONE_S)),
                  upright_s=float(args.get("upright_s", UPRIGHT_S)),
                  gone_lying_s=float(args.get("gone_lying_s", GONE_LYING_S)))
    feed = Feed(body)
    try:
        body.tool("wake")              # asleep mode would keep it silent
    except Exception:
        pass
    rounds, why, unsaid = 0, None, 0
    while why is None:
        if clock() >= end_at:
            why = "ran out of time without seeing him get up"
            break
        if blind_at is not None and clock() >= blind_at and not watch.seen_ever:
            why = "never saw him on camera, so it stopped after its set repeats"
            break
        round_at = clock()
        if args.get("say"):
            words = str(args["say"])
        else:
            words = _words(args.get("text")) if rounds == 0 else NUDGES[(rounds - 1) % len(NUDGES)]
        try:
            if not (body.say(words) or {}).get("said", True):
                unsaid += 1
            body.tool("play_emotion", {"name": moves[rounds % len(moves)]})
        except Exception:
            unsaid += 1
        rounds += 1
        sleep(SETTLE_S)
        waited = 0.0
        while why is None and (clock() - round_at < every_s if every_s is not None
                               else waited < watch_s):
            why = _his_end(feed.new())
            if why is None:
                try:
                    why = watch.look(body.state(), step)
                except Exception:
                    pass
            if why is None:
                sleep(step)
                waited += step
    if why.startswith("the camera"):
        try:
            body.say("Good, you're up. Have a good day.")
        except Exception:
            pass
    return {"why": why, "rounds": rounds, "unheard": unsaid,
            "seen_him": watch.seen_ever}


def run(args):
    from body import BASE, Body
    args = args or {}
    return alarm(Body(base=args.get("body") or BASE), args)

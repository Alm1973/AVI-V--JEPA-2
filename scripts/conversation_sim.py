#!/usr/bin/env python3
"""A conversation with AVI, run on the Mac: his words, its mind, its voice and its arm.

The mind is AVI's real code (avi_home/mind.py), driven in real time. The model is
scripted, answering after a set delay, because its decisions aren't what's under test
here: the timing is. The arm's side is worked out from the twin, the gestures' real
keyframes and the servos' speed. Delays are from the robot's own logs where they exist,
and marked as assumed where they don't.

    .venv/bin/python scripts/conversation_sim.py [--model-s 1.5] [--speed 27]
"""
import argparse
import json
import random
import shutil
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "avi_home")]

from avi_bot.brain import tools as arm_tools                        # noqa: E402
from avi_bot.hearing import ear as ear_mod                           # noqa: E402
from avi_bot.motion import body as body_mod, gestures, poses         # noqa: E402
from avi_bot.motion import twin as twin_mod                          # noqa: E402
import mind as mind_mod                                              # noqa: E402
from memory import Memory                                            # noqa: E402

# From the robot's log, 2026-11-01: seconds to transcribe what he said.
TRANSCRIBE_S = [0.4, 0.5, 0.4, 0.4, 0.7, 0.4, 0.3, 0.3, 0.3, 0.1, 0.4, 0.7, 0.5, 0.4, 0.3,
                0.2, 0.2, 0.4, 0.3, 0.5, 0.3, 0.4, 0.6, 0.5, 0.4, 0.4, 1.0, 0.7, 0.8, 1.1,
                0.4, 1.0, 1.5, 1.6, 1.0, 0.1]
DETECT_S = 0.06           # assumed: one person detection on the GPU
TTS_FIRST_S = 0.35        # assumed: the first sentence synthesized before it plays
WORDS_PER_S = 2.8         # Ryan at speed 1.15, roughly
HIS_WORDS_PER_S = 2.5     # assumed: how fast he talks
SENT = __import__("re").compile(r"(?<=[.!?])\s+")
SEAT_POSE = {"base_yaw": 90.0, "shoulder": 80.0, "elbow": 88.0, "wrist": 150.0}

SCENARIOS = [
    # (name, his words, where he is: degrees right of where AVI faces, model replies)
    ("alarm", "set an alarm for 11:45", 0,
     [[("say", {"text": "Alarm set for 11:45.", "move": "nod", "keep_going": True}),
       ("robot", {"name": "set_timer", "args": {"seconds": 3600, "label": "alarm"}})]]),
    ("question", "can you tell me a little about yourself", 25,
     [[("say", {"text": "I'm AVI, the robot arm on your desk. I watch, I learn what "
                        "you like, and I help where I can.", "move": "perk_up"})]]),
    ("he's to the side", "hey are you there", 55,
     [[("say", {"text": "I'm here.", "move": "perk_up"})]]),
    ("dance", "do a dance for me", 10,
     [[("robot", {"name": "perform", "args": {"name": "happy", "moves": [
         {"move": "sway"}, {"move": "bob"}, {"move": "spin"}]}}),
       ("say", {"text": "Here goes!", "move": "excited_wiggle"})]]),
    ("three steps, batched", "look left, nod twice, then look back at me", 0,
     [[("robot", {"name": "motion_sequence", "args": {}}),
       ("say", {"text": "Done.", "move": "nod"})]]),
    ("he speaks while it's busy", "what's the weather like", 0,
     [[("say", {"text": "Sunny and 72.", "move": "perk_up"})]], {"busy_s": 4.0}),
    ("he adds to what he said", "can you track me", 0,
     [[("say", {"text": "On it.", "move": "nod"})]], {"more": (0.8, "around the room")}),
    ("three steps, one at a time", "look left, nod twice, then look back at me", 0,
     [[("robot", {"name": "nudge", "args": {"direction": "left", "degrees": 30}})],
      [("robot", {"name": "play_emotion", "args": {"name": "nod"}})],
      [("robot", {"name": "look_at", "args": {"target": "me"}})],
      [("say", {"text": "Done.", "move": "nod"})]]),
]


class Body:
    """The body as the mind sees it, with a clock on every call."""

    def __init__(self, replies, model_s, t0):
        self.replies, self.model_s, self.t0 = list(replies), model_s, t0
        self.events_out, self.log, self.calls = [], [], 0
        self.require = None
        self.state_now = {"now": time.time(), "here": True, "goal": "help him",
                          "thinking": {"thoughts_left": 500}}

    def at(self):
        return time.perf_counter() - self.t0[0]

    def events(self, after):
        return {"events": [e for e in self.events_out if e["seq"] > after],
                "head": max([after] + [e["seq"] for e in self.events_out])}

    def state(self):
        return dict(self.state_now, now=time.time())

    def heartbeat(self, pid, note=None):
        return {"enabled": True}

    def say(self, text, move=None):
        self.log.append((self.at(), "say", text, move))
        return {"said": True, "speaking": True}

    def tool(self, name, args=None):
        self.log.append((self.at(), "robot", name, args))
        return {"ok": True}

    def tools(self):
        return [{"name": n, "description": n, "parameters": {"properties": {}}}
                for n in ("set_timer", "perform", "motion_sequence", "nudge", "play_emotion",
                          "look_at")]

    def look(self, q):
        return {"answer": "yes"}

    def feed(self, kind, text):
        pass

    def curves(self, rows):
        pass

    def vectors(self, kind, since=0.0, limit=500):
        return []

    def model(self, messages, tools=None, prefer=None, quick=False):
        self.calls += 1
        self.seen = getattr(self, "seen", []) + [messages]
        time.sleep(self.model_s)
        # A thought that never saw what he added gets nothing scripted: it would be let
        # go anyway, and mustn't use up the answer meant for the one that saw it all.
        if not self.replies or (self.require and self.require not in json.dumps(messages)):
            return _reply([("wait", {"minutes": 30})])
        return _reply(self.replies.pop(0))


def _reply(calls):
    return {"provider": "sim", "result": {"choices": [{"message": {"content": "", "tool_calls": [
        {"id": f"c{i}", "function": {"name": n, "arguments": json.dumps(a)}}
        for i, (n, a) in enumerate(calls)]}}]}}


def run_mind(words, replies, model_s, busy_s=0.0, more=None):
    """Real mind, real time. Returns the body's log, seconds after his words reached it.
    busy_s: it's in a slow thought of its own (a model call this long) when he speaks.
    more: (seconds later, words) he adds while it thinks."""
    home = tempfile.mkdtemp()
    shutil.copy(ROOT / "avi_home" / "prompt.md", home)
    t0 = [time.perf_counter()]
    body = Body([[("wait", {"minutes": 60})]] + replies, 0.0, t0)
    mind = mind_mod.Mind(body, Memory(":memory:"), home, log=lambda m: None)
    mind.tick()                                   # wakes once, and waits
    body.model_s = model_s
    if busy_s:
        # Its own check-in, on a slow model, already under way when he speaks.
        real = body.model

        def model(messages, tools=None, prefer=None, quick=False):
            if body.calls == 1:                   # the slow thought of its own
                body.calls += 1
                time.sleep(busy_s)
                return _reply([("wait", {"minutes": 30})])
            return real(messages, tools, prefer)
        body.model = model
        mind.next_think = 0.0
    th = threading.Thread(target=mind.run, daemon=True)
    th.start()
    time.sleep(0.6)
    t0[0] = time.perf_counter()
    body.events_out.append({"seq": 1, "ts": time.time(), "kind": "reply",
                            "detail": {"text": words}})
    if more:
        body.require = more[1]

        def add():
            time.sleep(more[0])
            body.events_out.append({"seq": 2, "ts": time.time(), "kind": "reply",
                                    "detail": {"text": more[1]}})
        threading.Thread(target=add, daemon=True).start()
    end = time.time() + 5 + busy_s + model_s * (len(replies) + 2)
    while time.time() < end and not any(e[1] == "say" for e in body.log):
        time.sleep(0.02)
    time.sleep(0.2)
    mind.restart_wanted = "sim over"
    shutil.rmtree(home, ignore_errors=True)
    saw_both = more is not None and any(more[1] in json.dumps(m) for m in body.seen)
    return body.log, body.calls - 1 - (1 if busy_s else 0), saw_both


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model-s", type=float, default=1.5, help="assumed: one model call")
    ap.add_argument("--speed", type=float, default=27.0, help="servo deg/s")
    ap.add_argument("--json")
    ap.add_argument("--no-onset", dest="onset", action="store_false",
                    help="turn to him only once his words are written down (the old way)")
    ap.add_argument("--no-beats", dest="beats", action="store_false")
    a = ap.parse_args()
    rng = random.Random(3)
    tw, body = twin_mod.load(), body_mod.load()
    results = []
    for scenario in SCENARIOS:
        name, words, side, replies = scenario[:4]
        extra = scenario[4] if len(scenario) > 4 else {}
        transcribe = rng.choice(TRANSCRIBE_S)
        heard = ear_mod.END_SILENCE_S + transcribe        # his last word -> the mind's event
        log, calls, saw_both = run_mind(words, replies, a.model_s, **extra)
        say = next(e for e in log if e[1] == "say")
        t_say = heard + say[0]
        # The body turns to him as he starts talking to it (server.he_starts_talking).
        turn = abs(side) / body.yaw_gain / a.speed
        his_s = len(words.split()) / HIS_WORDS_PER_S
        onset = -his_s + ear_mod.START_FRAMES * ear_mod.FRAME / ear_mod.RATE
        t_faced = (onset if a.onset else heard) + DETECT_S + turn
        target = dict(SEAT_POSE, base_yaw=SEAT_POSE["base_yaw"] + side / body.yaw_gain)
        safe = tw.check_path(SEAT_POSE, target) is None
        t_voice = t_say + TTS_FIRST_S
        speech_s = len(say[2].split()) / WORDS_PER_S
        move = say[3]
        t_move = g_len = None
        if move:
            g = gestures.make(move)
            g_len = g.duration * 27.0 / a.speed
            t_move = max(t_say, t_faced)               # after facing him (body_language)
            safe = safe and tw.rehearse(target, g) is None
        # Moving while it talks: the gesture it chose, then a small beat as each later
        # sentence starts (server.on_sentence). The longest stretch it says nothing with.
        moving = [] if t_move is None else [(t_move, t_move + g_len)]
        t = t_voice
        for i, sentence in enumerate(s for s in SENT.split(say[2]) if s.strip()):
            dur = len(sentence.split()) / WORDS_PER_S
            b = t if i > 0 else t + 1.6                       # server.on_sentence
            while a.beats and b < t + dur - 0.4:
                if not any(s0 <= b < e0 for s0, e0 in moving):
                    moving.append((b, b + gestures.beat(1.0).duration * 27.0 / a.speed))
                b += 1.95
            t += dur
        still, edge = 0.0, t_voice
        for s0, e0 in sorted(moving) + [(t_voice + speech_s, t_voice + speech_s)]:
            if s0 > edge:
                still = max(still, min(s0, t_voice + speech_s) - edge)
            edge = max(edge, e0)
        overlap = (None if t_move is None else
                   max(0.0, min(t_voice + speech_s, t_move + g_len) - max(t_voice, t_move)))
        results.append({"scenario": name, "model_calls": calls, "heard_s": round(heard, 2),
                        "voice_s": round(t_voice, 2), "faced_s": round(t_faced, 2),
                        "move_starts_s": None if t_move is None else round(t_move, 2),
                        "move_with_words": None if overlap is None else
                        round(overlap / max(speech_s, 0.1), 2),
                        "faced_before_voice": t_faced <= t_voice, "safe": safe,
                        "still_while_talking_s": round(still, 2), "speech_s": round(speech_s, 1),
                        "heard_all_he_said": None if "more" not in extra else saw_both})
    print(f"model call {a.model_s:.1f} s (assumed), servos {a.speed:.0f} deg/s; "
          "seconds after his last word:\n")
    print(f"{'scenario':28s} {'calls':>5s} {'heard':>6s} {'faced':>6s} {'voice':>6s} "
          f"{'move':>6s} {'speech':>6s} {'still':>6s} {'safe':>5s}")
    for r in results:
        print(f"{r['scenario']:28s} {r['model_calls']:5d} {r['heard_s']:6.2f} {r['faced_s']:6.2f} "
              f"{r['voice_s']:6.2f} {str(r['move_starts_s']):>6s} "
              f"{r['speech_s']:6.1f} {r['still_while_talking_s']:6.2f} {str(r['safe']):>5s}")
    for r in results:
        if r["heard_all_he_said"] is not None:
            print(f"{r['scenario']}: its answer saw both things he said: {r['heard_all_he_said']}")
    print(f"\nmedian first word: {statistics.median(r['voice_s'] for r in results):.2f} s")
    if a.json:
        Path(a.json).write_text(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()

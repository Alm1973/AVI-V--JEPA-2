"""The body's side of a conversation: what `_heard` does with his words, and what he
hears when nothing can answer. server.py needs the MSI's modules to import, so the
methods under test are pulled out of its source and run on a stand-in."""
import ast
import os
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from avi_bot import body_api as B                              # noqa: E402
from avi_bot.hearing import ear as ear_mod                     # noqa: E402

SRC = Path(__file__).resolve().parents[1] / "avi_bot/dashboard/server.py"


def arm_class(*names):
    """Arm's methods of these names, on a plain class, run against the real helpers."""
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    arm = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Arm")
    picked = [n for n in arm.body if isinstance(n, ast.FunctionDef) and n.name in names]
    assert {n.name for n in picked} == set(names), "missing from Arm"
    space = {"os": os, "time": time, "threading": threading, "ear_mod": ear_mod,
             "SAY_WAIT_S": 0.3, "FACE_AGAIN_S": 3.0, "STAY_PUT_S": 600.0, "TYPED_S": 120.0, "ANSWER_S": 90.0,
             "body_api_mod": B, "CALL_MIN": 60.0,
             "ON_A_CALL": __import__("re").compile(r"\b(on (a|the) (phone )?call|on call)\b",
                                                   __import__("re").I),
             "birth_mod": type("Birth", (), {"ready": staticmethod(lambda: False)}),
             "NAMES_V": __import__("re").compile(r"\b(V|AVI|Vee)\b"),
             "ASKS": __import__("re").compile(r"^\W*(look|what|can you)\b", __import__("re").I),
             "settings_mod": None, "wake_alarm_mod": __import__("avi_bot.wake_alarm",
                                                                fromlist=["x"])}
    exec(compile(ast.Module(body=picked, type_ignores=[]), str(SRC), "exec"), space)
    return type("FakeArm", (), {n: space[n] for n in names})


FakeArm = arm_class("_heard", "unanswered", "mind_can_think", "mind_will_hear", "only_hey_v",
                    "_trace", "_someone_looking")


class Bus:
    def __init__(self):
        self.published = []

    def publish(self, kind, detail=None, ts=None):
        self.published.append((kind, detail))


class Hearing:
    trace = None
    spoke_at = 0.0

    def __init__(self, got):
        self.got = got
        self.spoken = 0

    def hear(self, samples, began=None):
        return self.got

    def spoke(self):
        self.spoken += 1


class Host:
    speaker = None

    def __init__(self, out, command=False):
        self.out, self.command, self.asked = out, command, []

    def reads_as_command(self, text):
        return self.command

    def ask(self, text, quick=False):
        self.asked.append(text)
        return self.out


class Thinking:
    def __init__(self, left):
        self.n = left

    def left(self):
        return {"thoughts_left": self.n}


class Mind:
    def __init__(self, alive=True):
        self.alive_now = alive

    def alive(self):
        return self.alive_now


def arm(host, thinking_left=100, mind_alive=True):
    a = FakeArm()
    a.brain_host, a.bus, a.mind = host, Bus(), Mind(mind_alive)
    a.thinking = Thinking(thinking_left)
    a.engine = type("Engine", (), {"release": staticmethod(lambda: None)})
    a.hearing_commands, a.last_heard_at, a.hey_v_only_until = 0, 0.0, 0.0
    a.notes, a.said = [], []
    a.note = a.notes.append
    a.halt = lambda why: None
    a.faced = threading.Event()
    a.his_words = __import__("collections").deque(maxlen=8)
    a._face_him_quietly = a._acknowledge = a.faced.set
    a.be_born = lambda: None
    a.body_say = lambda text: (a.said.append(text) or {"said": True})
    a.body_api = B.API({"say": a.body_say}, bus=a.bus)
    return a


def hear(a, text="what are you up to", kind="command"):
    hearing = Hearing((kind, text))
    a._heard(hearing, [0], 0.0)
    return hearing


EMPTY = {"say": None, "tools": [], "route": "confused", "did": [], "ok": True}


class OnlyWordsForV(unittest.TestCase):
    """Phase 0 (2026-11-09): with anyone in view, everything said in the room reached the
    mind and the log. V told a joke because of a line it overheard, and family talk was
    kept word for word. Only words meant for V reach the mind or any log."""

    def overhear(self, text, since_v=None, v_said="", looking=False, kind="followup"):
        a = arm(Host(EMPTY))
        a.brain_host.speaker = type("Speaker", (), {"last_text": v_said, "last_at": 0.0,
                                                 "chirp_later": lambda self, e: None})()
        a._someone_looking = lambda: looking
        h = Hearing((kind, text))
        h.spoke_at = (time.time() - since_v) if since_v is not None else 0.0
        a._heard(h, [0], time.time())
        return a

    def reached(self, a):
        return [d["text"] for k, d in a.bus.published if k == "reply"]

    def test_room_talk_with_someone_in_view_is_dropped_and_not_kept(self):
        a = self.overhear("Did you see the game last night? It was really close again")
        self.assertEqual(self.reached(a), [])
        self.assertEqual(list(a.his_words), [])
        self.assertFalse(any("game" in n for n in a.notes), a.notes)
        self.assertEqual(a.notes, ["overheard 12 words, not for me"])

    def test_the_joke_case_after_a_statement_is_dropped(self):
        # 17 s after V's joke, not facing it, worded as a question: still not for V.
        a = self.overhear("Did you see the game last night?", since_v=17, v_said="It had too many bytes.")
        self.assertEqual(self.reached(a), [])

    def test_his_answer_to_a_question_v_asked_reaches_it(self):
        a = self.overhear("green", since_v=5, v_said="What's your favourite colour?")
        self.assertEqual(self.reached(a), ["green"])

    def test_facing_v_and_answering_reaches_it(self):
        a = self.overhear("sure, go ahead", since_v=8, v_said="I can dim the lamp.", looking=True)
        self.assertEqual(self.reached(a), ["sure, go ahead"])

    def test_facing_v_and_asking_needs_no_name(self):
        a = self.overhear("what time is it", looking=True)
        self.assertEqual(self.reached(a), ["what time is it"])

    def test_its_name_anywhere_reaches_it(self):
        a = self.overhear("ok V turn the lamp off")
        self.assertEqual(self.reached(a), ["ok V turn the lamp off"])

    def test_hey_v_always_reaches_it(self):
        a = self.overhear("what time is it", kind="command")
        self.assertEqual(self.reached(a), ["what time is it"])

    def test_an_old_answer_window_is_closed(self):
        a = self.overhear("yes", since_v=60, v_said="Want the lamp off?")
        self.assertEqual(self.reached(a), [])

    def test_hearing_he_is_on_a_call_still_quiets_it_without_keeping_words(self):
        a = self.overhear("sorry I'm on a call right now")
        self.assertGreater(a.hey_v_only_until, time.time() + 50 * 60)
        self.assertEqual(list(a.his_words), [])

    def test_the_debug_trace_never_gets_room_talk(self):
        a = self.overhear("we should repaint the fence this weekend")
        written = []
        a._trace = lambda h: written.append(h)
        h = Hearing(("followup", "we should repaint the fence this weekend"))
        h.trace = {"spot": "x"}
        a._heard(h, [0], time.time())
        self.assertEqual(written, [])


class OnACall(unittest.TestCase):
    def test_saying_hes_on_a_call_means_only_hey_v_for_a_while(self):
        # On the phone, V answered his call ("a name", 2026-11-05).
        a = arm(Host(EMPTY))
        hear(a, "I'm on call right now")
        self.assertGreater(a.hey_v_only_until, time.time() + 50 * 60)

    def test_anything_else_leaves_listening_alone(self):
        a = arm(Host(EMPTY))
        hear(a, "call me later")
        self.assertEqual(a.hey_v_only_until, 0.0)


class ComingBack(unittest.TestCase):
    def test_his_words_wait_for_a_mind_on_its_way_back(self):
        # Right after his open palm: "send the email right now" got "I'm out of
        # thinking for now" while the mind restarted (2026-11-05).
        a = arm(Host(EMPTY), mind_alive=False)
        a.mind.enabled = True
        hear(a, "send the email right now")
        self.assertEqual(a.said, [])
        self.assertEqual([k for k, _ in a.bus.published], ["reply"])


class HeardWhenTheMindCannotThink(unittest.TestCase):
    def test_a_confused_command_brain_does_not_leave_him_in_silence(self):
        a = arm(Host(EMPTY), thinking_left=B.RESERVE_THOUGHTS)
        hear(a)
        self.assertEqual(a.said, [B.OUT_OF_THINKING])

    def test_nor_does_a_turn_with_nothing_to_say_and_nothing_done(self):
        a = arm(Host({"say": "", "tools": [], "route": "cloud"}), mind_alive=False)
        hear(a)
        self.assertEqual(a.said, [B.OUT_OF_THINKING])

    def test_a_brain_that_errored_is_the_same(self):
        a = arm(Host({"error": "brain unavailable: no keys"}), thinking_left=0)
        hear(a)
        self.assertEqual(a.said, [B.OUT_OF_THINKING])

    def test_something_said_needs_no_line(self):
        a = arm(Host({"say": "It's ten thirty.", "tools": ["get_time"]}), thinking_left=0)
        hear(a)
        self.assertEqual(a.said, [])

    def test_something_done_needs_no_line(self):
        a = arm(Host({"say": None, "tools": ["nudge"]}), thinking_left=0)
        hear(a, "look left")
        self.assertEqual(a.said, [])

    def test_it_is_said_once_not_for_each_sentence(self):
        a = arm(Host(EMPTY), thinking_left=0)
        for words in ("hello", "are you there", "what are you up to"):
            hear(a, words)
        self.assertEqual(a.said, [B.OUT_OF_THINKING])
        self.assertEqual(a.bus.published, [("avi_said", {"text": B.OUT_OF_THINKING})])

    def test_it_is_said_again_in_a_later_outage(self):
        a = arm(Host(EMPTY), thinking_left=0)
        hear(a)
        a.body_api.outage.told_at -= B.OUT_OF_THINKING_EVERY_S + 1
        hear(a)
        self.assertEqual(a.said, [B.OUT_OF_THINKING] * 2)

    def test_the_mind_having_said_it_already_means_the_body_does_not(self):
        a = arm(Host(EMPTY), thinking_left=0)
        a.body_api.post("/say", {"text": B.OUT_OF_THINKING})      # what the mind sends
        hear(a)
        self.assertEqual(a.said, [B.OUT_OF_THINKING])

    def test_and_the_other_way_round(self):
        a = arm(Host(EMPTY), thinking_left=0)
        hear(a)
        out = a.body_api.post("/say", {"text": B.OUT_OF_THINKING})
        self.assertFalse(out["said"])
        self.assertEqual(a.said, [B.OUT_OF_THINKING])

    def test_the_window_for_his_next_words_still_opens(self):
        a = arm(Host(EMPTY), thinking_left=0)
        self.assertEqual(hear(a).spoken, 1)


class HeardWhenTheMindCanThink(unittest.TestCase):
    def test_it_turns_to_him_while_it_thinks_of_an_answer(self):
        a = arm(Host("x"))
        hear(a, "what should I eat")
        self.assertTrue(a.faced.wait(2.0))

    def test_talk_goes_to_the_mind_and_the_quick_rules_never_see_it(self):
        host = Host(EMPTY, command=False)
        a = arm(host)
        hear(a, "Morning")
        self.assertEqual([(k, d["text"]) for k, d in a.bus.published], [("reply", "Morning")])
        self.assertIn("called", a.bus.published[0][1])       # whether he spoke to it
        self.assertEqual(host.asked, [])
        self.assertEqual(a.said, [])

    def test_a_plain_request_takes_the_short_path(self):
        host = Host({"say": None, "tools": ["nudge"]}, command=True)
        a = arm(host)
        hear(a, "look left")
        self.assertEqual(host.asked, ["look left"])
        self.assertEqual(a.bus.published, [])

    def test_a_short_path_that_found_nothing_hands_the_words_to_the_mind(self):
        """Not an apology: the mind can think, so it can answer."""
        host = Host(EMPTY, command=True)
        a = arm(host)
        hear(a, "look left")
        self.assertEqual(a.bus.published, [("reply", {"text": "look left"})])
        self.assertEqual(a.said, [])


class CameToNothing(unittest.TestCase):
    def test_what_counts_as_nothing(self):
        for out in ({}, None, {"say": None, "tools": []}, {"say": "", "route": "confused"},
                    {"error": "boom"}):
            self.assertTrue(B.came_to_nothing(out), out)
        for out in ({"say": "Hi."}, {"tools": ["nudge"]}, {"say": "x", "tools": ["y"]}):
            self.assertFalse(B.came_to_nothing(out), out)


class TheOneHonestLine(unittest.TestCase):
    def test_it_is_not_a_limit_on_speaking(self):
        """Other words go through however often; only this line waits."""
        said = []
        api = B.API({"say": lambda t: (said.append(t) or {"said": True})})
        for n in range(5):
            api.post("/say", {"text": f"thing {n}"})
        self.assertEqual(len(said), 5)

    def test_a_line_that_was_not_spoken_does_not_start_the_pause(self):
        results = [{"said": False, "why": "speech is switched off"}, {"said": True}]
        api = B.API({"say": lambda t: results.pop(0)})
        self.assertFalse(api.post("/say", {"text": B.OUT_OF_THINKING})["said"])
        self.assertTrue(api.post("/say", {"text": B.OUT_OF_THINKING})["said"])

    def test_the_pause_is_about_ten_minutes(self):
        now = [1000.0]
        o = B.Outage(clock=lambda: now[0])
        self.assertTrue(o.due())
        o.told()
        now[0] += 599
        self.assertFalse(o.due())
        now[0] += 2
        self.assertTrue(o.due())


if __name__ == "__main__":
    unittest.main()


class SpeakingDoesntHoldTheMind(unittest.TestCase):
    def make(self, seconds):
        Say = arm_class("body_say", "typed_from_away", "answering_him")
        a = Say()
        a.typed_at, a.senses, a.his_words = 0.0, None, []
        spoken = []

        class Speaker:
            def enabled(self):
                return True

            def say(self, text, on_sentence=None):
                time.sleep(seconds)
                spoken.append(text)
                return True
        a.brain_host = type("Host", (), {"speaker": Speaker(), "_brain": None})()
        a.engine = type("Engine", (), {"held": staticmethod(lambda: False)})
        a.last_heard_at, a.note = 0.0, lambda m: None
        a.body_language = lambda move=None: None
        a.on_sentence = lambda i, s: None
        return a, spoken

    def test_a_long_answer_returns_once_it_is_under_way(self):
        a, spoken = self.make(2.0)
        t0 = time.time()
        # Still playing is not said (Milestone 5): the mind hears avi_said when it ends.
        self.assertEqual(a.body_say("a long answer"),
                         {"said": False, "speaking": True, "pending": True})
        self.assertLess(time.time() - t0, 1.0)

    def test_delivery_is_reported_when_the_sound_has_finished(self):
        a, spoken = self.make(1.0)
        got = []
        t0 = time.time()
        a.body_say("a long answer", delivered=lambda ok, why: got.append((ok, time.time() - t0)))
        self.assertEqual(got, [])                     # not yet: it's still playing
        end = time.time() + 3
        while not got and time.time() < end:
            time.sleep(0.02)
        self.assertTrue(got and got[0][0])
        self.assertGreaterEqual(got[0][1], 0.9)       # only after the sound

    def test_a_voice_that_did_not_play_is_reported_unsaid(self):
        a, spoken = self.make(0.0)

        class Broken:
            last_error = "piper failed"

            def enabled(self):
                return True

            def say(self, text, on_sentence=None):
                return False
        a.brain_host.speaker = Broken()
        got = []
        self.assertEqual(a.body_say("hi", delivered=lambda ok, why: got.append((ok, why))),
                         {"said": False})
        self.assertEqual(got, [(False, "piper failed")])

    def test_the_body_api_publishes_avi_said_only_once_it_was_heard(self):
        bus = Bus()
        later = []

        def say(text, move=None, delivered=None):
            later.append(delivered)
            return {"said": False, "speaking": True, "pending": True}
        api = B.API({"say": say}, bus=bus)
        out = api.post("/say", {"text": "hello there"})
        self.assertTrue(out["pending"])
        self.assertEqual([k for k, _ in bus.published], [])      # not said yet
        later[0](True, None)
        self.assertEqual(bus.published, [("avi_said", {"text": "hello there"})])
        later[0](False, "device gone")
        self.assertEqual(bus.published[-1], ("avi_unsaid", {"text": "hello there", "why": "device gone"}))

    def test_a_short_one_says_how_it_went(self):
        a, spoken = self.make(0.0)
        self.assertEqual(a.body_say("hi"), {"said": True})
        self.assertEqual(spoken, ["hi"])

    def muted(self, a):
        sched = type("Sched", (), {"muted": staticmethod(lambda: True)})()
        a.brain_host._brain = type("Brain", (), {"scheduler": sched})()

    def test_quiet_mode_doesnt_stop_an_answer_to_him(self):
        # "Okay good night" before a nap put it to sleep, and that evening every answer
        # to "you okay dude?" was stopped by sleep mode (2026-11-05).
        a, spoken = self.make(0.0)
        self.muted(a)
        a.his_words = [(time.time() - 3, "you okay dude?")]
        a.body_say("I'm fine")
        self.assertEqual(spoken, ["I'm fine"])

    def test_quiet_mode_still_stops_what_he_didnt_ask_for(self):
        a, spoken = self.make(0.0)
        self.muted(a)
        a.his_words = [(time.time() - 600, "good night")]
        self.assertFalse(a.body_say("by the way")["said"])
        self.assertEqual(spoken, [])

    def room(self, a, present):
        a.senses = type("Loop", (), {"senses": type("S", (), {"present": present})()})()

    def test_typed_from_somewhere_else_it_answers_on_the_page(self):
        # 10:26 on a school day he typed "hi" in the page, and it said "Welcome back,
        # did school go okay?" out loud to an empty room (2026-11-05).
        a, spoken = self.make(0.0)
        a.typed_at = time.time()
        self.room(a, False)
        out = a.body_say("hi")
        self.assertTrue(out["said"])
        self.assertFalse(out["voice"])
        self.assertEqual(spoken, [])

    def test_typed_in_the_room_it_speaks(self):
        a, spoken = self.make(0.0)
        a.typed_at = time.time()
        self.room(a, True)
        a.body_say("hi")
        self.assertEqual(spoken, ["hi"])

    def test_it_speaks_once_his_typing_is_old_or_it_cant_see(self):
        a, spoken = self.make(0.0)
        a.typed_at = time.time() - 300
        self.room(a, False)
        a.body_say("one")
        a.typed_at = time.time()
        a.senses = None                      # no camera: it can't tell, so it speaks
        a.body_say("two")
        self.assertEqual(spoken, ["one", "two"])


class TurningToHim(unittest.TestCase):
    def make(self, follow_until):
        A = arm_class("he_starts_talking")
        a = A()
        a._faced_at, a.turned = 0.0, threading.Event()
        a._face_him_quietly = a.turned.set
        hearing = type("H", (), {"follow_until": follow_until, "awake_until": 0.0,
                                 "clock": staticmethod(time.time)})()
        return a, hearing

    def test_it_turns_when_he_starts_talking_to_it(self):
        a, hearing = self.make(time.time() + 10)
        a.he_starts_talking(hearing)
        self.assertTrue(a.turned.wait(2.0))

    def test_not_for_talk_that_isnt_to_it(self):
        a, hearing = self.make(0.0)
        a.he_starts_talking(hearing)
        self.assertFalse(a.turned.wait(0.3))


class ItsOwnPoses(unittest.TestCase):
    def test_it_keeps_a_pose_it_made_under_a_new_name(self):
        import json, tempfile
        A = arm_class("save_pose")
        a = A()
        store = {"ATTENTIVE": {"base_yaw": 90, "shoulder": 80, "elbow": 88, "wrist": 150}}
        saved = []
        A.save_pose.__globals__.update(
            re=__import__("re"),
            load_taught=lambda: dict(store),
            save_taught=lambda d: saved.append(d),
            poses=type("P", (), {"POSES": {"ATTENTIVE": {}}, "JOINTS": ("base_yaw", "shoulder", "elbow", "wrist")}))
        a.snapshot = lambda: {"base_yaw": 70.0, "shoulder": 60.0, "elbow": 100.0, "wrist": 130.0}
        out = a.save_pose("Leaning In")
        self.assertTrue(out["ok"])
        self.assertEqual(saved[-1]["leaning_in"]["wrist"], 130.0)
        self.assertFalse(a.save_pose("attentive")["ok"])
        self.assertFalse(a.save_pose("  ")["ok"])


class TurningIsRehearsed(unittest.TestCase):
    def centre_on(self, moved):
        tree = ast.parse(SRC.read_text(encoding="utf-8"))
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "centre_on")
        space = {"time": time, "_yaw_to": lambda arm, yaw, settle: moved.append(("yaw", yaw))}
        exec(compile(ast.Module(body=[fn], type_ignores=[]), str(SRC), "exec"), space)
        return space["centre_on"]

    def arm(self, moved):
        view = type("V", (), {"width": 640, "height": 480,
                              "recentre": staticmethod(lambda x, y, yaw, wrist: (yaw + 20, wrist - 5))})()
        cfg = type("C", (), {"soft_limits": staticmethod(lambda j: (0, 180))})()
        arm = type("A", (), {})()
        arm.roommap, arm.config = type("R", (), {"view": view})(), cfg
        arm.snapshot = lambda: {"base_yaw": 90.0, "shoulder": 80.0, "elbow": 88.0, "wrist": 150.0}
        arm.set = lambda j, v: moved.append((j, v))
        return arm

    def test_a_turn_the_twin_refuses_isnt_made(self):
        moved = []
        got = self.centre_on(moved)(self.arm(moved), 600, 100, 640, 480, settle=0.0,
                                    safe=lambda here, there: False)
        self.assertIsNone(got)
        self.assertEqual(moved, [])

    def test_a_safe_turn_is(self):
        moved = []
        seen = []
        got = self.centre_on(moved)(self.arm(moved), 600, 100, 640, 480, settle=0.0,
                                    safe=lambda here, there: seen.append(there) or True)
        self.assertEqual(got, (110.0, 145.0))
        self.assertEqual(seen[0]["base_yaw"], 110.0)
        self.assertIn(("yaw", 110.0), moved)


class StaysWhereItIs(unittest.TestCase):
    def test_while_hes_around_it_doesnt_go_back_to_the_seat_view(self):
        a = arm_class("stays_put")()
        a.social_at, a._faced_at = 1000.0, 0.0
        self.assertTrue(a.stays_put(now=1000.0 + 120))
        self.assertFalse(a.stays_put(now=1000.0 + 700))


class CentringOnHim(unittest.TestCase):
    """The camera finds his face and brings it to the middle, even from low in the picture."""

    def space(self, arm_state, faces, moves):
        tree = ast.parse(SRC.read_text(encoding="utf-8"))
        names = ("find_him", "centre_on_him", "_offset_deg")
        fns = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
        frame = type("F", (), {"shape": (480, 640, 3)})()
        sp = {"time": time, "os": os, "FACE_FRESH_S": 1.5, "FIND_MIN_CONF": 0.3, "FACE_AT_Y": 0.38,
              "FACING_FRACTION": 0.12, "CAMERA_HFOV_DEG": 60.0,
              "_frame": lambda latest: (frame, None),
              "arrival_s": lambda arm, before, margin=0.5: 0.0,
              "_yaw_to": lambda arm, yaw, settle: (moves.append(("yaw", yaw)),
                                                   arm_state.update(base_yaw=yaw)),
              "_aim_by_twin": lambda arm, right, up: (moves.append(("twin", round(up))), True)[1]}
        exec(compile(ast.Module(body=fns, type_ignores=[]), str(SRC), "exec"), sp)
        return sp

    def arm(self, state, faces, wrist_limits=(60, 180)):
        Obs = type("O", (), {})
        arm = type("A", (), {})()
        view = type("V", (), {"width": 640, "height": 480,
                              "recentre": staticmethod(lambda x, y, yaw, wrist: (
                                  yaw + (x - 320) / 10.0, wrist + (y - 240) / 4.0)),
                              "direction": staticmethod(lambda x, y, yaw, wrist: (x / 10.0, -y / 8.0))})()
        arm.roommap = type("R", (), {"view": view})()
        arm.config = type("C", (), {"soft_limits": staticmethod(
            lambda j: wrist_limits if j == "wrist" else (0, 180))})()
        arm.snapshot = lambda: dict(state)
        arm.set = lambda j, v: state.update({j: v})
        arm.twin_allows = lambda here, there: True
        arm.get_detector = lambda: None
        arm.detector = type("D", (), {"everything": staticmethod(lambda f, min_conf: [])})()

        class Senses:
            @property
            def last_obs(self):
                o = Obs()
                o.ts = time.time() + 0.01
                o.faces = [faces.pop(0)] if faces else []
                return o
        arm.senses = Senses()
        return arm

    def face(self, x, y):
        return type("Face", (), {"box": (x, y, 0.1, 0.1)})()

    def test_a_face_low_in_the_picture_is_centred_with_the_whole_arm(self):
        state = {"base_yaw": 90.0, "shoulder": 80.0, "elbow": 88.0, "wrist": 175.0}
        moves = []
        sp = self.space(state, None, moves)
        faces = [self.face(0.5, 0.95), self.face(0.5, 0.38)]
        found, how = sp["centre_on_him"](self.arm(state, faces), latest=object())
        self.assertTrue(found, how)
        self.assertEqual(moves[0][0], "twin")        # the wrist alone couldn't reach

    def test_a_small_offset_uses_the_wrist(self):
        state = {"base_yaw": 90.0, "shoulder": 80.0, "elbow": 88.0, "wrist": 120.0}
        moves = []
        sp = self.space(state, None, moves)
        faces = [self.face(0.7, 0.6), self.face(0.5, 0.38)]
        found, how = sp["centre_on_him"](self.arm(state, faces), latest=object())
        self.assertTrue(found, how)
        self.assertEqual(moves[0][0], "yaw")
        self.assertGreater(state["wrist"], 120.0)

    def test_his_face_ends_up_above_the_middle(self):
        state = {"base_yaw": 90.0, "shoulder": 80.0, "elbow": 88.0, "wrist": 120.0}
        sp = self.space(state, None, [])
        self.assertEqual(sp["centre_on_him"](self.arm(state, [self.face(0.5, 0.38)]),
                                             latest=object()), (True, "centred on him"))
        moves = []
        sp = self.space(state, None, moves)
        sp["centre_on_him"](self.arm(state, [self.face(0.5, 0.5), self.face(0.5, 0.38)]),
                            latest=object())
        self.assertTrue(moves)        # dead centre is no longer where it stops

    def test_nobody_there_is_said_plainly(self):
        state = {"base_yaw": 90.0, "shoulder": 80.0, "elbow": 88.0, "wrist": 120.0}
        sp = self.space(state, None, [])
        self.assertEqual(sp["centre_on_him"](self.arm(state, []), latest=object()),
                         (False, "not in the picture"))


class FoldsUpToWork(unittest.TestCase):
    def arm(self, social_ago):
        tree = ast.parse(SRC.read_text(encoding="utf-8"))
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Arm")
        fns = [n for n in cls.body if isinstance(n, ast.FunctionDef)
               and n.name in ("working_loop", "set_working")]
        moves = []
        sp = {"time": time, "WORK_TICK_S": 0.01, "WORK_POSE_AFTER_S": 45.0,
              "load_taught": lambda: {"REST": {"base_yaw": 90, "shoulder": 125, "elbow": 90, "wrist": 60}},
              "poses": type("P", (), {"JOINTS": ("base_yaw", "shoulder", "elbow", "wrist"),
                                      "get_pose": staticmethod(lambda n: {})}),
              "arrive": lambda arm, pose: moves.append(dict(pose)),
              "gestures": type("G", (), {"beat": staticmethod(lambda s: "beat")})}
        exec(compile(ast.Module(body=fns, type_ignores=[]), str(SRC), "exec"), sp)
        A = type("A", (), {"working_loop": sp["working_loop"], "set_working": sp["set_working"]})
        a = A()
        a.working, a.work_pose, a.social_at = {}, None, time.time() - social_ago
        a.stop = threading.Event()
        a.arm_free = lambda: True
        a.snapshot = lambda: {"base_yaw": 70, "shoulder": 80, "elbow": 88, "wrist": 150}
        a.note = lambda m: None
        a.hold = lambda s: None
        a.engine = type("E", (), {"held": staticmethod(lambda: False), "push": staticmethod(lambda m: None)})()
        a.wake_alarm = lambda: type("W", (), {"ringing_since": None})()
        return a, moves

    def test_it_folds_up_after_the_talk_and_comes_back_when_done(self):
        a, moves = self.arm(social_ago=120)
        a.set_working("a change through Claude", True)
        a.working_loop(time.time() + 0.1)
        self.assertEqual(moves[-1]["shoulder"], 125)          # the rest pose
        a.set_working("a change through Claude", False)
        a.working_loop(time.time() + 0.1)
        self.assertEqual(moves[-1]["shoulder"], 80)           # back where it was
        self.assertIsNone(a.work_pose)

    def test_never_mid_conversation(self):
        a, moves = self.arm(social_ago=5)
        a.set_working("a plan of its own", True)
        a.working_loop(time.time() + 0.1)
        self.assertEqual(moves, [])


class OverheardOrAsked(unittest.TestCase):
    """At his desk everything he said reached V, and it answered his calls, videos and
    half-sentences (2026-11-05/06). Requests and questions still count without its name."""

    def test_requests_and_questions_are_for_it_and_fragments_are_not(self):
        import re
        from pathlib import Path
        src = (Path(__file__).resolve().parents[1] / "avi_bot" / "dashboard" / "server.py").read_text(
            encoding="utf-8")
        i = src.index("ASKS = re.compile(")
        j = src.index("re.I)", i) + 5
        ns = {"re": re}
        exec(src[i:j], ns)
        for t in ("Look at my bed", "What time is it?", "Can you wake me up at 7?",
                  "Go ahead and make a new doc", "Then save it as bed view",
                  "No, I said look in my bed", "Is everything good?"):
            self.assertTrue(ns["ASKS"].search(t), t)
        for t in ("Blue skies", "Snip", "How was the trip?", "Jordan",
                  "Hello everyone, welcome back to another video", "The bus was late again"):
            self.assertFalse(ns["ASKS"].search(t), t)


class AlarmOffByWord(unittest.TestCase):
    """2026-11-07, Saturday 7:01: "It's Saturday, there's no school, stop waking me up."
    got three apologies from the mind and the alarm rang on. His word ends it, in the body."""

    def ringing(self):
        a = arm(Host(EMPTY))
        alarm = type("Alarm", (), {})()
        alarm.ringing_since = time.time() - 60
        alarm.finished = []
        alarm.finish = lambda why, say=None, how=None: (alarm.finished.append(why),
                                                        setattr(alarm, "ringing_since", None))
        a.wake_alarm = lambda: alarm
        return a, alarm

    def test_no_school_stop_turns_it_off_and_the_mind_never_sees_it(self):
        a, alarm = self.ringing()
        hear(a, "It's Saturday, there's no school, stop waking me up.")
        self.assertEqual(len(alarm.finished), 1)
        self.assertEqual([k for k, _ in a.bus.published], ["alarm_off"])

    def test_other_words_while_it_rings_go_to_the_mind(self):
        a, alarm = self.ringing()
        hear(a, "what time is it")
        self.assertEqual(alarm.finished, [])

    def test_when_it_isnt_ringing_stop_words_are_ordinary(self):
        a, alarm = self.ringing()
        alarm.ringing_since = None
        hear(a, "no school today right")
        self.assertEqual(alarm.finished, [])


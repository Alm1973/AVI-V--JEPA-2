"""The voice brain hosted with the real arm: adapter and delivery rules."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from avi_bot.dashboard import brain_host as bh                     # noqa: E402


class Engine:
    def __init__(self):
        self.cleared = 0

    def clear(self):
        self.cleared += 1


class FakeArm:
    def __init__(self):
        self.engine = Engine()
        self.config = "cfg"


class Adapter(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.body = bh.BrainArm(
            FakeArm(), recall=lambda n: self.calls.append(("recall", n)),
            find=lambda n, look: self.calls.append(("find", n, look)) or
            {"say": f"found {n}"})

    def test_looking_at_him_goes_to_the_seat_view(self):
        self.body.look_at("me")
        self.assertEqual(self.calls, [("recall", "ATTENTIVE")])

    def test_looking_at_a_thing_finds_it(self):
        self.body.look_at("mug")
        self.assertEqual(self.calls, [("find", "mug", True)])

    def test_cancel_clears_the_queue(self):
        self.body.cancel()
        self.assertEqual(self.body._arm.engine.cleared, 1)

    def test_everything_else_passes_through(self):
        self.assertEqual(self.body.config, "cfg")

    def test_the_brain_finds_through_the_dashboard(self):
        """main.Avi._find uses the host's find -- the one with the world map,
        the backlash-safe turn and the desk layout."""
        from avi_bot import main as main_mod
        body = bh.BrainArm(FakeArm(), recall=lambda n: None,
                           find=lambda n, look: {
                               "say": "The desk, around 4:58. Left of the "
                                      "laptop.",
                               "moved": True,
                               "aim": {"source": "map", "confident": True}})
        avi = main_mod.Avi(arm=body, send=lambda *a: None, env={})
        self.addCleanup(avi.close)
        text, info = avi._find("pen")
        self.assertIn("Left of the laptop", text)
        self.assertTrue(info["moved"])


class Ann:
    def __init__(self, text="Timer done."):
        self.kind, self.text = "timer", text


class Sched:
    def __init__(self):
        self.done = []

    def delivered_ok(self, a):
        self.done.append(a)


class Brain:
    def __init__(self, pending):
        self.pending = list(pending)
        self.scheduler = Sched()

    def tick(self):
        return self.pending[0] if self.pending else None


class Delivery(unittest.TestCase):
    def host(self, here, pending=(Ann(),)):
        cues = []
        h = bh.Host(lambda: Brain(pending), present=lambda: here,
                    note=lambda m: None, cue=lambda: cues.append(1))
        h.brain                                    # build it
        return h, cues

    def test_delivered_when_he_is_there(self):
        h, cues = self.host(here=True)
        self.assertEqual(h.tick(), "Timer done.")
        self.assertEqual(len(cues), 1)
        self.assertEqual(len(h.brain.scheduler.done), 1)

    def test_an_empty_room_is_not_a_delivery(self):
        h, cues = self.host(here=False)
        self.assertIsNone(h.tick())
        self.assertEqual(cues, [])
        self.assertEqual(h.brain.scheduler.done, [], "retired undelivered")

    def test_the_loop_never_builds_the_brain(self):
        built = []
        h = bh.Host(lambda: built.append(1) or Brain([]), note=lambda m: None)
        h.tick()
        self.assertEqual(built, [])

    def test_a_brain_that_will_not_start_is_reported_not_raised(self):
        def boom():
            raise RuntimeError("no keys")
        h = bh.Host(boom, note=lambda m: None)
        self.assertIn("no keys", h.ask("hi")["error"])



class Requests(unittest.TestCase):
    """His reply to the mind goes to the mind, unless it's a request for the body."""

    def host(self):
        from avi_bot.brain import router as router_mod
        from avi_bot.dashboard.brain_host import Host

        class Brain:
            router = router_mod.Router.__new__(router_mod.Router)
        Brain.router.shortcuts = None
        return Host(lambda: Brain())

    def test_a_request_reads_as_a_command(self):
        h = self.host()
        self.assertTrue(h.reads_as_command("can you move up?"))
        self.assertTrue(h.reads_as_command("look left"))

    def test_an_answer_does_not(self):
        h = self.host()
        for words in ("No, I'm good right now", "Hi, hello", "what were you up to?", "yes"):
            self.assertFalse(h.reads_as_command(words), words)

    def test_plain_physical_and_instant_requests_take_the_short_path(self):
        h = self.host()
        for words in ("look left", "can you move up?", "look at me", "look at the laptop",
                      "wave", "nod", "turn the lamp on", "lights off", "set a timer for 5 minutes",
                      "cancel the timer", "what time is it", "what's the time", "pause",
                      "next song", "volume up", "mute", "be quiet", "quiet for 10 minutes",
                      "wake up", "go to sleep", "where's my phone", "what do you see",
                      "focus mode", "what's on my calendar", "stop the music"):
            self.assertTrue(h.reads_as_command(words), words)

    def test_talk_goes_to_the_mind_even_when_a_rule_could_catch_it(self):
        h = self.host()
        for words in ("Morning", "Good morning", "good morning!", "what are you up to?",
                      "how are you", "hi", "thanks", "thank you", "good job", "nice",
                      "no", "bad robot", "remember that my locker is 42",
                      "forget that", "what do you know about me",
                      "what have you learned", "are you there"):
            self.assertFalse(h.reads_as_command(words), words)

    def test_wake_up_is_a_request_and_good_morning_is_not(self):
        h = self.host()
        self.assertTrue(h.reads_as_command("wake up"))
        self.assertFalse(h.reads_as_command("good morning"))

    def test_a_shortcut_it_learned_counts_only_for_moves_and_controls(self):
        h = self.host()
        learned = {}

        class Shortcuts:
            def lookup(self, text):
                return learned.get(text.lower())
        h.brain.router.shortcuts = Shortcuts()
        learned["go left"] = ([("nudge", {"direction": "left"})], True)
        learned["morning"] = ([("play_emotion", {"name": "wave"})], True)
        learned["how are you"] = ([("robot_status", {})], True)
        learned["hello there"] = ([("wake", {})], True)
        learned["turn it down a bit"] = ([("media", {"action": "volume_down"})], False)
        self.assertTrue(h.reads_as_command("go left"))
        for words in ("morning", "how are you", "hello there"):
            self.assertFalse(h.reads_as_command(words), words)
        self.assertFalse(h.reads_as_command("turn it down a bit"), "not proven yet")

    def test_a_dance_and_a_complex_task_need_real_thought(self):
        h = self.host()
        for words in ("do a dance", "dance like a dolphin",
                      "look around and tell me three things you see"):
            self.assertFalse(h.reads_as_command(words), words)
        self.assertTrue(h.reads_as_command("go ahead and look at me"))


class WhatTheMindIsTold(unittest.TestCase):
    def test_a_turn_carries_his_words_what_was_done_and_what_was_said(self):
        out = {"say": "Looking left.", "tools": ["nudge"], "route": "local_rules",
               "did": [{"tool": "nudge", "args": {"direction": "left", "degrees": 15},
                        "ok": True, "error": None, "verdict": {"motion": 0.4}, "in_view": None}],
               "ok": True}
        got = bh.turn_detail("look left", out)
        self.assertEqual(got["text"], "look left")
        self.assertEqual(got["said"], "Looking left.")
        self.assertEqual(got["did"], [{"tool": "nudge", "args": {"direction": "left", "degrees": 15},
                                       "ok": True}])
        self.assertEqual(got["route"], "local_rules")

    def test_a_turn_that_did_nothing_still_says_so(self):
        got = bh.turn_detail("hm", {"say": None, "tools": [], "route": "confused", "did": []})
        self.assertEqual((got["said"], got["did"], got["route"]), (None, [], "confused"))

    def test_a_failed_move_says_it_failed(self):
        got = bh.turn_detail("look up", {"tools": ["nudge"], "did": [
            {"tool": "nudge", "args": {}, "ok": False, "error": "arm held"}]})
        self.assertFalse(got["did"][0]["ok"])

    def test_the_dashboard_publishes_exactly_that(self):
        src = (Path(__file__).resolve().parents[1] / "avi_bot/dashboard/server.py").read_text()
        self.assertIn('"command", brain_host_mod.turn_detail(text, out)', src)


if __name__ == "__main__":
    unittest.main()


class Threads(unittest.TestCase):
    def test_the_real_brain_answers_from_another_thread(self):
        """Every /ask after the first failed: 'SQLite objects created in a
        thread can only be used in that same thread'."""
        import threading
        from avi_bot import main as main_mod
        h = bh.Host(lambda: main_mod.Avi(send=lambda *a: None, env={}),
                    note=lambda m: None)
        first = h.ask("what time is it")
        self.assertNotIn("error", first)
        got = {}
        t = threading.Thread(target=lambda: got.update(
            h.ask("set a timer for 2 minutes")))
        t.start()
        t.join()
        self.assertNotIn("error", got, got)
        h.brain.close()


class SaysWhenTheModelWasNotThere(unittest.TestCase):
    def test_a_quick_rules_answer_is_flagged_for_the_page(self):
        """Out of free requests, AVI answers from the quick rules and
        seems dumber; the chat log says why."""
        from avi_bot import main as main_mod
        from avi_bot.brain import providers

        def spent(name, *a):
            raise providers.ProviderError(name, "429 try again in 9m")
        h = bh.Host(lambda: main_mod.Avi(send=spent, env={
            "GROQ_API_KEY": "x"}, cloud_first=True), note=lambda m: None)
        out = h.ask("what time is it")
        self.assertEqual(out["route"], "local_rules")
        self.assertTrue(out["fallback"])
        h.brain.close()

    def test_a_model_answer_is_not(self):
        from avi_bot import main as main_mod
        from tests.test_brain import FakeResult
        h = bh.Host(lambda: main_mod.Avi(
            send=lambda *a: FakeResult(content='{"say": "Hi."}'),
            env={"GROQ_API_KEY": "x"}, cloud_first=True),
            note=lambda m: None)
        out = h.ask("hello")
        self.assertNotIn("fallback", out)
        h.brain.close()


class RepliesAreMoreThanWords(unittest.TestCase):
    def test_a_confused_turn_shakes(self):
        from avi_bot import main as main_mod
        from avi_bot.brain import providers

        def offline(*a):
            raise providers.ProviderError("all", "offline")
        done = []
        h = bh.Host(lambda: main_mod.Avi(send=offline, env={}),
                    note=lambda m: None, perform=done.append)
        out = h.ask("xyzzy plugh frobnicate")
        self.assertEqual(out["gesture"], "shake")
        self.assertEqual(done, ["shake"])
        h.brain.close()


class EveryReplyHasABody(unittest.TestCase):
    def test_every_brain_gesture_is_playable_or_deliberately_nothing(self):
        from avi_bot.brain import schema
        from avi_bot.motion import gestures
        for g in schema.GESTURES:
            with self.subTest(g):
                self.assertIn(g, bh.ARM_GESTURE)
                arm = bh.ARM_GESTURE[g]
                if arm is not None:
                    gestures.make(arm)          # raises if the arm lacks it

    def test_every_beep_has_a_gesture_until_there_is_a_speaker(self):
        from avi_bot.brain import schema
        from avi_bot.motion import gestures
        for e in schema.EMOTIONS:
            with self.subTest(e):
                gestures.make(bh.BEEP_GESTURE[e])

    def test_a_timer_set_nods(self):
        self.assertEqual(bh.body_move(None, "neutral"), "nod")
        self.assertIsNone(bh.body_move(None, "neutral", have_speaker=True))


class SomethingToTellHim(unittest.TestCase):
    def test_a_search_result_waits_until_he_is_there(self):
        here = {"v": False}
        h = bh.Host(lambda: Brain([]), present=lambda: here["v"],
                    note=lambda m: None)
        h.announce("Found your keys. Left of the laptop.")
        self.assertIsNone(h.tick(), "told an empty room")
        here["v"] = True
        self.assertEqual(h.tick(), "Found your keys. Left of the laptop.")
        self.assertIsNone(h.tick())

    def test_it_goes_out_even_before_anyone_has_spoken_to_it(self):
        h = bh.Host(lambda: Brain([]), note=lambda m: None)
        h.announce("Found your keys.")
        self.assertEqual(h.tick(), "Found your keys.")


class WhileYouWereAway(unittest.TestCase):
    """Real scheduler and store: the reminder fires to an empty room, then
    he comes back."""

    def setUp(self):
        from avi_bot import scheduler as sched_mod
        from avi_bot.memory import db as memdb
        self.now = {"t": 1_760_000_000.0}
        clock = lambda: self.now["t"]                         # noqa: E731
        self.store = memdb.Store(clock=clock)
        self.addCleanup(self.store.close)
        sched = sched_mod.Scheduler(store=self.store, clock=clock)

        class RealBrain:
            scheduler = sched

            def tick(self):
                return sched.next_announcement()
        self.here = {"v": False}
        self.host = bh.Host(RealBrain, present=lambda: self.here["v"],
                            note=lambda m: None, clock=clock)
        self.host.brain

    def test_told_when_he_is_back_and_only_once(self):
        self.store.add_reminder(self.now["t"] + 5, "call mom")
        self.now["t"] += 6
        self.assertIsNone(self.host.tick(), "told an empty room")
        self.now["t"] += 3600                  # long past stale
        self.here["v"] = True
        said = self.host.tick()
        self.assertTrue(said.startswith("While you were away at "))
        self.assertTrue(said.endswith(": call mom"))
        self.assertIsNone(self.host.tick())
        self.assertEqual(self.host.brain.scheduler.missed_reminders(), [])

    def test_someone_who_just_asked_is_around(self):
        """'set a timer for 1 minute' from the page was told 8 minutes
        late: the seat camera had not counted him, but he had just typed
        it. (This stub brain cannot answer; the ask still counts.)"""
        self.host.ask("remind me in a minute to stretch")
        self.store.add_reminder(self.now["t"] + 60, "stretch")
        self.now["t"] += 61
        self.assertEqual(self.host.tick(), "Reminder: stretch.")

    def _speaker(self, on=True):
        spoken = []

        class Speaker:
            def enabled(self):
                return on

            def say_later(self, text):
                spoken.append(text)
        self.host.speaker = Speaker()
        return spoken

    def test_a_reminder_is_spoken_on_time_even_unseen(self):
        """He asked for reminders to be said out loud when the time comes.
        The seat camera not seeing him is not proof he can't hear it: say it
        then, and still tell him again when he is back."""
        spoken = self._speaker()
        cued = []
        self.host.cue = lambda: cued.append(1)
        self.store.add_reminder(self.now["t"] + 5, "call mom")
        self.now["t"] += 6
        self.host.tick()
        self.assertEqual(spoken, ["Reminder: call mom."])
        self.assertEqual(cued, [], "no arm cue to an empty seat")
        self.here["v"] = True
        said = self.host.tick()
        self.assertTrue(said.startswith("While you were away"))
        self.assertEqual(len(spoken), 2)
        self.assertIsNone(self.host.tick())

    def test_a_reminder_is_spoken_when_he_is_there(self):
        spoken = self._speaker()
        self.here["v"] = True
        self.store.add_reminder(self.now["t"] + 5, "drink water")
        self.now["t"] += 6
        self.assertEqual(self.host.tick(), "Reminder: drink water.")
        self.assertEqual(spoken, ["Reminder: drink water."])
        self.assertEqual(self.host.brain.scheduler.missed_reminders(), [])

    def test_speech_switched_off_stays_off(self):
        spoken = self._speaker(on=False)
        self.store.add_reminder(self.now["t"] + 5, "call mom")
        self.now["t"] += 6
        self.host.tick()
        self.assertEqual(spoken, [])

    def test_engagement_wears_off(self):
        self.host.ask("hi")
        self.now["t"] += bh.Host.ENGAGED_S + 1
        self.store.add_reminder(self.now["t"] + 5, "call mom")
        self.now["t"] += 6
        self.assertIsNone(self.host.tick(), "told an empty room")

    def test_a_restart_does_not_lose_it(self):
        self.store.add_reminder(self.now["t"] + 5, "call mom")
        self.now["t"] += 6
        self.host.tick()                       # held, he is away
        self.host.pending.clear()              # what a restart does
        self.here["v"] = True
        self.assertIn("call mom", self.host.tick())

    def test_quiet_mode_holds_what_avi_found_too(self):
        self.host.brain.scheduler.muted = lambda: True
        self.here["v"] = True
        self.host.announce("Found your keys.")
        self.assertIsNone(self.host.tick())
        self.host.brain.scheduler.muted = lambda: False
        self.assertEqual(self.host.tick(), "Found your keys.")

    def test_the_dashboard_builds_it_when_the_loop_starts(self):
        built = []
        h = bh.Host(lambda: built.append(1) or Brain([]), note=lambda m: None,
                    eager=True)
        h.loop(deadline=0)
        self.assertEqual(built, [1])


class FocusEndsOnTime(unittest.TestCase):
    """He asked for a timed session. Anything said during it is the mind's call."""

    def setUp(self):
        from avi_bot.skills import focus as focus_mod
        self.t = {"now": 1000.0}
        clock = lambda: self.t["now"]                         # noqa: E731
        self.focus = focus_mod.Focus(clock=clock)

        class B(Brain):
            focus = self.focus
        self.h = bh.Host(lambda: B([]), note=lambda m: None, clock=clock)
        self.h.brain

    def test_nothing_happens_without_a_session(self):
        self.assertIsNone(self.h.focus_tick())

    def test_a_timed_session_ends_on_time(self):
        self.focus.start(25)
        self.assertIsNone(self.h.focus_tick())
        self.t["now"] += 25 * 60
        self.assertEqual(self.h.focus_tick(), "done")
        self.assertFalse(self.focus.active)
        self.assertIn("Focus done", self.h.pending[-1]["text"])

    def test_an_open_session_never_ends_by_itself(self):
        self.focus.start(None)
        self.t["now"] += 8 * 3600
        self.assertIsNone(self.h.focus_tick())


class LookAtMe(unittest.TestCase):
    def test_him_in_the_picture_beats_the_seat_pose(self):
        """From the seat pose, recalling the seat pose moved nothing."""
        seen = []
        body = bh.BrainArm(FakeArm(), lambda n: seen.append(("recall", n)),
                           lambda n, look: None,
                           look_at_person=lambda: seen.append("centred"))
        body.look_at("me")
        self.assertEqual(seen, ["centred"])

    def test_the_local_rules_catch_it(self):
        from avi_bot.brain import intents
        for u in ("look at me", "Look at me!", "turn to me",
                  "hey avi look at me"):
            with self.subTest(u):
                got = intents.match(u)
                self.assertEqual((got.tool, got.args),
                                 ("look_at", {"target": "me"}))

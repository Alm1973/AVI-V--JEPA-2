"""Phase 2.6 (2026-11-10): continuity, checked on what each thought is actually given.
Restarts are real here: a new Mind and a new Memory opened on the same file.
Covers restarts, long conversations, conflicting information, forgotten details and
unanswered questions. The model is a fake; scripts/continuity_check.py asks a real one."""
import json
import os
import shutil
import tempfile
import unittest

from tests.test_mind import BASE, HOME, FakeBody, Memory, _calls, mind_mod, np


@unittest.skipIf(np is None, "needs numpy")
class Life(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        shutil.copy(HOME / "prompt.md", self.dir)
        self.path = os.path.join(self.dir, "mind.db")
        self.now = [BASE]
        self.seq = 0
        self.body = FakeBody()
        self.start()

    def tearDown(self):
        self.memory.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def start(self, replies=None):
        """Start (or restart) the mind on the same memory file and the same body."""
        if getattr(self, "memory", None) is not None:
            self.memory.close()
        self.body.replies = list(replies or [])
        self.memory = Memory(self.path, clock=lambda: self.now[0])
        self.mind = mind_mod.Mind(self.body, self.memory, self.dir, clock=lambda: self.now[0],
                                  sleep=lambda s: None, log=lambda m: None)
        self.mind.seen_bus = True
        return self.mind

    def event(self, kind, **detail):
        self.seq += 1
        self.body.events_out.append({"seq": self.seq, "ts": self.now[0], "kind": kind, "detail": detail})

    def he_says(self, text, then=None, later=5.0):
        """He says a line; the mind thinks with `then` as the model's answers."""
        self.now[0] += later
        self.event("reply", text=text, called=True)
        self.body.replies = list(then or [_calls(("wait", {"minutes": 5}))])
        self.mind.tick()
        for said in self.body.said[getattr(self, "_told", 0):]:      # the sound finished
            self.now[0] += 1.0
            self.event("avi_said", text=said)
        self._told = len(self.body.said)
        self.mind.read_events()

    def shown(self):
        """What the last thought was given: (system, user)."""
        return self.body.seen[-1][0]["content"], self.body.seen[-1][1]["content"]


class Restarts(Life):
    def test_a_conversation_survives_a_restart(self):
        self.he_says("my physics test is on Friday", [_calls(("say", {"text": "Noted, Friday. Which topics?"}))])
        self.he_says("mostly circuits", [_calls(("look", {"question": "is his textbook open?"})),
                                         _calls(("say", {"text": "Circuits it is."}))])
        self.start()                                         # the mind dies and comes back
        self.he_says("so what should I revise first?")
        system, user = self.shown()
        self.assertIn('him: "my physics test is on Friday"', user)
        self.assertIn('you: "Noted, Friday. Which topics?"', user)
        self.assertIn('him: "mostly circuits"', user)
        self.assertIn("is his textbook open?", user)         # what it had looked up
        self.assertIn("How you are: playful", system)        # still itself

    def test_his_unanswered_words_are_picked_up_after_a_restart(self):
        self.now[0] += 5
        self.event("reply", text="what time is my test", called=True)
        self.mind.read_events()                              # heard, then it died before answering
        m = self.start([_calls(("say", {"text": "Nine on Friday."}))])
        self.assertEqual([e["detail"]["text"] for e in m.pending], ["what time is my test"])
        self.assertTrue(m.pending[0]["detail"]["resumed"])
        m.tick()
        self.assertEqual(self.body.said, ["Nine on Friday."])

    def test_answered_or_stale_words_are_not_answered_twice(self):
        self.he_says("what time is my test", [_calls(("say", {"text": "Nine on Friday."}))])
        self.assertEqual(self.start().pending, [])           # already answered
        self.now[0] += 5
        self.event("reply", text="and where is it", called=True)
        self.mind.read_events()
        self.now[0] += 3600                                  # back an hour later
        self.assertEqual(self.start().pending, [])           # he isn't waiting any more

    def test_a_promise_outlives_the_thought_and_the_restart(self):
        self.he_says("remind me to pack my calculator tomorrow",
                     [_calls(("say", {"text": "Sure, I'll remind you tomorrow morning."}))])
        m = self.start()
        self.assertEqual(len(m.plans.words()), 1)
        self.assertIn("I'll remind you tomorrow morning", m.plans.words()[0])

    def test_who_it_is_and_what_it_learned_about_itself_survive(self):
        self.event("arrived")                                # its first memory
        self.mind.read_events()
        mind_mod.identity_mod.Identity(self.memory, lambda: self.now[0]).revise(
            note="Short answers land better with him.")
        self.now[0] += 86400 * 3
        self.start()
        self.he_says("hello")
        self.now[0] += 3600                                  # later, in its own time
        self.mind.next_think = 0
        self.body.replies = [_calls(("wait", {"minutes": 30}))]
        self.mind.tick()
        system, _ = self.shown()
        self.assertIn("Short answers land better with him.", system)
        self.assertIn("3 days old", system)


class LongConversations(Life):
    def talk(self, n):
        for i in range(n):
            self.he_says(f"point {i}: " + "detail " * 12, [_calls(("say", {"text": f"Got point {i}."}))], later=4)

    def test_the_newest_is_shown_and_it_is_told_how_much_is_not(self):
        self.talk(40)
        self.he_says("so, to sum up?")
        _, user = self.shown()
        self.assertIn("point 39", user)
        self.assertNotIn('"point 0:', user)
        self.assertRegex(user, r"\d+ earlier lines not shown")
        convo = user.split("This conversation so far")[1].split("\n\n")[0]
        self.assertLess(len(convo), 3000)                    # bounded, however long he talks

    def test_a_detail_from_early_on_can_still_be_found(self):
        self.he_says("the locker code is 4417, remember it's the blue locker",
                     [_calls(("say", {"text": "Blue locker, got it."}))])
        self.talk(40)
        found = self.mind.tools.run("recall", {"query": "locker code"})
        self.assertIn("4417", found)
        self.assertIn("he said", found)


class ConflictingInformation(Life):
    def test_a_corrected_fact_replaces_the_old_one(self):
        self.memory.believe("favourite_colour", "His favourite colour is green.", 0.8, "he said so")
        self.now[0] += 86400
        self.memory.believe("favourite_colour", "His favourite colour is blue.", 0.9, "he corrected me")
        self.he_says("what's my favourite colour?")
        _, user = self.shown()
        self.assertIn("favourite colour is blue", user)
        self.assertNotIn("favourite colour is green", user)

    def test_two_beliefs_that_disagree_are_shown_together_newest_first_with_their_ages(self):
        self.memory.believe("test_day", "His physics test is on Friday.", 0.8, "he said so")
        self.now[0] += 86400 * 2
        self.memory.believe("physics_test_moved", "The physics test moved to Monday.", 0.9, "he said so")
        for i in range(20):
            self.memory.believe(f"lamp_{i}", f"The lamp was off at check {i}.", 0.5)
        self.he_says("when is my physics test?")
        _, user = self.shown()
        self.assertLess(user.index("moved to Monday"), user.index("test is on Friday"))
        self.assertRegex(user, r"moved to Monday.*\(90%, today")
        self.assertRegex(user, r"test is on Friday.*\(80%, 2 days ago")


class ForgottenDetails(Life):
    def test_something_said_in_an_earlier_conversation_is_found_not_guessed(self):
        self.he_says("my cousin's wedding is on the 21st in Pune",
                     [_calls(("say", {"text": "The 21st, in Pune."}))])
        self.now[0] += 86400 * 6                             # nearly a week later
        self.he_says("where was that wedding again?")
        _, user = self.shown()
        self.assertNotIn("Pune", user.split("He just said")[0].split("This conversation so far")[-1]
                         if "This conversation so far" in user else "")   # not in front of it
        found = self.mind.tools.run("recall", {"query": "wedding"})
        self.assertIn("Pune", found)
        self.assertIn("21st", found)

    def test_asked_about_something_never_said_it_finds_nothing(self):
        self.he_says("hello there", [_calls(("say", {"text": "Hi."}))])
        self.assertEqual(self.mind.tools.run("recall", {"query": "passport number"}), "nothing yet")


class UnansweredQuestions(Life):
    def test_it_knows_its_question_is_open_and_is_told_not_to_repeat_it(self):
        self.he_says("set an alarm", [_calls(("say", {"text": "Sure. For what time?"}))])
        self.now[0] += 120
        self.mind.next_think = 0
        self.body.replies = [_calls(("wait", {"minutes": 10}))]
        self.mind.tick()
        _, user = self.shown()
        self.assertIn('"Sure. For what time?"', user)
        self.assertIn("hasn't answered", user)
        self.assertIn("Don't ask it again", user)

    def test_the_open_question_survives_a_restart_and_closes_when_he_answers(self):
        self.he_says("set an alarm", [_calls(("say", {"text": "Sure. For what time?"}))])
        self.start()
        self.now[0] += 60
        self.assertIn("For what time?", self.mind._open_question(self.now[0], []))
        self.he_says("seven", [_calls(("say", {"text": "Seven it is."}))])
        self.assertIsNone(self.mind._open_question(self.now[0], []))


if __name__ == "__main__":
    unittest.main()

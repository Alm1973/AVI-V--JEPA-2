"""Phase 3 (2026-11-11): what V found that can wait. Kept in its memory file, so it
survives a restart, and offered back to V at a natural break. V decides whether to say it."""
import json
import os
import shutil
import tempfile
import unittest

from tests.test_mind import BASE, HOME, Base, FakeBody, Memory, _calls, deferred_mod, mind_mod, np

DAY = 86400.0


@unittest.skipIf(np is None, "needs numpy")
class Queue(Base):
    def setUp(self):
        super().setUp()
        self.q = deferred_mod.Deferred(self.memory, clock=lambda: self.now[0])

    def test_the_most_important_comes_first_then_the_longest_waiting(self):
        self.q.add("the library book is due on Friday", 0.4)
        self.now[0] += 60
        self.q.add("his scholarship form closes tonight", 0.9)
        self.now[0] += 60
        self.q.add("a new lamp review came out", 0.4)
        self.assertEqual([r["text"].split()[1] for r in self.q.waiting()],
                         ["scholarship", "library", "new"])

    def test_the_same_discovery_twice_is_one_entry_at_the_higher_importance(self):
        a = self.q.add("the library book is due on Friday", 0.3)
        b = self.q.add("library book due Friday", 0.8)
        self.assertEqual(b["same_as"], a["id"])
        rows = self.q.waiting()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["importance"], 0.8)

    def test_what_he_was_told_this_week_is_not_new_again(self):
        a = self.q.add("the library book is due on Friday")
        self.q.close(a["id"])
        self.now[0] += DAY
        out = self.q.add("library book is due Friday")
        self.assertFalse(out["deferred"])
        self.assertIn("already_told", out)
        self.now[0] += 8 * DAY
        self.assertTrue(self.q.add("library book is due Friday")["deferred"])

    def test_an_offer_is_counted_and_stops_after_a_few_breaks(self):
        self.q.add("the library book is due on Friday")
        for _ in range(deferred_mod.MAX_OFFERS):
            self.assertEqual(len(self.q.offer()), 1)
        self.assertEqual(self.q.offer(), [])
        self.assertEqual(self.q.offerable(), 0)
        self.assertEqual(len(self.q.waiting()), 1)             # still there for its own time

    def test_saying_it_aloud_takes_an_offered_one_off_the_queue(self):
        a = self.q.add("the library book is due on Friday")
        b = self.q.add("a firmware update is out for the printer")
        self.assertEqual(self.q.note_spoken(["Your library book is due Friday, by the way."]), [])
        self.q.offer(1)                                        # only offered ones count
        self.assertEqual(self.q.note_spoken(["Your library book is due Friday, by the way."]),
                         [a["id"]])
        self.assertEqual([r["id"] for r in self.q.waiting()], [b["id"]])

    def test_stale_ones_expire_and_the_list_stays_small(self):
        self.q.add("an old thing nobody needs now")
        self.now[0] += deferred_mod.KEEP_S + 1
        self.assertEqual(self.q.waiting(), [])
        for i in range(deferred_mod.MAX_WAITING + 5):
            self.q.add(f"discovery number {i} about topic{i} zz{i}", 0.9 if i else 0.1)
        rows = self.q.waiting()
        self.assertEqual(len(rows), deferred_mod.MAX_WAITING)
        self.assertNotIn("discovery number 0 ", [r["text"][:19] for r in rows])   # least important went

    def test_bad_input_is_an_answer_not_a_crash(self):
        self.assertIn("error", self.q.add("  "))
        self.assertIn("error", self.q.add("something", importance="very"))
        self.assertFalse(self.q.close(99)["done"])


@unittest.skipIf(np is None, "needs numpy")
class AcrossRestarts(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        shutil.copy(HOME / "prompt.md", self.dir)
        self.path = os.path.join(self.dir, "mind.db")
        self.now = [BASE]
        self.body = FakeBody()
        self.memory = None

    def tearDown(self):
        self.memory.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def start(self, replies=None):
        if self.memory is not None:
            self.memory.close()
        self.body.replies = list(replies or [])
        self.memory = Memory(self.path, clock=lambda: self.now[0])
        m = mind_mod.Mind(self.body, self.memory, self.dir, clock=lambda: self.now[0],
                          sleep=lambda s: None, log=lambda m: None)
        m.seen_bus = True
        return m

    def test_a_deferred_discovery_survives_a_restart_and_comes_out_when_he_sits_down(self):
        self.body.state_now.update(here=False)
        m = self.start([_calls(("defer", {"text": "the bike shop has his part in stock",
                                          "importance": 0.7}), ("wait", {"minutes": 600}))])
        m.tick()
        self.assertEqual(len(m.deferred.waiting()), 1)
        self.now[0] = BASE + 3600
        m = self.start([_calls(("say", {"text": "The bike shop has your part in stock."}))])
        self.assertEqual(len(m.deferred.waiting()), 1)         # a new mind, the same queue
        self.body.state_now.update(here=True, faces=1, here_since=self.now[0])
        m.tick()                                               # seated: the clock starts
        self.assertEqual(self.body.said, [])
        self.now[0] += mind_mod.SAT_DOWN_S + 1
        self.assertEqual(m.tick(), "thought")
        user = self.body.seen[-1][1]["content"]
        self.assertIn("sat_down", user)
        self.assertIn("now may be one (he just sat down)", user)
        self.assertIn("the bike shop has his part in stock (worth a mention", user)
        self.assertEqual(self.body.said, ["The bike shop has your part in stock."])
        self.assertEqual(m.deferred.waiting(), [])             # told, so off the queue


@unittest.skipIf(np is None, "needs numpy")
class InTheMind(Base):
    def test_its_own_time_lists_what_is_saved_without_using_up_offers(self):
        m = self.mind([_calls(("wait", {"minutes": 600}))])
        self.body.state_now.update(here=False)
        m.deferred.add("the bike shop has his part in stock", 0.7)
        m.tick()
        user = self.body.seen[0][1]["content"]
        self.assertIn("Saved for a good moment (1;", user)
        self.assertEqual(m.deferred.waiting()[0]["offered"], 0)

    def test_a_conversation_winding_down_wakes_it_once_with_what_is_saved(self):
        m = self.mind([_calls(("wait", {"minutes": 600}))] * 4)
        m.tick()
        m.seen_bus = True
        m.deferred.add("the bike shop has his part in stock", 0.7)
        self.memory.turn("him", "thanks, that's all", ts=BASE + 10)
        self.now[0] = BASE + 30
        self.assertIsNone(m.tick())                            # not a lull yet
        self.now[0] = BASE + 10 + 61
        self.assertEqual(m.tick(), "thought")
        user = self.body.seen[-1][1]["content"]
        self.assertIn("good_moment", user)
        self.assertIn("wound down", user)
        self.assertIn("bike shop", user)
        self.now[0] += 120
        self.assertIsNone(m.tick())                            # once per conversation
        self.assertEqual(len(self.body.seen), 2)

    def test_nothing_saved_means_no_extra_thought_at_a_lull(self):
        m = self.mind([_calls(("wait", {"minutes": 600}))] * 2)
        m.tick()
        self.memory.turn("him", "thanks, that's all", ts=BASE + 10)
        self.now[0] = BASE + 100
        self.assertIsNone(m.tick())
        self.assertEqual(len(self.body.seen), 1)

    def test_no_good_moment_while_he_asked_for_quiet_or_pressed_stop(self):
        for flag in ({"muted": True}, {"stopped_for_s": 300}):
            m = self.mind([_calls(("wait", {"minutes": 600}))] * 2)
            m.tick()
            m.deferred.add(f"something for later {sorted(flag)[0]}", 0.7)
            self.memory.turn("him", "thanks, that's all", ts=self.now[0] + 10)
            self.body.state_now.update(flag)
            self.now[0] += 100
            self.assertIsNone(m.tick(), flag)
            self.now[0] += 2000
            self.body.state_now.update(muted=False, stopped_for_s=0)

    def test_a_greeting_offers_one_line_of_it_inside_the_reply_budget(self):
        m = self.mind([_calls(("say", {"text": "Hey. The bike shop has your part in stock."}))])
        m.seen_bus = True
        m.deferred.add("the bike shop has his part in stock, " + "and more detail " * 30, 0.7)
        m.deferred.add("a second thing", 0.2)
        self.body.events_out.append({"seq": 1, "ts": BASE, "kind": "reply",
                                     "detail": {"text": "hey V, I'm back"}})
        m.tick()
        user = self.body.seen[0][1]["content"]
        line = next(l for l in user.split("\n\n") if l.startswith("Saved for a good moment"))
        self.assertIn("he just greeted you", line)
        self.assertLessEqual(len(line), mind_mod.TALK_ATTENTION)
        self.assertNotIn("a second thing", user)
        self.assertEqual([r["text"] for r in m.deferred.waiting()], ["a second thing"])

    def test_the_defer_tool_adds_and_closes(self):
        m = self.mind()
        out = json.loads(m.tools.run("defer", {"text": "the printer firmware is out", "importance": 0.3}))
        self.assertTrue(out["deferred"])
        self.assertTrue(json.loads(m.tools.run("defer", {"done": out["id"]}))["done"])
        self.assertEqual(m.deferred.waiting(), [])


if __name__ == "__main__":
    unittest.main()

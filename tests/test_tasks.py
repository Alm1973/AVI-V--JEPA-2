"""Phase 3 (2026-11-11): work of V's own that takes more than one thought. Bounded,
checkpointed, resumed after a conversation, a pause or a restart, and it always stops."""
import json
import os
import shutil
import tempfile
import unittest

from tests.test_mind import BASE, HOME, Base, FakeBody, Memory, _calls, mind_mod, np, tasks_mod

WAIT = ("wait", {"minutes": 600})


def at(ts):
    return mind_mod.time.strftime("%Y-%m-%d %H:%M", mind_mod.time.localtime(ts))


@unittest.skipIf(np is None, "needs numpy")
class Store(Base):
    def setUp(self):
        super().setUp()
        self.t = tasks_mod.Tasks(self.memory, clock=lambda: self.now[0])

    def step(self, tid, note=None):
        if note:
            self.t.checkpoint(tid, note)
        self.now[0] += tasks_mod.STEP_GAP_S
        return self.t.step_done(tid, saved=bool(note))

    def test_a_task_starts_active_with_limits_it_did_not_have_to_ask_for(self):
        out = self.t.add("compare three desk lamps for him", why="his is flickering")
        got = self.t.get(out["id"])
        self.assertEqual((got["state"], got["steps"], got["max_steps"]),
                         ("active", 0, tasks_mod.DEFAULT_STEPS))
        self.assertEqual(got["stop_at"], BASE + tasks_mod.KEEP_S)
        self.assertEqual(self.t.due()["id"], out["id"])

    def test_a_checkpoint_is_where_the_next_step_starts(self):
        tid = self.t.add("compare three desk lamps")["id"]
        self.step(tid, "read two reviews; next: prices")
        self.assertIn("Where you left off: read two reviews; next: prices",
                      tasks_mod.Tasks.step_words(self.t.get(tid)))
        self.assertIn("step 2 of 8", tasks_mod.Tasks.step_words(self.t.get(tid)))

    def test_it_stops_at_its_step_limit(self):
        tid = self.t.add("compare three desk lamps", max_steps=3)["id"]
        for i in range(3):
            got = self.step(tid, f"piece {i} done")
        self.assertEqual((got["state"], got["ended_why"]), ("stopped", "it reached its 3-step limit"))
        self.assertIsNone(self.t.due())
        self.assertEqual([t["id"] for t in self.t.ended_lately()], [tid])

    def test_it_can_be_given_more_steps_but_never_past_the_hard_limit(self):
        tid = self.t.add("a long read", max_steps=2)["id"]
        for i in range(2):
            self.step(tid, f"piece {i}")
        self.assertIn("error", self.t.resume(tid))
        self.assertEqual(self.t.resume(tid, max_steps=999)["steps_left"], tasks_mod.HARD_STEPS - 2)
        for i in range(2, tasks_mod.HARD_STEPS):
            self.memory.put("task_steps", None)                # a new day each time
            got = self.step(tid, f"piece {i}")
        self.assertEqual(got["state"], "stopped")
        self.assertIn("all 30 steps", self.t.resume(tid, max_steps=999)["error"])
        self.assertEqual(self.t.add("x", max_steps=500)["max_steps"], tasks_mod.HARD_STEPS)

    def test_steps_that_save_nothing_pause_it(self):
        tid = self.t.add("compare three desk lamps")["id"]
        self.assertEqual(self.step(tid)["state"], "active")
        got = self.step(tid)
        self.assertEqual(got["state"], "paused")
        self.assertIn("saved no checkpoint", got["ended_why"])
        self.assertIsNone(self.t.due())
        self.assertTrue(self.t.resume(tid)["resumed"])
        self.assertEqual(self.t.get(tid)["blank"], 0)

    def test_the_same_checkpoint_three_times_is_stuck(self):
        tid = self.t.add("compare three desk lamps")["id"]
        for _ in range(2):
            self.assertEqual(self.step(tid, "still looking for prices")["state"], "active")
        got = self.step(tid, "still looking for prices")
        self.assertEqual(got["state"], "paused")
        self.assertIn("stuck", got["ended_why"])

    def test_its_time_runs_out(self):
        tid = self.t.add("check the forecast before his trip", until=at(BASE + 3600))["id"]
        self.now[0] = BASE + 3700
        self.assertIsNone(self.t.due())
        got = self.t.get(tid)
        self.assertEqual((got["state"], got["ended_why"]), ("stopped", "its time ran out"))
        self.assertIn("error", self.t.resume(tid))
        self.assertIn("error", self.t.add("x", until=at(BASE - 60)))
        self.assertIn("error", self.t.add("x", until="next tuesday"))

    def test_a_day_has_only_so_many_steps_across_all_tasks(self):
        a = self.t.add("one", max_steps=30)["id"]
        b = self.t.add("two", max_steps=30)["id"]
        for i in range(tasks_mod.DAILY_STEPS):
            self.step(a if i % 2 else b, f"piece {i}")
        self.assertEqual(self.t.steps_left_today(), 0)
        self.assertIsNone(self.t.due())
        self.now[0] += 86400.0
        self.assertIsNotNone(self.t.due())

    def test_only_so_many_open_at_once(self):
        for i in range(tasks_mod.MAX_OPEN):
            self.assertIn("id", self.t.add(f"task {i}"))
        self.assertIn("error", self.t.add("one too many"))
        self.t.finish(1, "done with it")
        self.assertIn("id", self.t.add("now there's room"))

    def test_the_one_left_alone_longest_goes_next(self):
        a = self.t.add("one")["id"]
        self.now[0] += 1
        b = self.t.add("two")["id"]
        self.assertEqual(self.t.due()["id"], a)
        self.step(a, "did a bit")
        self.assertEqual(self.t.due()["id"], b)

    def test_pause_and_finish_and_bad_input(self):
        tid = self.t.add("compare three desk lamps")["id"]
        self.assertTrue(self.t.pause(tid, "he needs the desk")["paused"])
        self.assertIsNone(self.t.due())
        self.assertIn("paused: he needs the desk", tasks_mod.Tasks.line(self.t.get(tid)))
        self.t.resume(tid)
        self.assertTrue(self.t.finish(tid, "the middle one is best")["done"])
        self.assertEqual(self.t.open(), [])
        for bad in (self.t.finish(tid), self.t.checkpoint(tid, "x"), self.t.pause(99),
                    self.t.resume("nine"), self.t.add("  "), self.t.add("x", max_steps="many")):
            self.assertIn("error", bad)
        self.assertIn("error", self.t.checkpoint(self.t.add("y")["id"], "  "))


class Life(unittest.TestCase):
    """Restarts are real: a new Mind and a new Memory on the same file."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        shutil.copy(HOME / "prompt.md", self.dir)
        self.path = os.path.join(self.dir, "mind.db")
        self.now = [BASE]
        self.seq = 0
        self.body = FakeBody()
        self.body.state_now.update(here=False)
        self.memory = None

    def tearDown(self):
        self.memory.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def start(self, replies=None):
        if self.memory is not None:
            self.memory.close()
        self.body.replies = list(replies or [])
        self.memory = Memory(self.path, clock=lambda: self.now[0])
        self.mind = mind_mod.Mind(self.body, self.memory, self.dir, clock=lambda: self.now[0],
                                  sleep=lambda s: None, log=lambda m: None)
        self.mind.seen_bus = True
        return self.mind

    def says(self, text):
        self.seq += 1
        self.body.events_out.append({"seq": self.seq, "ts": self.now[0], "kind": "reply",
                                     "detail": {"text": text}})

    def last(self):
        return self.body.seen[-1][1]["content"]


@unittest.skipIf(np is None, "needs numpy")
class InTheMind(Life):
    def begin(self, extra=(), **task):
        """A first thought that starts a task; returns the mind."""
        m = self.start([_calls(("task", dict({"text": "compare three desk lamps for him",
                                              "why": "his is flickering"}, **task)), WAIT)]
                       + list(extra))
        self.assertEqual(m.tick(), "thought")
        return m

    def test_it_works_on_a_task_while_he_is_away_and_stops_when_done(self):
        """V can continue a bounded task while the user is away."""
        m = self.begin([
            _calls(("task", {"id": 1, "checkpoint": "read two reviews; next: prices"}), WAIT),
            _calls(("task", {"id": 1, "checkpoint": "prices found; next: pick one"}), WAIT),
            _calls(("task", {"done": 1, "result": "the middle one: steady light, 30 dollars"}), WAIT),
        ])
        for i in range(3):
            self.now[0] += tasks_mod.STEP_GAP_S + 1
            self.assertEqual(m.tick(), "thought", i)
        self.assertIn("Your task now: [1] compare three desk lamps for him. Why: his is flickering. "
                      "This is step 3 of 8. Where you left off: prices found; next: pick one",
                      self.last())
        got = m.tasks.get(1)
        self.assertEqual((got["state"], got["steps"]), ("done", 3))
        self.assertIn("middle one", got["result"])
        self.now[0] += 600
        self.assertIsNone(m.tick())                          # nothing left to do: no more thoughts
        self.assertEqual(len(self.body.seen), 4)

    def test_a_step_gets_every_tool_and_the_copy_cannot_skip_it(self):
        m = self.begin([_calls(("task", {"id": 1, "checkpoint": "started"}), WAIT)])
        m.models.copy.should_skip = lambda f: True
        tools = []
        model = self.body.model
        self.body.model = lambda msgs, t=None, prefer=None, quick=False: (
            tools.append(t), model(msgs, t, prefer))[1]
        self.now[0] += tasks_mod.STEP_GAP_S + 1
        self.assertEqual(m.tick(), "thought")
        self.assertIs(tools[0], mind_mod.tools_mod.SCHEMAS)

    def test_it_pauses_for_a_conversation_and_resumes_after(self):
        """It can pause a task for a conversation and later resume it."""
        m = self.begin([
            _calls(("task", {"id": 1, "checkpoint": "read two reviews; next: prices"}), WAIT),
            _calls(("say", {"text": "Comparing desk lamps for you. Two reviews in."})),
            _calls(("task", {"id": 1, "checkpoint": "prices found; next: pick one"}), WAIT),
        ])
        self.now[0] += tasks_mod.STEP_GAP_S + 1
        m.tick()                                             # step 1
        self.body.state_now.update(here=True)
        self.now[0] += tasks_mod.STEP_GAP_S + 1              # step 2 is due, and he speaks
        self.says("what are you up to?")
        self.assertEqual(m.tick(), "thought")
        self.assertEqual(m.status["state"], "conversation")
        self.assertIn("You're partway through your task [1] compare three desk lamps", self.last())
        self.assertIn("it waits while you talk", self.last())
        self.assertNotIn("Your task now", self.last())
        self.assertEqual(self.body.said, ["Comparing desk lamps for you. Two reviews in."])
        self.assertEqual(m.tasks.get(1)["steps"], 1)         # the reply was not a step
        self.now[0] += 30
        self.assertIsNone(m.tick())                          # still talking: the task waits
        self.now[0] += mind_mod.attention_mod.LIVE_S
        self.assertEqual(m.tick(), "thought")                # he's done: it goes on
        self.assertIn("This is step 2 of 8. Where you left off: read two reviews; next: prices",
                      self.last())
        self.assertEqual(m.tasks.get(1)["steps"], 2)

    def test_his_words_mid_step_set_the_step_aside_uncounted(self):
        m = self.begin([_calls(("say", {"text": "Yes?"})),
                        _calls(("task", {"id": 1, "checkpoint": "started; next: reviews"}), WAIT)])
        self.now[0] += tasks_mod.STEP_GAP_S + 1
        self.says("V?")                                      # arrives as the step's thought begins
        m.next_step(self.now[0]) if not m.pending else None
        m.pending.append({"kind": "task_step", "ts": self.now[0], "detail": {"id": 1, "step": 1, "of": 8}})
        m.assess(self.now[0])
        m.think("task_step", {})
        self.assertEqual(m.tasks.get(1)["steps"], 0)
        self.assertEqual([e["kind"] for e in m.pending], ["reply"])
        m.tick()
        self.assertEqual(self.body.said, ["Yes?"])
        self.now[0] += mind_mod.attention_mod.LIVE_S + 1
        m.tick()
        self.assertEqual(m.tasks.get(1)["steps"], 1)

    def test_a_restart_mid_task_picks_up_from_the_checkpoint(self):
        m = self.begin([_calls(("task", {"id": 1, "checkpoint": "read two reviews; next: prices"}), WAIT)])
        self.now[0] += tasks_mod.STEP_GAP_S + 1
        m.tick()
        self.assertEqual(m.attention.focus()["kind"], "task")
        self.now[0] += 5
        m = self.start([_calls(("task", {"id": 1, "checkpoint": "prices found; next: pick one"}), WAIT)])
        self.assertEqual(m.attention.focus()["task"], 1)     # it knows what it was on
        self.now[0] += tasks_mod.STEP_GAP_S
        self.assertEqual(m.tick(), "thought")
        self.assertIn("This is step 2 of 8. Where you left off: read two reviews; next: prices",
                      self.last())
        self.assertEqual(m.tasks.get(1)["steps"], 2)

    def test_it_never_spins(self):
        """It does not spin indefinitely or make unbounded model calls: a model that
        never saves, never finishes and never stops calling tools gets two steps of
        STEP_CALLS model calls each, then the task is paused."""
        m = self.begin([_calls(("look", {"question": "anything?"}))] * 500, max_steps=30)
        for _ in range(40):
            self.now[0] += tasks_mod.STEP_GAP_S + 1
            m.tick()
        self.assertEqual(len(self.body.seen), 1 + 2 * mind_mod.STEP_CALLS)
        self.assertIn("Wrap up now", json.dumps(self.body.seen[-1]))
        got = m.tasks.get(1)
        self.assertEqual((got["state"], got["steps"]), ("paused", 2))

    def test_a_task_that_keeps_saving_still_ends_at_its_limit_and_v_is_told(self):
        m = self.begin([_calls(("task", {"id": 1, "checkpoint": f"piece {i}"}), WAIT) for i in range(20)]
                       + [_calls(WAIT)], max_steps=4)
        for _ in range(20):
            self.now[0] += tasks_mod.STEP_GAP_S + 1
            m.tick()
        self.assertEqual(m.tasks.get(1)["state"], "stopped")
        self.assertEqual(len(self.body.seen), 1 + 4)
        m.next_think = 0
        m.tick()
        self.assertIn("Tasks that stopped themselves", self.last())
        self.assertIn("it reached its 4-step limit", self.last())

    def test_background_work_waits_when_thinking_is_short_or_it_is_paused(self):
        """Resource-aware: no step while degraded or paused; the task itself is untouched."""
        m = self.begin([_calls(("task", {"id": 1, "checkpoint": "started"}), WAIT)] * 3)
        self.now[0] += tasks_mod.STEP_GAP_S + 1
        self.body.state_now.update(thinking={"thoughts_left": 5})
        self.assertIsNone(m.tick())
        self.assertEqual(m.status["state"], "degraded")
        self.body.state_now.update(thinking={"thoughts_left": 100}, stopped_for_s=600)
        self.assertIsNone(m.tick())
        self.assertEqual(m.status["state"], "paused")
        self.body.state_now.update(stopped_for_s=0, moving=True)
        self.assertIsNone(m.tick())
        self.assertEqual((m.tasks.get(1)["state"], m.tasks.get(1)["steps"]), ("active", 0))
        self.body.state_now.update(moving=False)
        self.assertEqual(m.tick(), "thought")
        self.assertEqual(m.status["state"], "active")

    def test_a_pause_from_outside_keeps_the_task_through_a_restart(self):
        """User can pause or quiet it without losing task state."""
        m = self.begin([_calls(("task", {"id": 1, "checkpoint": "read two reviews; next: prices"}), WAIT)])
        self.now[0] += tasks_mod.STEP_GAP_S + 1
        m.tick()
        m.runtime.pause("exam week")
        self.now[0] += 3600
        m = self.start([_calls(("task", {"id": 1, "checkpoint": "prices found"}), WAIT)])
        self.assertIsNone(m.tick())                          # paused: no step, no check-in
        got = m.tasks.get(1)
        self.assertEqual((got["state"], got["steps"], got["checkpoint"]),
                         ("active", 1, "read two reviews; next: prices"))
        m.runtime.resume()
        self.assertEqual(m.tick(), "thought")
        self.assertEqual(m.tasks.get(1)["steps"], 2)

    def test_a_task_paused_until_a_time_is_picked_up_by_its_plan(self):
        m = self.begin([_calls(WAIT), _calls(("task", {"id": 1, "checkpoint": "back on it"}), WAIT)])
        out = json.loads(m.tools.run("task", {"id": 1, "resume_at": at(BASE + 7200)}))
        self.assertTrue(out["paused"])
        self.assertIn("go on with your task [1]", m.plans.words()[0])
        self.now[0] = BASE + 3600
        self.assertIsNone(m.tick())
        self.now[0] = BASE + 7300
        self.assertEqual(m.tick(), "thought")                # the plan wakes it
        self.assertEqual(m.tasks.get(1)["state"], "active")
        self.now[0] += 5
        self.assertEqual(m.tick(), "thought")                # and the step follows
        self.assertEqual(m.tasks.get(1)["steps"], 1)

    def test_its_own_time_lists_its_tasks_and_why_one_is_waiting(self):
        m = self.begin([_calls(WAIT)])
        m.tasks.checkpoint(1, "read two reviews; next: prices")
        self.body.state_now.update(thinking={"thoughts_left": 5})
        m.next_think = 0
        m.tick()
        self.assertIn("Your tasks (you're woken for each step; if you work on one now, `task` "
                      "checkpoint it: this thought then counts as one of its steps; waiting now: "
                      "thinking is nearly out",
                      self.last())
        self.assertIn("- [1] compare three desk lamps for him (step 0 of 8); where it is: read two "
                      "reviews; next: prices", self.last())


@unittest.skipIf(np is None, "needs numpy")
class FitsTheReply(Base):
    """What a reply carries of all this stays inside the talking prompt's size guard."""

    def test_a_reply_with_a_task_and_saved_things_is_still_under_the_guard(self):
        from tests.test_mind import SmallerThoughts
        helper = SmallerThoughts("populate")
        helper.memory, helper.now = self.memory, self.now
        helper.populate()
        m = self.mind([_calls(("wait", {"minutes": 5}))])
        m.seen_bus = True
        self.body.state_now.update(thinking={"thoughts_left": 40})
        m.tasks.add("compare three desk lamps for him and find which shop has it " * 3,
                    why="his is flickering " * 5, stop_when="one is clearly best " * 5)
        m.tasks.checkpoint(1, "read two long reviews and a forum thread; next: prices " * 6)
        for i in range(6):
            m.deferred.add(f"discovery {i}: the bike shop near school has part {i} in stock " * 4, 0.7)
        calls = []
        model = self.body.model
        self.body.model = lambda msgs, tools=None, prefer=None, quick=False: (
            calls.append((json.loads(json.dumps(msgs)), tools)), model(msgs, tools, prefer))[1]
        self.body.events_out.append({"seq": 1, "ts": BASE, "kind": "reply",
                                     "detail": {"text": "hey V, what are you up to?"}})
        m.tick()
        msgs, tools = calls[0]
        user = msgs[1]["content"]
        self.assertIn("You're partway through your task [1]", user)
        self.assertIn("Saved for a good moment", user)
        extra = [b for b in user.split("\n\n")
                 if b.startswith(("You're partway", "Saved for a good moment"))]
        self.assertEqual(len(extra), 2)
        self.assertLessEqual(max(len(b) for b in extra), mind_mod.TALK_LINE)
        self.assertEqual(user.count("- belief_"), mind_mod.TALK_BELIEFS - 2)   # each took one's place
        size = (len(msgs[0]["content"]) + len(user) + len(json.dumps(tools))) // 4
        self.assertLess(size, 2250)


if __name__ == "__main__":
    unittest.main()

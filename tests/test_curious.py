"""Phase 5.1-5.2 (2026-11-13): what V wonders about. Questions from its observations,
gaps in what it knows, repeated failures and its own interests; scored from named
factors; pursued as bounded tasks; closed with what was found or why it stopped; and
never looked into again without new evidence."""
import json
import unittest

import tests.test_tasks as tt
from tests.test_mind import BASE, Base, Memory, _calls, curious_mod, mind_mod, np, tasks_mod

WAIT = ("wait", {"minutes": 600})
DAY = 86400.0


@unittest.skipIf(np is None, "needs numpy")
class Record(Base):
    def setUp(self):
        super().setUp()
        self.c = curious_mod.Curious(self.memory, clock=lambda: self.now[0])
        self.t = tasks_mod.Tasks(self.memory, clock=lambda: self.now[0])

    def test_a_question_is_kept_with_its_reasons_and_each_factor(self):
        out = self.c.add("how do desk lamps flicker at low brightness", why="his lamp flickers",
                         evidence="it flickered on two evenings", next_step="read about PWM dimming",
                         usefulness=0.8, steps=3)
        self.assertTrue(out["added"])
        got = self.c.explain(out["id"])
        self.assertEqual(got["from"], "you")
        self.assertEqual(got["evidence"], "it flickered on two evenings")
        self.assertEqual(set(got["factors"]), {"novelty", "usefulness", "gain", "cost", "interrupt"})
        self.assertEqual(got["factors"]["usefulness"], 0.8)
        self.assertEqual(got["factors"]["novelty"], 1.0)               # nothing known about it
        self.assertEqual(got["score"], out["score"])
        self.assertEqual(got["weights"], curious_mod.WEIGHTS)
        self.assertEqual((got["risk"], got["privacy"]), ("safe", "public"))

    def test_the_same_question_is_one_entry_and_new_evidence_joins_it(self):
        a = self.c.add("why does the lamp flicker", evidence="seen tuesday")["id"]
        b = self.c.add("why does the lamp flicker at night?", evidence="seen again friday")
        self.assertEqual(b["same_as"], a)
        self.assertEqual(len(self.c.open()), 1)
        self.assertIn("friday", self.c.get(a)["evidence"])
        self.assertIn("tuesday", self.c.get(a)["evidence"])

    def test_a_short_question_is_not_the_same_as_a_longer_one_sharing_its_word(self):
        a = self.c.add("which desk lamp has steady light")["id"]
        self.c.close(a, "the middle one", checked="a test")
        self.assertTrue(self.c.add("why is the light on")["added"])

    def test_a_closed_question_is_not_asked_again_without_new_evidence(self):
        a = self.c.add("why does the lamp flicker", evidence="seen tuesday")["id"]
        self.c.close(a, "its dimmer uses slow PWM", checked="a test")
        again = self.c.add("why does the lamp flicker", evidence="seen tuesday")
        self.assertFalse(again["added"])
        self.assertEqual(again["already"], "answered")
        self.assertIn("slow PWM", again["found"])
        self.assertFalse(self.c.add("why does the lamp flicker")["added"])   # no evidence at all
        new = self.c.add("why does the lamp flicker", evidence="now it flickers at full brightness too")
        self.assertTrue(new["added"])
        self.assertEqual(new["again_of"], a)
        self.assertIn("again, new evidence since", self.c.line(self.c.get(new["id"])))

    def test_a_negative_result_is_kept_and_counts_as_looked_into(self):
        a = self.c.add("what brand is the speaker on the shelf")["id"]
        self.assertTrue(self.c.close(a, "no label visible from here", found=False)["unanswered"])
        got = self.c.get(a)
        self.assertEqual((got["state"], got["outcome"]), ("unanswered", "no label visible from here"))
        self.assertEqual(self.c.add("what brand is the speaker on the shelf")["already"],
                         "no answer found")
        self.assertIn("error", self.c.close(a, "again", checked="a test"))
        self.assertIn("error", self.c.close(self.c.add("x y z")["id"], "  ", checked="a test"))   # what was tried

    def test_a_question_whose_pursuit_acts_outside_needs_his_yes(self):
        risky = [self.c.add(q)["id"] for q in (
            "should I email the shop about the lamp", "buy a new bulb for him",
            "install a newer camera driver", "move the arm to see behind the monitor")]
        for cid in risky:
            self.assertEqual(self.c.get(cid)["risk"], "needs his yes")
            self.assertIn("ask him first", self.c.pursue(cid, self.t)["error"])
        self.assertIsNone(self.c.best())
        self.assertEqual(self.t.open(), [])
        self.assertIn("needs his yes", self.c.words()[0])

    def test_a_question_about_people_is_pursued_locally(self):
        cid = self.c.add("who is the person who visits on fridays")["id"]
        self.assertEqual(self.c.get(cid)["privacy"], "personal")
        tid = self.c.pursue(cid, self.t)["task"]
        self.assertIn("nothing about him goes into a web search", self.t.get(tid)["text"])

    def test_pursuing_starts_a_bounded_task_and_its_end_closes_the_question(self):
        a = self.c.add("which desk lamp has steady light", steps=3,
                       next_step="read two reviews")["id"]
        got = self.c.pursue(a, self.t)
        task = self.t.get(got["task"])
        self.assertEqual((task["max_steps"], self.c.get(a)["state"]), (3, "pursuing"))
        self.assertIn("Start: read two reviews", task["text"])
        self.assertIn(f"your question [{a}]", task["why"])
        self.assertIn("error", self.c.pursue(a, self.t))                 # already going
        self.assertEqual(self.c.settle(self.t), [])                      # still going
        self.t.finish(got["task"], "the middle one, 30 dollars")
        closed = self.c.settle(self.t)
        self.assertEqual([c["id"] for c in closed], [a])
        self.assertEqual((closed[0]["state"], closed[0]["outcome"]),
                         ("answered", "the middle one, 30 dollars [not checked]"))

    def test_a_task_that_stops_itself_leaves_where_it_got_to_and_why(self):
        a = self.c.add("which desk lamp has steady light", steps=2)["id"]
        tid = self.c.pursue(a, self.t)["task"]
        for note in ("read one review; next: prices", "prices for two; next: a third"):
            self.t.checkpoint(tid, note)
            self.now[0] += tasks_mod.STEP_GAP_S
            self.t.step_done(tid, saved=True)
        got = self.c.settle(self.t)[0]
        self.assertEqual(got["state"], "stopped")
        self.assertEqual(got["outcome"], "prices for two; next: a third")
        self.assertIn("2-step limit", got["ended_why"])
        self.assertEqual(got["steps_used"], 2)
        self.assertIn("stopped", self.c.words()[-1])
        self.assertFalse(self.c.add("which desk lamp has steady light")["added"])

    def test_closing_or_dropping_a_question_ends_its_task(self):
        a = self.c.add("which desk lamp has steady light")["id"]
        tid = self.c.pursue(a, self.t)["task"]
        self.c.close(a, "the middle one", tasks=self.t, checked="a test")
        self.assertEqual(self.t.get(tid)["state"], "done")
        b = self.c.add("what is the hum near the window")["id"]
        tid = self.c.pursue(b, self.t)["task"]
        self.c.drop(b, "it stopped", tasks=self.t)
        self.assertEqual(self.t.get(tid)["state"], "stopped")
        self.assertEqual(self.c.get(b)["state"], "dropped")

    def test_it_keeps_a_bounded_list_and_lets_old_ones_go(self):
        for i in range(curious_mod.MAX_OPEN + 3):
            self.c.add(f"question number {i} about topic{i} alpha{i}", usefulness=i / 40)
        rows = self.c.open()
        self.assertEqual(len(rows), curious_mod.MAX_OPEN)
        self.assertNotIn("topic0 ", " ".join(r["question"] + " " for r in rows))   # lowest went
        self.assertTrue(self.c.add("question number 0 about topic0 alpha0")["added"])  # not closed
        self.now[0] += curious_mod.KEEP_S + 1
        self.assertEqual(self.c.open(), [])

    def test_what_it_already_believes_is_less_new(self):
        self.memory.believe("his_lamp", "flickers when dimmed", 0.9)
        known = self.c.add("does his lamp flicker when dimmed")
        fresh = self.c.add("how far is the nearest library")
        self.assertLess(self.c.get(known["id"])["novelty"], self.c.get(fresh["id"])["novelty"])
        self.assertLess(known["score"], fresh["score"])

    def test_the_best_one_to_start_alone_is_safe_and_scores_highest(self):
        self.c.add("email the shop about stock", usefulness=1.0)
        low = self.c.add("what is the hum near the window", usefulness=0.1)["id"]
        high = self.c.add("which desk lamp has steady light", usefulness=0.9)["id"]
        self.assertEqual(self.c.best()["id"], high)
        self.assertIsNone(self.c.best(floor=1.0))
        self.c.pursue(high, self.t)
        self.assertEqual(self.c.best()["id"], low)

    def test_it_survives_a_restart(self):
        import os, tempfile
        path = os.path.join(tempfile.mkdtemp(), "mind.db")
        m = Memory(path, clock=lambda: self.now[0])
        cid = curious_mod.Curious(m).add("which desk lamp has steady light", why="his flickers")["id"]
        m.close()
        m = Memory(path, clock=lambda: self.now[0])
        self.assertEqual(curious_mod.Curious(m).get(cid)["why"], "his flickers")
        m.close()

    def test_bad_arguments_are_refused(self):
        for bad in (self.c.add("  "), self.c.add("x", usefulness="lots"), self.c.add("x", steps="few"),
                    self.c.pursue(99, self.t), self.c.drop(99, "no"), self.c.explain(99)):
            self.assertIn("error", bad)
        self.assertEqual(self.c.get(self.c.add("y", steps=99)["id"])["cost_steps"],
                         curious_mod.MAX_STEPS)


@unittest.skipIf(np is None, "needs numpy")
class Sources(Base):
    def setUp(self):
        super().setUp()
        self.c = curious_mod.Curious(self.memory, clock=lambda: self.now[0])

    def gather(self, **kw):
        return curious_mod.gather(self.c, self.memory, self.now[0], **kw)

    def test_the_same_tool_failing_twice_becomes_a_question(self):
        one = [{"ts": BASE, "what": "web_fetch", "out": "error: timed out"}]
        self.assertEqual(self.gather(troubles=one), [])
        two = one + [{"ts": BASE, "what": "web_fetch", "out": "error: timed out again"}]
        cid = self.gather(troubles=two)[0]
        got = self.c.get(cid)
        self.assertEqual((got["source"], got["question"]),
                         ("failure", "Why does web_fetch keep failing for you?"))
        self.assertIn("timed out again", got["evidence"])
        self.assertEqual(self.gather(troubles=two), [])                   # once, not twice
        self.c.close(cid, "the site blocks robots", checked="a test")
        self.assertEqual(self.gather(troubles=two), [])                   # same evidence
        three = two + [{"ts": BASE, "what": "web_fetch", "out": "ssl certificate failure"}]
        self.assertEqual(self.c.get(self.gather(troubles=three)[0])["again_of"], cid)

    def test_looks_that_keep_disagreeing_become_a_question(self):
        for i in range(2):
            self.memory._exec(
                "INSERT INTO env_changes (view, subject, old, new, state, looks, first_ts, "
                "last_ts, confidence, source) VALUES ('seat','mug','left','right','dismissed',1,?,?,0.5,'detector')",
                (BASE - 60 * i, BASE - 60 * i))
        got = self.c.get(self.gather()[0])
        self.assertEqual(got["source"], "observation")
        self.assertIn("mug", got["question"])
        self.assertIn("2 dismissed", got["evidence"])

    def test_gaps_in_what_it_knows_become_questions(self):
        self.memory.believe("his_favourite_music", "jazz", 0.3, evidence="one remark")
        self.memory.believe("his_school", "the local high school", 0.95)
        added = self.gather(people=[{"name": "person_B", "frames": 40}],
                            gestures=[{"name": "shape_2", "seen": 5, "followed_by": ["reply"]}])
        qs = {self.c.get(i)["question"]: self.c.get(i) for i in added}
        self.assertIn("Who is person_B?", qs)
        self.assertIn("What does shape_2 mean?", qs)
        self.assertIn("Is my note right? his favourite music: jazz", qs)
        self.assertFalse(any("school" in q for q in qs))
        self.assertTrue(all(c["privacy"] == "personal" for c in qs.values()))
        self.assertEqual(qs["Who is person_B?"]["interrupt"], 0.7)         # it would ask him


@unittest.skipIf(np is None, "needs numpy")
class InTheMind(tt.Life):
    def ask(self, *more, **kw):
        m = self.start(list(more))
        cid = m.curious.add(kw.get("q", "which desk lamp has steady light"), why="his flickers",
                            usefulness=0.9, steps=3)["id"]
        return m, cid

    def test_with_time_on_its_hands_it_picks_a_question_and_finds_out(self):
        """Phase 5 acceptance: it selects a safe, bounded research task by itself, and
        ends with a concrete result."""
        m, cid = self.ask(
            _calls(("wonder", {"pursue": 1}), WAIT),
            _calls(("task", {"id": 1, "checkpoint": "two reviews read; next: prices"}), WAIT),
            _calls(("wonder", {"done": 1, "outcome": "the middle one: steady light, 30 dollars", "checked": "a test"}), WAIT))
        self.assertEqual(m.tick(), "thought")
        first = self.last()
        self.assertIn('curious', first)
        self.assertIn("Questions you could look into", first)
        self.assertIn(f"[{cid}] which desk lamp has steady light (score", first)
        self.assertIn("`wonder` pursue: id starts it as a bounded task", first)
        self.assertEqual(m.curious.get(cid)["state"], "pursuing")
        for _ in range(2):
            self.now[0] += tasks_mod.STEP_GAP_S + 1
            self.assertEqual(m.tick(), "thought")
        self.assertIn("Your task now: [1] Find out: which desk lamp has steady light", self.last())
        got = m.curious.get(cid)
        self.assertEqual((got["state"], got["outcome"]),
                         ("answered", "the middle one: steady light, 30 dollars [checked: a test]"))
        self.assertEqual(m.tasks.get(1)["state"], "done")
        found = "\n".join(m.curious.words())
        self.assertIn("What you found out lately", found)
        self.assertIn("answered: the middle one", found)
        self.assertFalse(m.curious.add("which desk lamp has steady light")["added"])
        # Its cost: the thought that chose it (1 call) and its two steps (1 each); the
        # step that closed it is counted once, through its task.
        self.assertEqual(m.curious.get(cid)["calls_used"], 3)

    def test_a_question_answered_in_the_thought_that_was_offered_it_is_charged_that_thought(self):
        """Seen live 2026-11-13: V answered at once (no task), and its cost read 0."""
        m, cid = self.ask(_calls(("wonder", {"explain": 1})),
                          _calls(("wonder", {"done": 1, "outcome": "639, added up by hand", "checked": "a test"}), WAIT))
        self.assertEqual(m.tick(), "thought")
        got = m.curious.get(cid)
        self.assertEqual((got["state"], got["task"], got["calls_used"]), ("answered", None, 2))
        self.assertEqual(m.curious.explain(cid)["spent"], "0 of ~3 steps, 2 model calls")
        self.assertEqual(m.tasks.open(), [])

    def test_marking_its_task_done_after_the_question_closed_it_is_not_an_error(self):
        """Seen live 2026-11-13: `wonder` done, then `task` done on the same task."""
        m, cid = self.ask()
        tid = m.curious.pursue(cid, m.tasks)["task"]
        m.tools.run("wonder", {"done": cid, "outcome": "590", "checked": "a test"})
        out = json.loads(m.tools.run("task", {"done": tid, "checkpoint": "590"}))
        self.assertNotIn("error", out)
        self.assertTrue(out["done"])
        self.assertIn("error", json.loads(m.tools.run("task", {"done": 99})))

    def test_a_kept_focus_on_a_task_that_is_gone_is_dropped(self):
        """Seen live 2026-11-13: the focus kept from a test task removed on 11-11 sent V
        checkpointing a task that no longer existed."""
        m = self.start([_calls(WAIT)])
        m.memory.put("focus", {"kind": "own", "what": "your own time", "since": self.now[0] - 60,
                               "before": {"kind": "task", "what": "your task [9] a test task",
                                          "since": self.now[0] - 9000, "task": 9}})
        self.assertEqual(m.tick(), "thought")
        self.assertNotIn("your task [9]", self.last())
        self.assertNotIn("before", m.memory.get("focus"))

    def test_a_kept_focus_on_a_paused_task_stays(self):
        m = self.start([_calls(WAIT)])
        tid = m.tasks.add("compare desk lamps")["id"]
        m.tasks.pause(tid, "until he's back")
        m.memory.put("focus", {"kind": "own", "what": "your own time", "since": self.now[0] - 60,
                               "before": {"kind": "task", "what": f"your task [{tid}] compare desk lamps",
                                          "since": self.now[0] - 900, "task": tid}})
        m.tick()
        self.assertIn(f"Before that: your task [{tid}] compare desk lamps", self.last())

    def test_a_question_that_closes_gets_one_thought_to_look_back(self):
        """Event-triggered reflection (5.3): its task stopped itself; V is woken once
        with what it got to and why, and keeps a lesson from it."""
        m, cid = self.ask(
            _calls(("wonder", {"pursue": 1}), WAIT),
            _calls(("task", {"id": 1, "checkpoint": "one review read; next: prices"}), WAIT),
            _calls(("task", {"id": 1, "checkpoint": "prices for two; next: a third"}), WAIT),
            _calls(("task", {"id": 1, "checkpoint": "prices for three; next: compare"}), WAIT),
            _calls(("lesson", {"text": "lamp reviews rarely state flicker: look for PWM figures"}), WAIT))
        m.models.copy.should_skip = lambda f: True
        for _ in range(4):                                   # the wake, then 3 steps
            self.assertEqual(m.tick(), "thought")
            self.now[0] += tasks_mod.STEP_GAP_S + 1
        self.assertEqual(m.tasks.get(1)["state"], "stopped")
        self.assertEqual(m.tick(), "thought")                # the look back
        self.assertEqual(m.curious.get(cid)["state"], "stopped")
        self.assertIn("question_closed", self.last())
        self.assertIn("prices for three; next: compare", self.last())
        self.assertIn("A question of yours just closed", self.last())
        self.assertIn("`project` start (question: its id)", self.last())
        self.assertIn("lamp reviews rarely state flicker", m.memory.lessons()[0])
        self.assertIsNone(m.tick())                          # once, not again

    def test_the_nightly_review_sees_what_its_questions_found(self):
        m = self.start()
        a = m.curious.add("which desk lamp has steady light")["id"]
        m.curious.close(a, "the middle one, 30 dollars", checked="a test")
        b = m.curious.add("what is the hum near the window")["id"]
        m.curious.close(b, "too faint to place", found=False)
        m.curious.add("why does the mug keep moving")
        text = mind_mod.reflect_mod.day_summary(m.memory, self.now[0])
        self.assertIn("Questions you looked into today:", text)
        self.assertIn("-> answered: the middle one, 30 dollars", text)
        self.assertIn("-> no answer found: too faint to place", text)
        self.assertIn("Questions still open: 1.", text)
        self.assertIn("counts as evidence too", mind_mod.reflect_mod.PROMPT)

    def test_it_may_leave_the_question(self):
        m, cid = self.ask(_calls(WAIT))
        self.assertEqual(m.tick(), "thought")
        self.assertEqual(m.curious.get(cid)["state"], "open")
        self.assertEqual(m.tasks.open(), [])

    def test_curious_wakes_are_bounded(self):
        m, cid = self.ask()
        self.assertEqual(m.tick(), "thought")
        m.next_think = self.now[0] + 10 * DAY                    # no check-ins in this test
        self.now[0] += 60
        self.assertIsNone(m.tick())                              # not within the gap
        woke = 1
        for _ in range(10):
            self.now[0] += mind_mod.CURIOUS_GAP_S + 1
            m.next_think = self.now[0] + 10 * DAY
            woke += m.tick() == "thought"
        today = mind_mod.time.strftime("%Y-%m-%d", mind_mod.time.localtime(self.now[0]))
        first = mind_mod.time.strftime("%Y-%m-%d", mind_mod.time.localtime(BASE))
        if today == first:
            self.assertEqual(woke, mind_mod.CURIOUS_DAILY)
        self.assertLessEqual(woke, 2 * mind_mod.CURIOUS_DAILY)

    def test_no_curious_wake_while_busy_short_or_with_only_risky_questions(self):
        m = self.start()
        m.curious.add("email the shop about the lamp", usefulness=1.0)
        m.curious.add("what is the hum near the window", usefulness=0.0, steps=12)  # under the floor
        m.next_think = self.now[0] + DAY
        self.assertIsNone(m.tick())
        cid = m.curious.add("which desk lamp has steady light", usefulness=0.9)["id"]
        self.body.state_now.update(thinking={"thoughts_left": 5})          # thinking is short
        self.assertIsNone(m.tick())
        self.body.state_now.update(thinking={"thoughts_left": 100})
        m.tasks.add("something else of its own")                           # busy with a task
        m.tasks.get(1)["next_at"] and m.tasks._set(1, next_at=self.now[0] + DAY)
        self.assertIsNone(m.tick())
        self.assertEqual(m.pending, [])
        self.assertEqual(m.curious.get(cid)["state"], "open")

    def test_the_copy_cannot_skip_a_curious_wake(self):
        m, _ = self.ask(_calls(WAIT))
        m.models.copy.should_skip = lambda f: True
        self.assertEqual(m.tick(), "thought")

    def test_failures_it_had_become_questions_in_its_own_time(self):
        m = self.start([_calls(WAIT)])
        m.memory.put("troubles", [{"ts": self.now[0], "what": "web_search", "args": "{}",
                                   "out": "error: quota"}] * 2)
        m.tick()
        qs = [c["question"] for c in m.curious.open()]
        self.assertIn("Why does web_search keep failing for you?", qs)

    def test_the_tool_keeps_closes_and_explains(self):
        m = self.start()
        run = m.tools.run
        got = json.loads(run("wonder", {"question": "what is the hum near the window",
                                        "why": "it is new", "evidence": "heard twice"}))
        self.assertTrue(got["added"])
        why = json.loads(run("wonder", {"explain": got["id"]}))
        self.assertEqual(why["evidence"], "heard twice")
        json.loads(run("wonder", {"pursue": got["id"]}))
        out = json.loads(run("wonder", {"done": got["id"], "outcome": "couldn't place it",
                                        "found": False}))
        self.assertTrue(out["unanswered"])
        self.assertEqual(m.tasks.get(1)["state"], "done")
        self.assertIn("wonder", mind_mod.tools_mod.CORE_NAMES)
        self.assertNotIn("wonder", mind_mod.tools_mod.TALK_NAMES)

    def test_when_he_asks_it_can_say_why_it_is_doing_its_task(self):
        m, cid = self.ask(_calls(("wonder", {"pursue": 1}), WAIT),
                          _calls(("say", {"text": "Looking into lamps."})))
        m.tick()
        self.body.state_now.update(here=True)
        self.says("what are you up to?")
        self.assertEqual(m.tick(), "thought")
        user = self.last()
        line = next(b for b in user.split("\n\n") if b.startswith("You're partway"))
        self.assertIn(f"why: your question [{cid}]", line)
        self.assertLessEqual(len(line), mind_mod.TALK_LINE)
        self.assertNotIn("Questions you could look into", user)

    def test_why_is_only_in_a_reply_when_he_asks_what_it_is_doing(self):
        m, cid = self.ask(_calls(("wonder", {"pursue": 1}), WAIT),
                          _calls(("say", {"text": "Hi."})))
        m.tick()
        self.body.state_now.update(here=True)
        self.says("hello there")
        m.tick()
        line = next(b for b in self.last().split("\n\n") if b.startswith("You're partway"))
        self.assertNotIn("why:", line)
        for asks in ("what are you doing?", "why are you doing that", "what's your task"):
            self.assertTrue(mind_mod.ASKS_DOING.search(asks), asks)


@unittest.skipIf(np is None, "needs numpy")
class FitsTheReply(Base):
    def test_a_reply_during_a_curious_task_with_saved_things_is_under_the_guard(self):
        from tests.test_mind import SmallerThoughts
        helper = SmallerThoughts("populate")
        helper.memory, helper.now = self.memory, self.now
        helper.populate()
        m = self.mind([_calls(("wait", {"minutes": 5}))])
        m.seen_bus = True
        self.body.state_now.update(thinking={"thoughts_left": 40})
        for i in range(curious_mod.MAX_OPEN):
            m.curious.add(f"long question {i} about lamps and shops and prices " * 6, why="w " * 90)
        m.curious.pursue(1, m.tasks)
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
        self.assertIn("why: your question [1]", user)
        self.assertNotIn("long question 2", user)
        size = (len(msgs[0]["content"]) + len(user) + len(json.dumps(tools))) // 4
        self.assertLess(size, 2250)


if __name__ == "__main__":
    unittest.main()

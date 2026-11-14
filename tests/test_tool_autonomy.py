"""Phase 6.1 (2026-11-14): work on a task in an ordinary thought is one of its steps,
with a step's bounds; an answer is called found only with how it was checked; a project
is done only with its test passing, or with why it can't be tested."""
import json
import unittest

import tests.test_tasks as tt
from tests.test_mind import _calls, mind_mod, np, tasks_mod

WAIT = ("wait", {"minutes": 600})
Q = "How many primes below 10,000 have a digit sum that is itself prime?"


@unittest.skipIf(np is None, "needs numpy")
class WorkOutsideAStep(tt.Life):
    def arrived(self):
        self.seq += 1
        self.body.events_out.append({"seq": self.seq, "ts": self.now[0], "kind": "arrived",
                                     "detail": {}})

    def later(self, m, tid):
        """Its own step isn't due yet: what woke the next thought is something else."""
        m.tasks._set(tid, next_at=self.now[0] + 3600)

    def test_live_run_2_replayed_the_work_counts_as_a_step_of_its_task(self):
        """Seen live 2026-11-13: pursued in the curious wake, worked out and closed in a
        thought woken by `arrived`; the task had 0 steps and `task` done failed."""
        m = self.start([
            _calls(("wonder", {"pursue": 1}), WAIT),
            _calls(("recall", {"query": "primes"})),
            _calls(("wonder", {"done": 1, "outcome": "590", "checked": "code output; 14 below 100 by hand"}),
                   ("task", {"done": 1, "result": "590"}), WAIT)])
        cid = m.curious.add(Q, usefulness=0.9, steps=3)["id"]
        self.assertEqual(m.tick(), "thought")                         # the curious wake: 1 call
        tid = m.curious.get(cid)["task"]
        self.later(m, tid)
        self.now[0] += 12
        self.arrived()
        self.assertEqual(m.tick(), "thought")                         # the work: 2 calls
        t = m.tasks.get(tid)
        self.assertEqual((t["state"], t["steps"], t["calls"]), ("done", 1, 2))
        q = m.curious.get(cid)
        self.assertEqual((q["state"], q["steps_used"], q["calls_used"]), ("answered", 1, 3))
        self.assertIn("[checked: code output; 14 below 100 by hand]", q["outcome"])
        tool_out = " ".join(str(x.get("content")) for msgs in self.body.seen for x in msgs
                            if x.get("role") == "tool")
        self.assertNotIn("no open task", tool_out)

    def test_it_counts_toward_the_task_and_daily_limits(self):
        m = self.start([_calls(("task", {"id": 1, "checkpoint": "half done; next: the rest"}), WAIT)])
        tid = m.tasks.add("count the primes", max_steps=1)["id"]
        self.later(m, tid)
        before = m.tasks.steps_left_today()
        self.arrived()
        self.assertEqual(m.tick(), "thought")
        t = m.tasks.get(tid)
        self.assertEqual((t["state"], t["steps"]), ("stopped", 1))
        self.assertIn("1-step limit", t["ended_why"])
        self.assertEqual(m.tasks.steps_left_today(), before - 1)

    def test_from_its_first_task_call_a_thought_has_a_steps_bound(self):
        work = [_calls(("task", {"id": 1, "checkpoint": "started"}))] + \
               [_calls(("recall", {"query": f"more {i}"})) for i in range(30)]
        m = self.start(work)
        tid = m.tasks.add("count the primes", max_steps=8)["id"]
        self.later(m, tid)
        self.arrived()
        n = len(self.body.seen)
        self.assertEqual(m.tick(), "thought")
        self.assertEqual(len(self.body.seen) - n, mind_mod.STEP_CALLS)
        last = self.body.seen[-1]
        self.assertIn(mind_mod.WRAP_UP, [x.get("content") for x in last])
        self.assertEqual(m.tasks.get(tid)["calls"], mind_mod.STEP_CALLS)

    def test_a_thought_that_does_not_touch_a_task_keeps_a_thoughts_bound(self):
        m = self.start([_calls(("recall", {"query": f"x {i}"})) for i in range(15)] + [_calls(WAIT)])
        tid = m.tasks.add("count the primes")["id"]
        self.later(m, tid)
        self.arrived()
        n = len(self.body.seen)
        m.tick()
        self.assertEqual(len(self.body.seen) - n, 16)
        self.assertEqual(m.tasks.get(tid)["steps"], 0)

    def test_its_own_step_is_counted_once(self):
        m = self.start([_calls(("task", {"id": 1, "checkpoint": "half; next: rest"}), WAIT)])
        tid = m.tasks.add("count the primes")["id"]
        self.now[0] += tasks_mod.STEP_GAP_S + 1
        m.tick()
        self.assertEqual(m.tasks.get(tid)["steps"], 1)

    def test_the_task_list_says_work_now_counts(self):
        m = self.start([_calls(WAIT)])
        tid = m.tasks.add("count the primes")["id"]
        self.later(m, tid)
        self.arrived()
        m.tick()
        self.assertIn("if you work on one now, `task` checkpoint it: this thought then counts "
                      "as one of its steps", self.last())


@unittest.skipIf(np is None, "needs numpy")
class Checked(tt.Life):
    def test_an_answer_needs_how_it_was_checked(self):
        m = self.start()
        run = m.tools.run
        cid = m.curious.add(Q)["id"]
        out = json.loads(run("wonder", {"done": cid, "outcome": "590"}))
        self.assertIn("how did you check it", out["error"])
        self.assertEqual(m.curious.get(cid)["state"], "open")
        out = json.loads(run("wonder", {"done": cid, "outcome": "590", "checked": "a passing test"}))
        self.assertTrue(out["answered"])
        nothing = m.curious.add("what is the hum near the window")["id"]
        self.assertTrue(json.loads(run("wonder", {"done": nothing, "outcome": "too faint",
                                                  "found": False}))["unanswered"])
        text = mind_mod.reflect_mod.day_summary(m.memory, self.now[0])
        self.assertIn("590 [checked: a passing test]", text)

    def test_a_project_is_done_only_with_its_test_passing_or_why_not(self):
        m = self.start()
        run = m.tools.run
        run("project", {"action": "start", "name": "primes", "title": "prime digit sums"})
        out = json.loads(run("project", {"action": "done", "project": "primes", "result": "590"}))
        self.assertIn("never evaluated", out["error"])
        run("project", {"action": "write", "project": "primes", "path": "tool.py",
                        "text": "def count():\n    return 590\n"})
        run("project", {"action": "write", "project": "primes", "path": "test_tool.py",
                        "text": "import unittest\nfrom tool import count\nclass T(unittest.TestCase):\n"
                                "    def test_it(self):\n        self.assertEqual(count(), 591)\n"})
        run("project", {"action": "evaluate", "project": "primes"})
        out = json.loads(run("project", {"action": "done", "project": "primes", "result": "590"}))
        self.assertIn("last: failed", out["error"])
        run("project", {"action": "write", "project": "primes", "path": "test_tool.py",
                        "text": "import unittest\nfrom tool import count\nclass T(unittest.TestCase):\n"
                                "    def test_it(self):\n        self.assertEqual(count(), 590)\n"})
        self.assertTrue(json.loads(run("project", {"action": "evaluate", "project": "primes"}))["passed"])
        out = json.loads(run("project", {"action": "done", "project": "primes", "result": "590"}))
        self.assertTrue(out["done"])
        self.assertEqual(m.projects.get("primes")["ended_why"], "finished, its test passed")


if __name__ == "__main__":
    unittest.main()

"""Phase 3 (2026-11-11): V's runtime states (idle, active, conversation, degraded,
paused), what each allows, and a pause that loses nothing."""
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout

from tests.test_mind import BASE, HOME, Base, Memory, _calls, mind_mod, np, runtime_mod

OK = {"here": True, "thinking": {"thoughts_left": 100}}


@unittest.skipIf(np is None, "needs numpy")
class States(Base):
    def setUp(self):
        super().setUp()
        self.ram = [8.0]
        self.rt = runtime_mod.Runtime(self.memory, clock=lambda: self.now[0],
                                      free_ram=lambda: self.ram[0])

    def state(self, st=OK, interaction="present", **kw):
        return self.rt.assess(st, interaction, **kw)

    def test_each_state_and_which_wins(self):
        self.assertEqual(self.state()["state"], "idle")
        self.assertEqual(self.state(working="task [1] compare lamps")["state"], "active")
        self.assertEqual(self.state(interaction="talking", working="x")["state"], "conversation")
        self.assertEqual(self.state(interaction="talking", models_out_s=60)["state"], "degraded")
        self.assertEqual(self.state(dict(OK, stopped_for_s=300), "talking",
                                    models_out_s=60)["state"], "paused")
        self.rt.pause("homework")
        got = self.state()
        self.assertEqual((got["state"], got["why"]), ("paused", "paused: homework"))
        self.rt.resume()
        self.assertEqual(self.state()["state"], "idle")

    def test_what_makes_it_degraded(self):
        self.assertIn("isn't answering", self.state(body_ok=False)["why"])
        self.assertIn("models are out", self.state(models_out_s=90)["why"])
        low = dict(OK, thinking={"thoughts_left": runtime_mod.TASK_RESERVE})
        self.assertIn("nearly out", self.state(low)["why"])
        self.ram[0] = 0.4
        self.assertIn("memory is tight", self.state()["why"])
        self.ram[0] = None                                  # can't be told: not a limit
        self.assertEqual(self.state()["state"], "idle")

    def test_an_arm_problem_is_degraded_but_does_not_stop_thinking_work(self):
        got = self.state(dict(OK, arm="no answer on COM5"))
        self.assertEqual(got["state"], "degraded")
        self.assertTrue(self.rt.may("task", got)[0])

    def test_background_work_yields_to_him_to_shortages_and_to_the_arm(self):
        may = lambda **kw: self.rt.may("task", self.state(**kw))
        self.assertEqual(may(), (True, None))
        self.assertEqual(may(working="a job")[0], True)
        self.assertIn("talking", may(interaction="talking")[1])
        self.assertIn("models", may(models_out_s=30)[1])
        self.assertIn("thinking", may(st=dict(OK, thinking={"thoughts_left": 3}))[1])
        self.assertIn("arm is moving", may(st=dict(OK, moving=True))[1])
        self.ram[0] = 0.5
        self.assertIn("memory", may()[1])

    def test_paused_lets_through_only_his_words_and_what_is_urgent(self):
        paused = self.state(dict(OK, stopped_for_s=120))
        for work in ("reply", "urgent", "housekeeping"):
            self.assertTrue(self.rt.may(work, paused)[0], work)
        for work in ("event", "checkin", "task"):
            self.assertEqual(self.rt.may(work, paused), (False, "he pressed stop"), work)
        idle = self.state()
        self.assertTrue(all(self.rt.may(w, idle)[0] for w in ("event", "checkin", "task", "reply")))

    def test_a_change_of_state_is_kept_with_when_and_why(self):
        self.state()
        self.now[0] = BASE + 600
        self.assertEqual(self.state()["since"], BASE)        # unchanged: since stays
        self.state(interaction="talking")
        self.now[0] = BASE + 700
        self.state()
        log = self.memory.get("runtime_log")
        self.assertEqual([(r["from"], r["to"]) for r in log],
                         [(None, "idle"), ("idle", "conversation"), ("conversation", "idle")])
        self.assertEqual(self.memory.get("runtime")["since"], BASE + 700)
        self.assertIn("idle for 5 min", runtime_mod.Runtime.words(self.state(), BASE + 1000))


@unittest.skipIf(np is None, "needs numpy")
class InTheMind(Base):
    def test_a_stop_holds_its_check_in_and_small_events_and_nothing_is_lost(self):
        m = self.mind([_calls(("wait", {"minutes": 1}))] * 3)
        m.tick()
        m.plans.add("remind him about the history test", at=mind_mod.time.strftime(
            "%Y-%m-%d %H:%M", mind_mod.time.localtime(BASE + 120)))
        m.deferred.add("the bike shop has his part in stock")
        self.body.state_now.update(stopped_for_s=600)
        self.now[0] = BASE + 300                             # check-in and plan both due
        m.pending.append({"kind": "arrived", "ts": self.now[0], "detail": {}})
        self.assertIsNone(m.tick())
        self.assertEqual(m.status["state"], "paused")
        self.assertEqual(len(self.body.seen), 1)             # no thought while paused
        self.assertEqual(len(m.plans.words()), 1)            # the plan is still on its list
        self.assertEqual(len(m.deferred.waiting()), 1)
        self.body.state_now.update(stopped_for_s=0)          # the hold ends
        self.now[0] = BASE + 320
        self.assertEqual(m.tick(), "thought")
        user = self.body.seen[-1][1]["content"]
        self.assertIn("arrived", user)
        self.assertIn("remind him about the history test", user)

    def test_his_words_reach_it_while_paused(self):
        m = self.mind([_calls(("wait", {"minutes": 600})), _calls(("say", {"text": "Yes?"}))])
        m.tick()
        m.runtime.pause("he asked")
        self.body.events_out.append({"seq": 1, "ts": BASE + 5, "kind": "reply",
                                     "detail": {"text": "V, you there?"}})
        m.seen_bus = True
        self.now[0] = BASE + 6
        self.assertEqual(m.tick(), "thought")
        self.assertEqual(self.body.said, ["Yes?"])

    def test_the_stop_itself_is_still_thought_about(self):
        m = self.mind([_calls(("wait", {"minutes": 600}))] * 2)
        m.tick()
        self.body.state_now.update(stopped_for_s=600)
        m.pending.append({"kind": "stopped", "ts": BASE, "detail": {}})
        self.assertEqual(m.tick(), "thought")

    def test_its_own_time_says_what_state_it_is_in_and_why(self):
        m = self.mind([_calls(("wait", {"minutes": 600}))])
        self.body.state_now.update(thinking={"thoughts_left": 4})
        m.tick()
        user = self.body.seen[0][1]["content"]
        self.assertIn("Your state: degraded (thinking is nearly out for today", user)
        self.assertIn("you still answer him", user)

    def test_a_body_that_stops_answering_is_degraded_not_a_crash(self):
        m = self.mind([_calls(("wait", {"minutes": 600}))])
        m.tick()

        def down():
            raise mind_mod.BodyError("no answer")
        self.body.state = down
        self.assertEqual(m.tick(), "body")
        self.assertEqual(m.status["state"], "degraded")


@unittest.skipIf(np is None, "needs numpy")
class FromOutside(unittest.TestCase):
    """He can look at it, pause it and resume it without erasing anything."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        shutil.copy(HOME / "prompt.md", self.dir)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def run_cli(self, *args):
        out = io.StringIO()
        import sys
        sys.path.insert(0, str(HOME))
        saved = sys.modules.pop("memory", None)
        try:
            with redirect_stdout(out):
                code = runtime_mod.main(["--home", self.dir, *args])
        finally:
            sys.path.remove(str(HOME))
            sys.modules.pop("memory", None)
            if saved is not None:
                sys.modules["memory"] = saved
        return code, out.getvalue()

    def test_pause_status_and_resume_keep_its_state(self):
        m = Memory(os.path.join(self.dir, "mind.db"))
        m.put("focus", {"kind": "own", "what": "your own time", "since": BASE})
        m._exec("INSERT INTO deferred (ts, text, importance, state) VALUES (?,?,?,?)",
                (BASE, "the bike shop has his part", 0.5, "waiting"))
        m.believe("his_bike", "needs a new chain", 0.8, "he said")
        m.close()
        code, out = self.run_cli("pause", "exam", "week")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["paused"]["why"], "exam week")
        code, out = self.run_cli("status")
        got = json.loads(out)
        self.assertEqual(got["deferred"], [[1, "waiting", "the bike shop has his part"]])
        self.assertEqual(got["focus"]["what"], "your own time")
        code, out = self.run_cli("resume")
        self.assertIsNone(json.loads(out)["paused"])
        m = Memory(os.path.join(self.dir, "mind.db"))
        self.assertEqual(len(m.beliefs()), 1)
        self.assertEqual(m.get("focus")["kind"], "own")
        m.close()
        self.assertEqual(self.run_cli("explode")[0], 2)


if __name__ == "__main__":
    unittest.main()

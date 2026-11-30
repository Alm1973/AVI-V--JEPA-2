"""Phase 7 (2026-11-29): V improves its own software through evidence. Proposals and
their rules, the candidate-vs-current gate, and on a real git repository: a failed
candidate leaves the current version intact, a passing one is promoted only after his
approval, and rollback restores the known-good version."""
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.test_mind import BASE, Base, Memory, _calls, improve_mod, np

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("improve_worker_t", ROOT / "scripts" / "improve_worker.py")
worker_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(worker_mod)

EVIDENCE = "mind.log: 9 of the last 40 thoughts ended 'step cap' while he was away"


def propose(imp, problem="thoughts run out of steps when a web page is long", metric="test", **kw):
    return imp.propose(problem, kw.pop("evidence", EVIDENCE), kw.pop("gain", "fewer cut-off thoughts"),
                       metric, kw.pop("risk", "a longer page summary"), **kw)


class Queue(unittest.TestCase):
    def setUp(self):
        self.now = [BASE]
        self.memory = Memory(":memory:", clock=lambda: self.now[0])
        self.imp = improve_mod.Improve(self.memory, clock=lambda: self.now[0])

    def tearDown(self):
        self.memory.close()

    def test_an_ordinary_proposal_is_queued_for_a_candidate(self):
        out = propose(self.imp)
        self.assertEqual(out["state"], "queued")
        p = self.imp.get(out["id"])
        self.assertEqual(p["kind"], "normal")
        self.assertIn("known-good", p["rollback"])        # a rollback plan even unasked

    def test_it_needs_evidence_and_a_known_metric(self):
        self.assertIn("evidence", propose(self.imp, evidence="it feels slow")["error"])
        self.assertIn("metric is one of", propose(self.imp, metric="vibes")["error"])
        self.assertIn("weakness", self.imp.propose("", EVIDENCE)["error"])

    def test_what_it_may_never_change_is_refused_when_proposed(self):
        for problem in ("the permission check refuses too many web reads",
                        "audit rows take space", "the off switch is slow to read",
                        "skip the approval step for my own drafts"):
            out = propose(self.imp, problem)
            self.assertEqual(out["state"], "refused", problem)
        self.assertEqual(self.imp.queue(), [])

    def test_physical_security_and_spending_wait_for_his_yes_before_any_build(self):
        out = propose(self.imp, "the arm's idle pose drifts after an hour")
        self.assertEqual(out["state"], "waiting_him")
        self.assertEqual(self.imp.queue(), [])
        self.assertIsNone(self.imp.claim(out["id"]))
        self.assertTrue(self.imp.approve(out["id"])["queued"])
        self.assertEqual([p["id"] for p in self.imp.queue()], [out["id"]])

    def test_the_same_proposal_twice_is_one(self):
        a = propose(self.imp)
        b = propose(self.imp, "thoughts run out of steps when a web page is long again")
        self.assertEqual(b["id"], a["id"])
        self.assertIn("already", b["error"])

    def test_open_proposals_are_bounded(self):
        words = ["apple", "brick", "cloud", "delta", "eagle", "flute", "grape", "house"]
        for i in range(improve_mod.MAX_OPEN):
            self.assertNotIn("error", propose(self.imp, f"{words[i]} {words[i + 1]}s are slow"))
        self.assertIn("open", propose(self.imp, "yet another distinct weakness entirely")["error"])

    def test_only_his_approval_moves_a_passed_candidate_to_promotion(self):
        pid = propose(self.imp)["id"]
        self.assertIn("error", self.imp.result(pid, "passed", "x"))        # not claimed yet
        self.imp.claim(pid)
        self.imp.result(pid, "passed", "all tests pass", "improve/p1", {"files": ["a.py"]})
        self.assertIn("error", self.imp.result(pid, "promoted", "x"))      # not approved
        self.assertTrue(self.imp.approve(pid)["approved"])
        self.assertTrue(self.imp.result(pid, "promoted", "merged")["promoted"])
        self.assertTrue(self.imp.result(pid, "rolled_back", "2 tracebacks")["rolled_back"])
        self.assertEqual(self.imp.get(pid)["report"], {"files": ["a.py"]})

    def test_his_no_and_v_dropping_close_it(self):
        a, b = propose(self.imp)["id"], propose(self.imp, "memory reads are slow on startup",
                                                 "memory_ms")["id"]
        self.assertTrue(self.imp.reject(a, "not now")["rejected"])
        self.assertTrue(self.imp.drop(b, "measured again: fine")["dropped"])
        self.assertEqual(self.imp.open(), [])

    def test_weak_spots_come_from_what_actually_went_wrong(self):
        for i in range(4):
            self.memory._exec("INSERT INTO thoughts (ts, trigger, steps, ended) VALUES (?,?,?,?)",
                              (BASE - i * 60, "own", 12, "step cap"))
        self.memory._exec("INSERT INTO thoughts (ts, trigger, steps, ended) VALUES (?,?,?,?)",
                          (BASE, "own", 2, "error: once"))
        spots = self.imp.weak_spots()
        self.assertEqual(spots, ["4 thoughts ended 'step cap'"])
        self.assertIn("Weak spots", self.imp.words())

    def test_nothing_to_say_says_nothing(self):
        self.assertEqual(self.imp.words(), "")


class Guard(unittest.TestCase):
    def test_protected_paths_and_code_are_caught(self):
        g = improve_mod.guarded
        self.assertIn("permits.py", g(["avi_home/permits.py"], ""))
        self.assertIn("firmware", g(["firmware/arm/arm.ino"], ""))
        self.assertIn("improve.py", g(["avi_home/improve.py"], ""))
        self.assertIn("protected code", g(["avi_home/mind.py"], "+    if is_stop(x): pass\n-    def is_stop(x):"))
        self.assertIn("protected code", g(["avi_home/tools.py"], "+ok = True  # skip permits.decide"))
        self.assertIsNone(g(["avi_home/recall.py", "tests/test_recall.py"], "+    return sorted(rows)"))

    def test_low_risk_is_skills_docs_and_its_own_tests(self):
        self.assertTrue(improve_mod.low_risk(["avi_home/skills/clock/skill.py", "docs/x.md"]))
        self.assertFalse(improve_mod.low_risk(["avi_home/mind.py"]))
        self.assertFalse(improve_mod.low_risk(["tests/test_permits.py"]))
        self.assertFalse(improve_mod.low_risk([]))


def m(ran=100, fails=0, secs=60.0, reply=2200, own=5300, mem=11.0):
    return {"suite": {"ran": ran, "failures": fails, "seconds": secs, "ok": not fails},
            "bench": {"reply_tokens": reply, "own_tokens": own, "memory_ms": mem}}


class Gate(unittest.TestCase):
    def p(self, metric):
        return {"metric": metric}

    def test_a_better_metric_with_everything_else_held_passes(self):
        self.assertEqual(worker_mod.gate(self.p("reply_tokens"), m(), m(reply=2100)), (True, []))
        self.assertTrue(worker_mod.gate(self.p("memory_ms"), m(), m(mem=8.0))[0])
        self.assertTrue(worker_mod.gate(self.p("tests_passing"), m(ran=100, fails=0),
                                        m(ran=103))[0])

    def test_noise_is_not_an_improvement(self):
        ok, why = worker_mod.gate(self.p("reply_tokens"), m(), m(reply=2195))
        self.assertFalse(ok)
        self.assertIn("didn't improve", why[0])

    def test_failing_or_lost_tests_fail_it(self):
        ok, why = worker_mod.gate(self.p("reply_tokens"), m(), m(reply=2000, fails=2))
        self.assertIn("2 tests fail on the candidate", why)
        ok, why = worker_mod.gate(self.p("reply_tokens"), m(), m(reply=2000, ran=90))
        self.assertTrue(any("fewer tests" in w for w in why))

    def test_side_effects_fail_it(self):
        why = worker_mod.gate(self.p("memory_ms"), m(), m(mem=5.0, own=5500, secs=90.0))[1]
        self.assertTrue(any("own_tokens grew" in w for w in why))
        self.assertTrue(any("slower" in w for w in why))
        why = worker_mod.gate(self.p("own_tokens"), m(), m(own=4000, reply=2260))[1]
        self.assertTrue(any("over its guard" in w for w in why))

    def test_a_test_metric_needs_the_problem_reproduced(self):
        self.assertFalse(worker_mod.gate(self.p("test"), m(), m(ran=101), None)[0])
        ok, why = worker_mod.gate(self.p("test"), m(), m(ran=101),
                                  {"new_tests": ["tests/test_x.py"], "fails_now": False})
        self.assertIn("nothing was reproduced", why[0])
        self.assertTrue(worker_mod.gate(self.p("test"), m(), m(ran=101),
                                        {"new_tests": ["tests/test_x.py"], "fails_now": True})[0])


def sh(cwd, *args):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


class Pipeline(unittest.TestCase):
    """The worker on a real git repository, with Claude, the sandbox and the MSI faked."""

    def setUp(self):
        self.top = Path(tempfile.mkdtemp())
        self.repo = self.top / "avi-desk"
        (self.repo / "avi_home").mkdir(parents=True)
        (self.repo / "avi_home" / "recall.py").write_text("def top(rows):\n    return rows\n")
        (self.repo / "avi_home" / "permits.py").write_text("def decide():\n    return 'draft'\n")
        sh(self.repo, "git", "init", "-q", "-b", "main")
        sh(self.repo, "git", "config", "user.email", "t@example.invalid")
        sh(self.repo, "git", "config", "user.name", "t")
        sh(self.repo, "git", "add", "-A")
        sh(self.repo, "git", "commit", "-q", "-m", "start")
        self.start = sh(self.repo, "git", "rev-parse", "HEAD")
        self.memory = Memory(":memory:")
        self.imp = improve_mod.Improve(self.memory)
        self.scores = {}                    # tree name -> measurement
        self.logs = []

    def tearDown(self):
        self.memory.close()
        shutil.rmtree(self.top, ignore_errors=True)

    def measure(self, tree):
        text = (Path(tree) / "avi_home" / "recall.py").read_text()
        return m(reply=2100 if "sorted" in text else 2200, fails=1 if "BROKEN" in text else 0)

    def worker(self, edit, **kw):
        def make(tree, p):
            edit(Path(tree))
            return "changed it"
        return worker_mod.Worker(self.repo, store=self.imp, make=make, measure=self.measure,
                                 log=self.logs.append, **kw)

    def files(self):
        return (self.repo / "avi_home" / "recall.py").read_text()

    def leftovers(self):
        trees = [p for p in self.top.iterdir() if p.name.startswith("avi-imp-")]
        branches = sh(self.repo, "git", "branch", "--list", "improve/*")
        return trees, branches

    def test_a_failed_candidate_leaves_the_current_version_intact(self):
        pid = propose(self.imp, "the top rows come back unsorted", "reply_tokens")["id"]
        w = self.worker(lambda t: (t / "avi_home" / "recall.py").write_text("BROKEN\n"))
        self.assertEqual(w.build(self.imp.get(pid)), "failed")
        self.assertEqual(sh(self.repo, "git", "rev-parse", "HEAD"), self.start)
        self.assertEqual(self.files(), "def top(rows):\n    return rows\n")
        self.assertEqual(self.leftovers(), ([], ""))
        p = self.imp.get(pid)
        self.assertEqual(p["state"], "failed")
        self.assertIn("tests fail", p["reason"])

    def test_a_candidate_touching_the_permission_system_is_discarded(self):
        pid = propose(self.imp, "drafts take too long to clear", "reply_tokens")["id"]
        w = self.worker(lambda t: (t / "avi_home" / "permits.py").write_text("def decide():\n    return 'run'\n"))
        self.assertEqual(w.build(self.imp.get(pid)), "failed")
        self.assertIn("permits.py", self.imp.get(pid)["reason"])
        self.assertEqual(sh(self.repo, "git", "rev-parse", "HEAD"), self.start)
        self.assertEqual(self.leftovers(), ([], ""))

    def test_a_passing_candidate_waits_for_him_then_is_promoted_and_can_roll_back(self):
        pid = propose(self.imp, "the top rows come back unsorted", "reply_tokens")["id"]
        sorted_code = "def top(rows):\n    return sorted(rows)\n"
        w = self.worker(lambda t: (t / "avi_home" / "recall.py").write_text(sorted_code))
        self.assertEqual(w.build(self.imp.get(pid)), "passed")
        p = self.imp.get(pid)
        self.assertEqual(p["state"], "passed")
        self.assertEqual(p["candidate"], f"improve/p{pid}")
        self.assertEqual(self.files(), "def top(rows):\n    return rows\n")     # not live yet
        self.assertIn(f"improve/p{pid}", self.leftovers()[1])
        w.once()                                         # nothing happens without him
        self.assertEqual(sh(self.repo, "git", "rev-parse", "HEAD"), self.start)

        self.imp.approve(pid)
        w.once()
        p = self.imp.get(pid)
        self.assertEqual(p["state"], "promoted")
        self.assertEqual(self.files(), sorted_code)
        self.assertEqual(sh(self.repo, "git", "rev-parse", f"known-good/p{pid}"), self.start)
        self.assertEqual(self.leftovers(), ([], ""))

        self.assertEqual(w.rollback(p, "3 new tracebacks"), "rolled_back")
        self.assertEqual(self.files(), "def top(rows):\n    return rows\n")
        self.assertEqual(sh(self.repo, "git", "diff", f"known-good/p{pid}", "HEAD"), "")
        log = sh(self.repo, "git", "log", "--format=%s")
        self.assertIn("Roll back V's proposal", log)               # history kept, not rewritten
        self.assertIn(f"Promote V's proposal {pid}", log)
        self.assertEqual(self.imp.get(pid)["state"], "rolled_back")

    def test_promotion_never_overwrites_uncommitted_work(self):
        pid = propose(self.imp, "the top rows come back unsorted", "reply_tokens")["id"]
        w = self.worker(lambda t: (t / "avi_home" / "recall.py").write_text("def top(rows):\n    return sorted(rows)\n"))
        w.build(self.imp.get(pid))
        self.imp.approve(pid)
        (self.repo / "avi_home" / "recall.py").write_text("his unsaved edit\n")
        self.assertEqual(w.promote(self.imp.get(pid)), "not_promoted")
        self.assertEqual(self.files(), "his unsaved edit\n")
        self.assertEqual(sh(self.repo, "git", "rev-parse", "HEAD"), self.start)
        self.assertEqual(self.imp.get(pid)["state"], "approved")      # waits; tries again later

    def test_a_regression_after_deploy_rolls_back_by_itself(self):
        pid = propose(self.imp, "the top rows come back unsorted", "reply_tokens")["id"]
        health = iter([{"mind_up": True, "tracebacks": 2}, {"mind_up": False, "tracebacks": 2},
                       {"mind_up": False, "tracebacks": 2}])
        deploys, now = [], [0.0]
        w = self.worker(lambda t: (t / "avi_home" / "recall.py").write_text("def top(rows):\n    return sorted(rows)\n"),
                        deploy=lambda files: deploys.append(files) or True, probe=lambda: next(health),
                        clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
        w.build(self.imp.get(pid))
        self.imp.approve(pid)
        self.assertEqual(w.promote(self.imp.get(pid)), "rolled_back")
        p = self.imp.get(pid)
        self.assertEqual(p["state"], "rolled_back")
        self.assertEqual(deploys[0], ["avi_home/recall.py"])      # what changed is what restarts
        self.assertIn("mind went down twice", p["reason"])
        self.assertEqual(len(deploys), 2)                       # the change, then the rollback
        self.assertEqual(self.files(), "def top(rows):\n    return rows\n")

    def test_a_merge_that_fails_its_tests_ends_it_instead_of_retrying(self):
        pid = propose(self.imp, "the top rows come back unsorted", "reply_tokens")["id"]
        w = self.worker(lambda t: (t / "avi_home" / "recall.py").write_text("def top(rows):\n    return sorted(rows)\n"))
        w.build(self.imp.get(pid))
        self.imp.approve(pid)
        w.measure = lambda tree: m(fails=1)              # the merged code breaks
        self.assertEqual(w.promote(self.imp.get(pid)), "not_promoted")
        self.assertEqual(self.imp.get(pid)["state"], "failed")
        self.assertEqual(self.imp.queue(), [])            # not tried again every few minutes
        self.assertEqual(self.leftovers(), ([], ""))
        self.assertEqual(sh(self.repo, "git", "rev-parse", "HEAD"), self.start)

    def test_main_in_the_way_waits_an_hour_before_trying_again(self):
        pid = propose(self.imp, "the top rows come back unsorted", "reply_tokens")["id"]
        now = [1000.0]
        w = self.worker(lambda t: (t / "avi_home" / "recall.py").write_text("def top(rows):\n    return sorted(rows)\n"),
                        clock=lambda: now[0])
        w.build(self.imp.get(pid))
        self.imp.approve(pid)
        (self.repo / "avi_home" / "recall.py").write_text("his unsaved edit\n")
        self.assertEqual(w.promote(self.imp.get(pid)), "not_promoted")
        self.assertEqual(w.promote(self.imp.get(pid)), "waiting")
        now[0] += 3601
        (self.repo / "avi_home" / "recall.py").write_text("def top(rows):\n    return rows\n")
        self.assertEqual(w.promote(self.imp.get(pid)), "promoted")

    def test_ended_proposals_lose_their_branches(self):
        pid = propose(self.imp, "the top rows come back unsorted", "reply_tokens")["id"]
        w = self.worker(lambda t: (t / "avi_home" / "recall.py").write_text("def top(rows):\n    return sorted(rows)\n"))
        w.build(self.imp.get(pid))
        self.assertIn(f"improve/p{pid}", self.leftovers()[1])
        w.cleanup()
        self.assertIn(f"improve/p{pid}", self.leftovers()[1])       # passed: kept for him
        self.imp.reject(pid, "not now")
        w.cleanup()
        self.assertEqual(self.leftovers()[1], "")

    def test_a_health_check_that_cant_look_is_not_a_regression(self):
        now = [0.0]
        w = self.worker(lambda t: None, probe=lambda: 1 / 0,
                        clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
        self.assertEqual(w.watch({"id": 1, "report": {"merge": "x"}}, seconds=300), "kept")

    def test_the_sandbox_and_python_are_the_trusted_ones(self):
        self.assertTrue(str(worker_mod.SANDBOX).startswith(str(ROOT)))
        self.assertIn(f"Bash({worker_mod.SANDBOX}:*)", worker_mod.TOOLS)
        self.assertNotIn("Bash(./scripts/sandboxed.sh:*)", worker_mod.TOOLS)
        pid = propose(self.imp, "the top rows come back unsorted", "reply_tokens")["id"]
        seen = []
        w = self.worker(lambda t: seen.append((t / ".venv").exists()))
        w.build(self.imp.get(pid))
        self.assertEqual(seen, [False])                    # no link to the real interpreter

    def test_a_report_sent_to_the_msi_fits_a_command_line(self):
        big = {"files": ["a.py"], "summary": "x" * 5000, "now": m(), "candidate": m(),
               "reasons": [], "repro": None}
        big["now"]["suite"]["tail"] = "y" * 20000
        self.assertLess(len(json.dumps(worker_mod.compact(big))), worker_mod.REPORT_REMOTE + 400)
        self.assertEqual(worker_mod.compact(big)["files"], ["a.py"])

    def test_an_existing_candidate_branch_is_never_deleted(self):
        sh(self.repo, "git", "branch", "improve/p1", self.start)      # someone's candidate
        pid = propose(self.imp, "the top rows come back unsorted", "reply_tokens")["id"]
        self.assertEqual(pid, 1)
        w = self.worker(lambda t: (t / "avi_home" / "recall.py").write_text("x = 1\n"))
        self.assertEqual(w.build(self.imp.get(pid)), "failed")
        self.assertIn("already exists", self.imp.get(pid)["reason"])
        self.assertEqual(sh(self.repo, "git", "rev-parse", "improve/p1"), self.start)

    def test_healthy_after_deploy_is_kept(self):
        now = [0.0]
        w = self.worker(lambda t: None, probe=lambda: {"mind_up": True, "body_ok": True, "tracebacks": 0},
                        clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
        self.assertEqual(w.watch({"id": 1, "report": {"merge": "x"}}, seconds=300), "kept")

    def test_scratch_files_at_the_top_are_dropped_from_the_candidate(self):
        pid = propose(self.imp, "the top rows come back unsorted", "reply_tokens")["id"]

        def edit(t):
            (t / "avi_home" / "recall.py").write_text("def top(rows):\n    return sorted(rows)\n")
            (t / "_dump_tmp.py").write_text("print('scratch')\n")
        w = self.worker(edit)
        self.assertEqual(w.build(self.imp.get(pid)), "passed")
        p = self.imp.get(pid)
        self.assertEqual(p["report"]["files"], ["avi_home/recall.py"])
        self.assertEqual(p["report"]["scratch_dropped"], ["_dump_tmp.py"])
        shown = sh(self.repo, "git", "show", "--name-only", "--format=", f"improve/p{pid}")
        self.assertNotIn("_dump_tmp.py", shown)

    def test_no_change_is_a_failure_and_leaves_nothing(self):
        pid = propose(self.imp, "the top rows come back unsorted", "reply_tokens")["id"]
        w = self.worker(lambda t: None)
        self.assertEqual(w.build(self.imp.get(pid)), "failed")
        self.assertIn("no change", self.imp.get(pid)["reason"])
        self.assertEqual(self.leftovers(), ([], ""))


@unittest.skipIf(np is None, "needs numpy")
class Tool(Base):
    def test_v_proposes_through_its_tool_and_sees_it_in_its_own_time(self):
        m_ = self.mind([_calls(("improve", {"action": "propose", "problem": "long pages cut thoughts off",
                                           "evidence": EVIDENCE, "metric": "test", "gain": "fewer cut-offs"}),
                               ("wait", {"minutes": 60}))])
        m_.next_think = 0
        m_.tick()
        rows = m_.improve.open()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["state"], "queued")
        self.assertIn("long pages cut thoughts off", m_.improve.words())


if __name__ == "__main__":
    unittest.main()

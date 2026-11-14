"""Phase 5.4-5.7 (2026-11-13): V's project folders and the record of what it made,
its own tests run inside a folder, model calls counted per task and question, and a
daily/weekly digest put together from the records."""
import json
import os
import shutil
import tempfile
import unittest

import tests.test_tasks as tt
from tests.test_mind import (BASE, Base, Memory, _calls, curious_mod, digest_mod, mind_mod, np,
                             projects_mod, tasks_mod)

WAIT = ("wait", {"minutes": 600})
DAY = 86400.0
PASSING = ("import unittest\nfrom tool import add\n\n"
           "class T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n")


@unittest.skipIf(np is None, "needs numpy")
class Folders(Base):
    def setUp(self):
        super().setUp()
        self.p = projects_mod.Projects(self.memory, self.dir, clock=lambda: self.now[0])

    def start(self, name="lamp-flicker"):
        return self.p.start(name, title="measure lamp flicker", why="his lamp flickers")["id"]

    def test_a_project_gets_its_own_folder_and_notes(self):
        pid = self.start()
        folder = os.path.join(self.dir, "projects", "lamp-flicker")
        self.assertTrue(os.path.isfile(os.path.join(folder, "NOTES.md")))
        files = self.p.files(pid)
        self.assertEqual([(f["path"], f["kind"]) for f in files], [("NOTES.md", "notes")])
        self.assertEqual(len(files[0]["sha256"]), 64)
        self.assertIn("error", self.p.start("Lamp Flicker"))              # same name
        for i in range(projects_mod.MAX_OPEN - 1):
            self.start(f"p{i}")
        self.assertIn("error", self.p.start("one-too-many"))

    def test_every_path_stays_inside_the_folder(self):
        pid = self.start()
        outside = tempfile.mkdtemp()
        try:
            os.symlink(outside, os.path.join(self.dir, "projects", "lamp-flicker", "out"))
            for bad in ("../escape.txt", "/etc/passwd", "C:\\Windows\\x.txt", "out/x.txt",
                        "a/../../escape.txt", ""):
                self.assertIn("error", self.p.write(pid, bad, "x"), bad)
            self.assertEqual(os.listdir(outside), [])
            self.assertFalse(os.path.exists(os.path.join(self.dir, "projects", "escape.txt")))
            self.assertEqual(self.p.sync(pid), [])                         # nor recorded
            self.assertIn("error", self.p.read(pid, "../../prompt.md"))
        finally:
            shutil.rmtree(outside, ignore_errors=True)

    def test_a_changed_file_is_a_new_version_and_the_same_one_is_not(self):
        pid = self.start()
        self.assertTrue(self.p.write(pid, "src/tool.py", "def add(a, b):\n    return a + b\n")["changed"])
        self.assertFalse(self.p.write(pid, "src/tool.py", "def add(a, b):\n    return a + b\n")["changed"])
        first = next(f for f in self.p.files(pid) if f["path"] == "src/tool.py")
        self.p.write(pid, "src/tool.py", "def add(a, b):\n    return b + a\n", note="swapped")
        second = next(f for f in self.p.files(pid) if f["path"] == "src/tool.py")
        self.assertEqual((first["versions"], second["versions"]), (1, 2))
        self.assertNotEqual(first["sha256"], second["sha256"])
        self.assertEqual((second["kind"], second["note"]), ("code", "swapped"))
        self.assertEqual(self.p.read(pid, "src/tool.py")["text"], "def add(a, b):\n    return b + a\n")

    def test_sizes_are_bounded(self):
        pid = self.start()
        self.assertIn("error", self.p.write(pid, "big.txt", "x" * (projects_mod.MAX_FILE_BYTES + 1)))

    def test_files_made_another_way_are_recorded_when_it_looks(self):
        pid = self.start()
        folder = os.path.join(self.dir, "projects", "lamp-flicker")
        os.makedirs(os.path.join(folder, "__pycache__"))
        with open(os.path.join(folder, "__pycache__", "x.pyc"), "w") as f:
            f.write("x")
        with open(os.path.join(folder, "readings.csv"), "w") as f:
            f.write("t,lux\n0,300\n")
        self.assertEqual(self.p.sync(pid), ["readings.csv"])
        self.assertEqual(self.p.sync(pid), [])
        got = next(f for f in self.p.files(pid) if f["path"] == "readings.csv")
        self.assertEqual((got["kind"], got["by"]), ("data", "found"))

    def test_its_own_test_runs_in_the_folder_and_the_result_is_kept(self):
        pid = self.start()
        self.p.write(pid, "tool.py", "def add(a, b):\n    return a + b\n")
        self.p.write(pid, "test_tool.py", PASSING)
        got = self.p.evaluate(pid)
        self.assertTrue(got["passed"], got)
        self.assertEqual((got["verdict"], got["tests"]), ("passed", 1))
        row = self.p.get(pid)
        self.assertEqual((row["evals"], row["passed"]), (1, 1))
        self.assertIn("evaluations/001.md", [f["path"] for f in self.p.files(pid)])
        self.p.write(pid, "tool.py", "def add(a, b):\n    return a - b\n")
        got = self.p.evaluate(pid, "test_tool.py")
        self.assertEqual(got["verdict"], "failed")
        self.assertEqual((self.p.get(pid)["evals"], self.p.get(pid)["passed"]), (2, 1))
        self.assertIn("last: failed", self.p.line(self.p.get(pid)))
        self.assertIn("error", self.p.evaluate(pid, "../test_x.py"))

    def test_an_evaluation_with_no_tests_or_too_long_is_not_a_pass(self):
        pid = self.start()
        self.assertEqual(self.p.evaluate(pid)["verdict"], "no tests ran")
        self.p.write(pid, "test_slow.py", "import time, unittest\nclass T(unittest.TestCase):\n"
                                          "    def test_slow(self):\n        time.sleep(30)\n")
        old, projects_mod.EVAL_S = projects_mod.EVAL_S, 1.0
        try:
            self.assertEqual(self.p.evaluate(pid)["verdict"], "timed out")
        finally:
            projects_mod.EVAL_S = old

    def test_an_evaluation_sees_none_of_its_secrets(self):
        pid = self.start()
        self.p.write(pid, "test_env.py", "import os, unittest\nclass T(unittest.TestCase):\n"
                                         "    def test_env(self):\n"
                                         "        self.assertNotIn('V_FAKE_SECRET', os.environ)\n"
                                         "        self.assertTrue(os.getcwd().endswith('lamp-flicker'))\n")
        os.environ["V_FAKE_SECRET"] = "not-a-real-value"
        try:
            self.assertTrue(self.p.evaluate(pid)["passed"])
        finally:
            os.environ.pop("V_FAKE_SECRET")

    def test_a_project_ends_with_what_it_came_to(self):
        pid = self.start()
        self.assertIn("error", self.p.finish(pid, "  "))
        self.assertIn("haven't passed (last: never evaluated)",
                      self.p.finish(pid, "a flicker meter; its test passes")["error"])
        self.assertTrue(self.p.finish(pid, "a flicker meter", untested="no lamp to try it on")["done"])
        self.assertEqual(self.p.get(pid)["ended_why"], "finished untested")
        self.assertIn("error", self.p.write(pid, "x.txt", "late"))
        self.assertIn("lamp-flicker done: a flicker meter", self.p.words()[0])
        other = self.start("hum")
        self.assertTrue(self.p.stop(other, "nothing to measure it with")["stopped"])

    def test_it_survives_a_restart(self):
        path = os.path.join(self.dir, "mind.db")
        m = Memory(path, clock=lambda: self.now[0])
        projects_mod.Projects(m, self.dir).start("kept", title="kept")
        m.close()
        m = Memory(path, clock=lambda: self.now[0])
        self.assertEqual(projects_mod.Projects(m, self.dir).get("kept")["title"], "kept")
        m.close()


@unittest.skipIf(np is None, "needs numpy")
class Accounting(Base):
    def test_model_calls_are_counted_per_task_and_question(self):
        t = tasks_mod.Tasks(self.memory, clock=lambda: self.now[0])
        c = curious_mod.Curious(self.memory, clock=lambda: self.now[0])
        cid = c.add("which desk lamp has steady light", steps=4)["id"]
        tid = c.pursue(cid, t)["task"]
        for calls in (3, 5):
            t.checkpoint(tid, f"step with {calls} calls")
            self.now[0] += tasks_mod.STEP_GAP_S
            c.account(t.step_done(tid, saved=True, calls=calls))
        c.close(cid, "the middle one", tasks=t)
        self.assertEqual(t.get(tid)["calls"], 8)
        self.assertEqual(c.explain(cid)["spent"], "2 of ~4 steps, 8 model calls")
        self.now[0] += tasks_mod.STEP_GAP_S
        c.account(t.step_done(tid, saved=True, calls=2))        # the step that closed it
        self.assertEqual(c.get(cid)["calls_used"], 10)

    def test_an_older_memory_gains_the_new_tables_and_columns(self):
        d = tempfile.mkdtemp()
        try:
            path = os.path.join(d, "mind.db")
            m = Memory(path)
            m.believe("likes", "tea", 0.8)
            m.db.execute("DROP TABLE projects")
            m.db.execute("DROP TABLE artifacts")
            m.db.execute("ALTER TABLE tasks DROP COLUMN calls")
            m.db.execute("ALTER TABLE curiosities DROP COLUMN calls_used")
            m.put("schema_version", 7)
            m.close()
            m = Memory(path)
            self.assertEqual([(a, b) for a, b, _ in m.migrated][:1], [(7, 8)])
            self.assertEqual(m.beliefs()[0]["value"], "tea")
            cols = [r[1] for r in m.db.execute("PRAGMA table_info(tasks)")]
            self.assertIn("calls", cols)
            m.put("schema_version", 7)                           # run the step again: harmless
            m.close()
            m = Memory(path)
            self.assertEqual([(a, b) for a, b, _ in m.migrated][:1], [(7, 8)])
            m.close()
        finally:
            shutil.rmtree(d, ignore_errors=True)


@unittest.skipIf(np is None, "needs numpy")
class Digest(Base):
    def setUp(self):
        super().setUp()
        self.t = tasks_mod.Tasks(self.memory, clock=lambda: self.now[0])
        self.c = curious_mod.Curious(self.memory, clock=lambda: self.now[0])
        self.p = projects_mod.Projects(self.memory, self.dir, clock=lambda: self.now[0])
        self.d = mind_mod.deferred_mod.Deferred(self.memory, clock=lambda: self.now[0])

    def day_of_work(self):
        a = self.c.add("which desk lamp has steady light")["id"]
        tid = self.c.pursue(a, self.t)["task"]
        self.now[0] += 60
        self.c.account(self.t.step_done(tid, saved=True, calls=4))
        self.c.close(a, "the middle one, 30 dollars", tasks=self.t, checked="a test")
        b = self.c.add("what is the hum near the window")["id"]
        self.c.close(b, "too faint to place", found=False)
        other = self.t.add("tidy the skills folder")["id"]
        self.t.finish(other, "two old skills dropped")
        pid = self.p.start("flicker", title="a flicker meter")["id"]
        self.p.write(pid, "tool.py", "def add(a, b):\n    return a + b\n")
        self.p.write(pid, "test_tool.py", PASSING)
        self.p.evaluate(pid)
        self.c.add("why does the mug keep moving")

    def test_the_digest_says_what_was_found_and_not_found_and_what_it_cost(self):
        self.day_of_work()
        paths = digest_mod.write(self.memory, self.dir, self.now[0] + 60, self.d)
        names = sorted(os.path.basename(p) for p in paths)
        self.assertEqual(len(names), 2)                          # the day, and the first week
        with open([p for p in paths if "week" not in p][0], encoding="utf-8") as f:
            text = f.read()
        self.assertIn("which desk lamp has steady light -> found: the middle one, 30 dollars "
                      "[checked: a test] [1 steps, 4 model calls]", text)
        self.assertIn("what is the hum near the window -> looked, found nothing: too faint", text)
        self.assertIn("tidy the skills folder -> done: two old skills dropped", text)
        self.assertNotIn("Find out:", text)                      # its question says it
        self.assertIn("flicker: a flicker meter (active; tests: 1 of 1 runs passed", text)
        self.assertIn("made tool.py (code)", text)
        self.assertIn("Questions still open: 1.", text)
        offers = self.d.waiting()
        self.assertEqual(len(offers), 1)                         # one offer, the day's
        self.assertEqual(offers[0]["source"], "digest")
        self.assertIn("1 question answered, 1 not", offers[0]["text"])

    def test_nothing_done_writes_nothing_and_nothing_is_told_twice(self):
        self.assertEqual(digest_mod.write(self.memory, self.dir, self.now[0], self.d), [])
        self.assertEqual(self.d.waiting(), [])
        self.day_of_work()
        self.now[0] += 60
        self.assertEqual(len(digest_mod.write(self.memory, self.dir, self.now[0], self.d)), 1)
        self.now[0] += DAY
        self.assertEqual(digest_mod.write(self.memory, self.dir, self.now[0], self.d), [])
        self.now[0] += 6 * DAY
        self.assertEqual(digest_mod.write(self.memory, self.dir, self.now[0], self.d), [])

    def test_what_it_told_him_is_listed_but_not_its_own_digest_offer(self):
        self.day_of_work()
        told = self.d.add("the bike shop has the part", 0.6)["id"]
        self.d.close(told)
        paths = digest_mod.write(self.memory, self.dir, self.now[0] + 60, self.d)
        for o in self.d.waiting():
            self.d.close(o["id"])
        self.now[0] += DAY
        self.c.close(self.c.add("why is the light on")["id"], "a timer", checked="a test")
        later = digest_mod.write(self.memory, self.dir, self.now[0], self.d)
        with open(paths[0], encoding="utf-8") as f:
            self.assertIn("## Told him\n- the bike shop has the part", f.read())
        with open(later[0], encoding="utf-8") as f:
            self.assertNotIn("It's in digests/", f.read())       # its own offers, told yesterday


@unittest.skipIf(np is None, "needs numpy")
class InTheMind(tt.Life):
    def test_the_project_tool_from_start_to_a_tested_result(self):
        m = self.start()
        run = m.tools.run
        got = json.loads(run("project", {"action": "start", "name": "flicker",
                                         "title": "a flicker meter", "why": "his lamp"}))
        run("project", {"action": "write", "project": "flicker", "path": "tool.py",
                        "text": "def add(a, b):\n    return a + b\n"})
        run("project", {"action": "write", "project": got["id"], "path": "test_tool.py",
                        "text": PASSING})
        ev = json.loads(run("project", {"action": "evaluate", "project": "flicker"}))
        self.assertTrue(ev["passed"], ev)
        files = json.loads(run("project", {"action": "files", "project": "flicker"}))["files"]
        self.assertEqual(len(files), 4)                          # notes, code, test, its report
        self.assertIn("error", run("project", {"action": "write", "project": "flicker",
                                               "path": "../../x", "text": "x"}))
        self.assertIn("which project", run("project", {"action": "write"}))
        out = json.loads(run("project", {"action": "done", "project": "flicker",
                                         "result": "a meter; its test passes"}))
        self.assertTrue(out["done"])
        names = [s["function"]["name"] for s in mind_mod.tools_mod.SCHEMAS]
        self.assertIn("project", names)
        self.assertNotIn("project", mind_mod.tools_mod.CORE_NAMES)
        self.assertNotIn("project", mind_mod.tools_mod.TALK_NAMES)

    def test_its_own_time_shows_its_projects_and_a_reply_does_not(self):
        m = self.start([_calls(WAIT), _calls(("say", {"text": "Hi."}))])
        m.projects.start("flicker", title="a flicker meter")
        m.tick()
        self.assertIn("Your projects", self.last())
        self.assertIn("[1] flicker: a flicker meter (1 files)", self.last())
        self.body.state_now.update(here=True)
        self.says("hello")
        m.tick()
        self.assertNotIn("Your projects", self.last())

    def test_a_task_step_counts_its_model_calls(self):
        m = self.start([_calls(("task", {"text": "tidy the skills folder"}), WAIT),
                        _calls(("recall", {"query": "skills"})),
                        _calls(("task", {"id": 1, "checkpoint": "looked; next: drop one"}), WAIT)])
        m.tick()
        self.now[0] += tasks_mod.STEP_GAP_S + 1
        self.assertEqual(m.tick(), "thought")
        self.assertEqual(m.tasks.get(1)["calls"], 2)

    def test_the_nightly_review_writes_the_digest_and_offers_it(self):
        m = self.start([_calls(WAIT)])
        cid = m.curious.add("which desk lamp has steady light")["id"]
        m.curious.close(cid, "the middle one", checked="a test")
        report = json.loads(m.reflect_now())
        self.assertEqual(len(report["digests"]), 2)
        self.assertTrue(os.path.isdir(os.path.join(self.dir, "digests")))
        self.assertEqual([r["source"] for r in m.deferred.waiting()], ["digest"])


if __name__ == "__main__":
    unittest.main()

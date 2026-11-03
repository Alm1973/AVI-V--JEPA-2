"""Background jobs: skills that keep going, use the body, and end on his stop."""
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent / "avi_home"
sys.path.insert(0, str(HOME))

import jobs as jobs_mod          # noqa: E402
from skills import Skills        # noqa: E402

LOOP = "import time\ndef run(args):\n    time.sleep(args.get('s', 30))\n    return 'woke'\n"
USES_BODY = "from body import Body\ndef run(args):\n    return Body.__name__\n"
TEST = "import skill\nassert callable(skill.run)\n"


class JobsTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        shutil.copy(HOME / "body.py", self.home)
        self.skills = Skills(os.path.join(self.home, "skills"))
        self.jobs = jobs_mod.Jobs(os.path.join(self.home, "jobs"), self.skills, self.home)

    def tearDown(self):
        self.jobs.stop()
        shutil.rmtree(self.home, ignore_errors=True)

    def wait_done(self, timeout=20.0):
        end = time.time() + timeout
        while time.time() < end:
            done = self.jobs.take_ended()
            if done:
                return done
            time.sleep(0.1)
        return []

    def test_a_job_runs_past_a_skill_run_and_says_when_it_ends(self):
        self.assertTrue(self.skills.make("nap", "sleeps", LOOP, TEST)[0])
        ok, out = self.jobs.start("nap", {"s": 0.5})
        self.assertTrue(ok, out)
        self.assertEqual(len(self.jobs.words()), 1)
        done = self.wait_done()
        self.assertEqual(done[0]["name"], "nap")
        self.assertTrue(done[0]["ok"])
        self.assertIn("woke", done[0]["said"])
        self.assertEqual(self.jobs.words(), [])

    def test_his_stop_ends_every_job(self):
        self.skills.make("nap", "sleeps", LOOP, TEST)
        self.jobs.start("nap", {"s": 60})
        self.jobs.start("nap", {"s": 60})
        ended = self.jobs.stop(why="he stopped me")
        self.assertEqual(len(ended), 2)
        self.assertTrue(all(e["why"] == "he stopped me" for e in ended))
        self.assertEqual(self.jobs.words(), [])

    def test_skill_code_can_reach_the_body(self):
        ok, why = self.skills.make("body_check", "uses the body", USES_BODY,
                                   "import skill\nassert skill.run({}) == 'Body'\n")
        self.assertTrue(ok, why)
        self.assertEqual(self.skills.run("body_check")[1], '"Body"')
        self.jobs.start("body_check")
        self.assertIn("Body", self.wait_done()[0]["said"])

    def test_no_job_without_a_skill_and_not_too_many(self):
        self.assertFalse(self.jobs.start("nothing")[0])
        self.skills.make("nap", "sleeps", LOOP, TEST)
        for _ in range(jobs_mod.MAX_JOBS):
            self.assertTrue(self.jobs.start("nap", {"s": 60})[0])
        self.assertFalse(self.jobs.start("nap", {"s": 60})[0])

    def test_jobs_left_from_before_a_restart_end_and_are_reported(self):
        self.skills.make("nap", "sleeps", LOOP, TEST)
        self.jobs.start("nap", {"s": 60})
        self.assertIn(jobs_mod.MARK, self.jobs.running[next(iter(self.jobs.running))]["proc"].args)
        again = jobs_mod.Jobs(os.path.join(self.home, "jobs"), self.skills, self.home)
        ended = again.take_ended()
        self.assertEqual([e["why"] for e in ended], ["ended by my restart"])
        self.assertEqual(again.take_ended(), [])


if __name__ == "__main__":
    unittest.main()

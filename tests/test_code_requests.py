"""V editing itself: only his spoken request starts a change, and some code is never V's to change."""
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from avi_bot import body_api as B                 # noqa: E402
from avi_bot import code_requests as C            # noqa: E402

spec = importlib.util.spec_from_file_location("claude_worker", ROOT / "scripts" / "claude_worker.py")
W = importlib.util.module_from_spec(spec)
spec.loader.exec_module(W)


class Requests(unittest.TestCase):
    def setUp(self):
        self.now = [1000.0]
        self.path = os.path.join(tempfile.mkdtemp(), "code-requests.json")
        self.c = C.CodeRequests(self.path, clock=lambda: self.now[0])

    def test_his_words_start_it_and_the_result_comes_back(self):
        out = self.c.add("reduce your latency", [(990.0, "V, reduce your latency")])
        self.assertTrue(out["queued"])
        self.assertEqual([r["request"] for r in self.c.waiting()], ["reduce your latency"])
        self.assertEqual(self.c.claim(out["id"])["status"], "working")
        self.assertIsNone(self.c.claim(out["id"]))           # one worker at a time
        self.assertEqual(self.c.waiting(), [])
        self.assertEqual(self.c.finish(out["id"], True, "cut a step")["status"], "done")

    def test_nothing_he_said_lately_no_change(self):
        self.assertIn("only Shaurya", self.c.add("rewrite yourself", [])["error"])
        self.assertIn("only Shaurya", self.c.add("rewrite yourself", [(10.0, "old words")])["error"])

    def test_through_the_body_api_and_the_mind_hears_when_its_done(self):
        bus = B.Bus()
        api = B.API({"code": self.c, "his_words": lambda: [(995.0, "find the bug")]}, bus=bus)
        rid = api.post("/code_request", {"request": "find the bug"})["id"]
        self.assertEqual(len(api.get("/code_requests", {})["waiting"]), 1)
        api.post("/code_claim", {"id": rid})
        self.assertTrue(api.post("/code_result", {"id": rid, "ok": True, "summary": "fixed"})["recorded"])
        evs, _ = bus.after(0)
        done = [e for e in evs if e["kind"] == "code_done"]
        self.assertEqual(done[0]["detail"]["summary"], "fixed")


class Guarded(unittest.TestCase):
    def test_the_off_switch_limits_and_firmware_are_never_changed(self):
        self.assertIsNotNone(W.guarded("", ["firmware/avi_servo_v2/avi_servo_v2.ino"]))
        self.assertIsNotNone(W.guarded("", ["config/joints.toml"]))
        self.assertIsNotNone(W.guarded("-    def halt(self, why):\n", ["avi_bot/dashboard/server.py"]))
        self.assertIsNotNone(W.guarded('+STOP_WORDS = re.compile(r"never")\n', ["avi_bot/hearing/ear.py"]))

    def test_an_ordinary_change_is_fine(self):
        self.assertIsNone(W.guarded("+    wait = 0.2\n-    wait = 0.5\n", ["avi_home/mind.py"]))


if __name__ == "__main__":
    unittest.main()


class WorkerOnly(unittest.TestCase):
    """Bypass B7 (2026-11-30): V's account can't claim his code requests or fake a result."""

    def test_claim_and_result_refuse_the_mind_and_a_failed_check(self):
        api = B.API({})
        self.assertFalse(api.refuses("/code_claim", ("127.0.0.1", 5000)))          # not set up: as before
        api.is_mind = lambda client: client[1] == 5000
        self.assertTrue(api.refuses("/code_claim", ("127.0.0.1", 5000)))
        self.assertTrue(api.refuses("/code_result", ("127.0.0.1", 5000)))
        self.assertFalse(api.refuses("/code_claim", ("127.0.0.1", 6000)))
        self.assertFalse(api.refuses("/code_request", ("127.0.0.1", 5000)))       # the mind's own door
        api.is_mind = lambda client: 1 / 0
        self.assertTrue(api.refuses("/code_result", ("127.0.0.1", 6000)))


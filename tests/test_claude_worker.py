"""The Mac's worker restarts V only on a whole copy of the code (2026-11-06: a copy cut
short left an empty file on the robot and V was deaf for seven hours)."""
import importlib.util
import subprocess
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "claude_worker", Path(__file__).resolve().parents[1] / "scripts" / "claude_worker.py")
W = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(W)


def fake(sync_outputs):
    calls = []
    outs = list(sync_outputs)

    def run(cmd, cwd, timeout=600):
        calls.append(cmd[0])
        text = outs.pop(0) if cmd[0] == "./sync.sh" and outs else "ok"
        if isinstance(text, Exception):
            raise text
        return subprocess.CompletedProcess(cmd, 0, stdout=text, stderr="")
    return run, calls


class Deploying(unittest.TestCase):
    def test_a_short_copy_restarts_nothing(self):
        run, calls = fake(["160 match, 1 wrong size, 1 missing"] * W.SYNC_TRIES)
        self.assertFalse(W.deploy(["avi_bot/x.py"], run=run))
        self.assertNotIn("./dashboard.sh", calls)
        self.assertEqual(calls.count("./sync.sh"), W.SYNC_TRIES)

    def test_it_tries_again_after_a_dropped_connection(self):
        run, calls = fake([subprocess.TimeoutExpired("sync", 600),
                           "162 match, 0 wrong size, 0 missing"])
        self.assertTrue(W.deploy(["avi_bot/x.py", "avi_home/y.py"], run=run))
        self.assertEqual(calls, ["./sync.sh", "./sync.sh", "./mind.sh", "./dashboard.sh"])


if __name__ == "__main__":
    unittest.main()

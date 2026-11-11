"""The off switch and the one-instance locks (2026-11-11). While V is meant to be off,
a boot or a task start must not bring it up; and no second body, watchdog or mind may
start beside one that is already running."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from avi_bot import run_switch                               # noqa: E402
from tests.test_mind import single_mod                       # noqa: E402

HOLD = ("import sys, time; sys.path.insert(0, {root!r}); from {module} import only_one; "
        "print(only_one('part', {folder!r}), flush=True); time.sleep(60)")


class Switch(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.flag = os.path.join(self.dir, "v-off.json")
        self.was = os.environ.get("V_OFF_FLAG")
        os.environ["V_OFF_FLAG"] = self.flag

    def tearDown(self):
        if self.was is None:
            os.environ.pop("V_OFF_FLAG", None)
        else:
            os.environ["V_OFF_FLAG"] = self.was

    def test_on_by_default_and_off_until_turned_on_again(self):
        self.assertIsNone(run_switch.off())
        self.assertIsNone(run_switch.refusal("the body"))
        run_switch.turn_off("between tests")
        self.assertEqual(run_switch.off()["why"], "between tests")
        line = run_switch.refusal("the body")
        self.assertIn("V is switched off", line)
        self.assertIn("between tests", line)
        self.assertIn("the body is not starting", line)
        self.assertIn("msi.sh on", line)
        self.assertEqual(run_switch.turn_on()["why"], "between tests")
        self.assertIsNone(run_switch.off())
        self.assertIsNone(run_switch.turn_on())

    def test_the_flag_msi_sh_writes_is_understood(self):
        for text in ('{"at": 1794390000, "why": "msi.sh off"}',
                     '\ufeff{"at": 1794390000, "why": "msi.sh off"}\r\n'):      # with a BOM
            with open(self.flag, "w", encoding="utf-8") as f:
                f.write(text)
            self.assertEqual(run_switch.off()["why"], "msi.sh off")
            self.assertIn("since 20", run_switch.refusal("the watchdog"))

    def test_a_flag_that_cannot_be_read_still_means_off(self):
        for text in ("", "not json", "[1, 2]"):
            with open(self.flag, "w") as f:
                f.write(text)
            self.assertIsNotNone(run_switch.off(), text)
            self.assertIn("is not starting", run_switch.refusal("the body"))

    def test_the_bodys_task_entry_stops_before_importing_the_body(self):
        run_switch.turn_off("between tests")
        started = time.time()
        code = ("import runpy, sys; sys.argv = ['dashboard.py']\n"
                "try:\n    runpy.run_path({path!r}, run_name='__main__')\n"
                "except SystemExit as e:\n"
                "    print('exit', e.code, 'server imported:', 'avi_bot.dashboard.server' in sys.modules)")
        out = subprocess.run([sys.executable, "-c", code.format(path=str(ROOT / "assistant" / "dashboard.py"))],
                             capture_output=True, text=True, timeout=60,
                             env=dict(os.environ, V_OFF_FLAG=self.flag))
        self.assertIn("V is switched off", out.stdout)
        self.assertIn("exit 0 server imported: False", out.stdout)
        self.assertLess(time.time() - started, 20)

    def test_the_watchdog_does_not_start_while_off(self):
        run_switch.turn_off("between tests")
        out = subprocess.run([sys.executable, str(ROOT / "assistant" / "watchdog.py"), "--run"],
                             capture_output=True, text=True, timeout=120,
                             env=dict(os.environ, V_OFF_FLAG=self.flag, USERPROFILE=self.dir))
        self.assertEqual(out.returncode, 0, out.stderr[-400:])
        self.assertIn("V is switched off", out.stdout + out.stderr)
        self.assertNotIn("watching", out.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "avi-remote", "avi-home.git")))


class OneAtATime(unittest.TestCase):
    """Two real processes: the lock must hold across them and end with the holder."""

    def check(self, module, root, only_one):
        folder = tempfile.mkdtemp()
        holder = subprocess.Popen(
            [sys.executable, "-c", HOLD.format(root=root, module=module, folder=folder)],
            stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline().strip(), "True")
            second = subprocess.run(
                [sys.executable, "-c", HOLD.format(root=root, module=module, folder=folder)
                 .replace("time.sleep(60)", "pass")], capture_output=True, text=True, timeout=30)
            self.assertEqual(second.stdout.strip(), "False")       # a second one is refused
        finally:
            holder.kill()                                          # dies without cleaning up
            holder.wait()
            holder.stdout.close()
        self.assertTrue(only_one("part", folder))                  # and the lock is free again
        self.assertTrue(only_one("part", folder))                  # holding it twice is fine

    def test_one_body_or_watchdog(self):
        self.check("avi_bot.run_switch", str(ROOT), run_switch.only_one)

    def test_one_mind_per_home(self):
        self.check("single", str(ROOT / "avi_home"), single_mod.only_one)

    def test_a_lock_file_that_cannot_be_made_does_not_keep_v_from_starting(self):
        blocker = tempfile.NamedTemporaryFile()
        self.assertTrue(run_switch.only_one("other", os.path.join(blocker.name, "nope")))
        self.assertTrue(single_mod.only_one("other", os.path.join(blocker.name, "nope")))


if __name__ == "__main__":
    unittest.main()

"""The watchdog's decisions, with a fake clock."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from avi_bot import body_watch as W                            # noqa: E402


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class WatchTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.w = W.Watch(clock=self.clock)

    def test_a_dead_mind_is_started(self):
        self.assertIn("start_mind", self.w.step(True, False, True))

    def test_it_waits_for_a_mind_it_just_started(self):
        self.w.step(True, False, True)
        self.clock.t += 5
        self.assertNotIn("start_mind", self.w.step(True, False, True))
        self.clock.t += W.RESTART_AFTER_S
        self.assertIn("start_mind", self.w.step(True, False, True))

    def test_a_mind_he_turned_off_stays_off(self):
        self.assertNotIn("start_mind", self.w.step(True, False, False))

    def test_a_mind_that_keeps_dying_is_rolled_back(self):
        actions = []
        for _ in range(W.RESTARTS_BEFORE_ROLLBACK + 1):
            actions.append(self.w.step(True, False, True))
            self.clock.t += W.RESTART_AFTER_S + 1
        self.assertIn("rollback", actions[-1])
        self.assertEqual(actions[-1].index("rollback") + 1, actions[-1].index("start_mind"))
        self.assertTrue(all("rollback" not in a for a in actions[:-1]))

    def test_restarts_spread_over_a_long_time_are_not_a_crash_loop(self):
        for _ in range(6):
            actions = self.w.step(True, False, True)
            self.assertNotIn("rollback", actions)
            self.clock.t += W.RESTART_WINDOW_S + 1

    def test_a_working_version_is_marked_once(self):
        self.w.step(True, True, True)
        self.clock.t += W.HEALTHY_S + 1
        self.assertIn("mark_good", self.w.step(True, True, True))
        self.clock.t += 60
        self.assertNotIn("mark_good", self.w.step(True, True, True))

    def test_it_saves_history_regularly(self):
        self.assertIn("snapshot", self.w.step(True, True, True))
        self.clock.t += 10
        self.assertNotIn("snapshot", self.w.step(True, True, True))
        self.clock.t += W.SNAPSHOT_EVERY_S
        self.assertIn("snapshot", self.w.step(True, True, True))

    def test_a_dead_body_is_started_after_a_while(self):
        self.assertEqual(self.w.step(False, False, True), [])
        self.clock.t += W.BODY_DOWN_S + 1
        self.assertEqual(self.w.step(False, False, True), ["start_body"])
        self.clock.t += 5
        self.assertEqual(self.w.step(False, False, True), [])


class ABodyRestart(unittest.TestCase):
    def test_a_watchdog_just_started_does_not_end_a_healthy_mind(self):
        """Its first look can come before the mind's next heartbeat (seen on the robot)."""
        now = [0.0]
        w = W.Watch(clock=lambda: now[0], settle_s=60.0)
        self.assertNotIn("start_mind", w.step(True, False, True))
        now[0] += 61.0
        self.assertIn("start_mind", w.step(True, False, True))

    def test_it_is_not_counted_against_the_mind(self):
        """A dashboard restart means a moment with no heartbeat. Enough of those used to
        look like a mind that kept dying, and rolled back work that was fine."""
        now = [0.0]
        w = W.Watch(clock=lambda: now[0])
        seen = []
        for _ in range(6):
            now[0] += 200.0
            seen += w.step(False, False, True)     # the body is down
            now[0] += 15.0
            seen += w.step(True, False, True)      # back, nothing heard yet
            now[0] += 15.0
            seen += w.step(True, True, True)
        self.assertNotIn("rollback", seen)
        self.assertNotIn("start_mind", seen)


if __name__ == "__main__":
    unittest.main()

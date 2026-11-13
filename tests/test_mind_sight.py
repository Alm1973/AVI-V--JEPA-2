"""Phase 4 (2026-11-11): the mind is told when its camera is down, and what it knew
from the camera is then worded as the past."""
import unittest

from tests.test_mind import BASE, Base, _calls, attention_mod, np, runtime_mod, state_mod

STALLED = {"state": "stalled", "ok": False, "frame_at": BASE - 240, "frame_age_s": 240.0,
           "for_s": 240.0}
OK = {"state": "ok", "ok": True, "frame_at": BASE - 0.1, "frame_age_s": 0.1, "for_s": 0.0}


class StateLine(unittest.TestCase):
    def test_a_working_camera_changes_nothing(self):
        with_it = state_mod.describe({"now": BASE, "here": True, "here_since": BASE - 600,
                                      "lights_on": True, "sight": OK})
        without = state_mod.describe({"now": BASE, "here": True, "here_since": BASE - 600,
                                      "lights_on": True})
        self.assertEqual(with_it, without)
        self.assertIn("someone at the desk for 10 min", with_it)

    def test_a_stopped_camera_is_said_and_what_it_saw_becomes_the_past(self):
        line = state_mod.describe({"now": BASE, "here": True, "here_since": BASE - 2400,
                                   "looking_at_avi": True, "lights_on": True, "faces": 2,
                                   "sight": STALLED})
        self.assertIn("your camera isn't working (it stopped giving pictures)", line)
        self.assertIn("its last picture was 4 min ago", line)
        self.assertIn("someone was at the desk then", line)
        for stale in ("someone at the desk for", "looking at you", "lights on", "faces in view"):
            self.assertNotIn(stale, line)

    def test_nobody_seen_is_also_only_as_of_the_last_picture(self):
        line = state_mod.describe({"now": BASE, "here": False, "last_seen": BASE - 3600,
                                   "lights_on": False, "sight": STALLED})
        self.assertIn("nobody was in view then", line)
        self.assertNotIn("nobody seen since", line)
        self.assertNotIn("he could be right there", line)

    def test_a_camera_that_never_opened_says_so(self):
        line = state_mod.describe({"now": BASE, "sight": {"state": "missing", "ok": False,
                                                          "frame_at": None, "for_s": 90.0}})
        self.assertIn("it can't be opened", line)
        self.assertIn("no picture since you started", line)

    def test_starting_is_not_a_fault(self):
        self.assertIsNone(state_mod.blind_words({"sight": {"state": "starting", "ok": False}}))


@unittest.skipIf(np is None, "needs numpy")
class Told(Base):
    def test_losing_the_camera_is_urgent_and_its_return_is_not(self):
        a = attention_mod.Attention(self.memory, clock=lambda: self.now[0])
        lost = a.score({"kind": "camera_lost", "detail": {"state": "stalled"}})
        back = a.score({"kind": "camera_back", "detail": {"blind_s": 300}})
        self.assertGreaterEqual(lost["urgency"], attention_mod.URGENT)
        self.assertLess(back["urgency"], attention_mod.HOLD_BELOW)

    def test_a_blind_camera_is_a_degraded_state_that_does_not_stop_its_work(self):
        r = runtime_mod.Runtime(self.memory, clock=lambda: self.now[0])
        r.free_ram = None
        for state in ("stalled", "frozen", "missing", "failing"):
            st = r.assess({"sight": dict(STALLED, state=state)}, "alone")
            self.assertEqual(st["state"], "degraded", state)
            self.assertIn(f"you can't see: the camera is {state}", st["why"])
            self.assertTrue(runtime_mod.Runtime.may("task", st)[0])
        self.assertEqual(r.assess({"sight": OK}, "alone")["state"], "idle")
        self.assertEqual(r.assess({"sight": {"state": "starting", "ok": False}}, "alone")["state"], "idle")
        self.assertEqual(r.assess({}, "alone")["state"], "idle")

    def test_a_lost_camera_gets_a_thought_that_is_shown_why(self):
        m = self.mind([_calls(("wait", {"minutes": 30}))])
        m.tick()                                    # its first look at the bus is history
        self.body.state_now.update(here=True, here_since=BASE - 900, sight=STALLED)
        self.body.events_out.append({"seq": 1, "ts": self.now[0], "kind": "camera_lost",
                                     "detail": {"state": "stalled", "for_s": 12,
                                                "what": "the camera has stopped giving new pictures"}})
        self.assertEqual(m.tick(), "thought")
        shown = self.body.seen[-1][-1]["content"]
        self.assertIn("camera_lost", shown)
        self.assertIn("your camera isn't working", shown)
        self.assertIn("someone was at the desk then", shown)


if __name__ == "__main__":
    unittest.main()

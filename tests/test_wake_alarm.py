"""The school-day alarm: when it rings, when it doesn't, and when he's up."""
import os
import random
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from avi_bot import wake_alarm as W   # noqa: E402


def at(y, mo, d, h, mi, s=0):
    return time.mktime((y, mo, d, h, mi, s, 0, 0, -1))


THU = (2026, 11, 5)     # a Thursday
SAT = (2026, 11, 7)


class WakeAlarmTest(unittest.TestCase):
    def setUp(self):
        self.now = [at(*THU, 6, 30)]
        self.path = os.path.join(tempfile.mkdtemp(), "alarm.json")
        self.a = W.WakeAlarm(self.path, clock=lambda: self.now[0], rng=random.Random(1))

    def test_school_days_at_six_thirty_only(self):
        self.assertTrue(self.a.due(at(*THU, 6, 30)))
        self.assertFalse(self.a.due(at(*THU, 6, 29)))
        self.assertFalse(self.a.due(at(*THU, 8, 0)))
        self.assertFalse(self.a.due(at(*SAT, 6, 30)))

    def test_a_one_off_day_rings_on_a_saturday_and_leaves_school_days_alone(self):
        """2026-11-07, 00:23 Saturday: "wake me up at 7" moved his school-day alarm to 7
        and still wouldn't have rung that morning."""
        self.now[0] = at(*SAT, 0, 23)
        self.a.set("time", date="2026-11-07", at="07:00")
        self.assertTrue(self.a.due(at(*SAT, 7, 0)))
        self.assertFalse(self.a.due(at(*SAT, 6, 30)))
        self.assertEqual(self.a.state["time"], "06:30")
        self.assertTrue(self.a.due(at(2026, 11, 9, 6, 30)))           # Monday as before
        self.assertFalse(self.a.due(at(2026, 11, 8, 7, 0)))           # Sunday: just once
        self.assertEqual(self.a.tomorrow(at(2026, 11, 6, 22, 0)),
                         {"date": "2026-11-07", "time": "07:00", "will_ring": True})

    def test_a_one_off_day_rings_even_with_the_school_alarm_off(self):
        self.a.set("off")
        self.a.set("time", date="2026-11-07", at="09:15")
        self.assertTrue(self.a.due(at(*SAT, 9, 20)))
        self.assertFalse(self.a.due(at(*THU, 6, 30)))

    def test_it_says_when_it_next_rings(self):
        self.assertEqual(self.a.next_ring(at(*THU, 6, 0)), "Thursday 06:30")
        self.assertEqual(self.a.next_ring(at(*THU, 9, 0)), "Friday 06:30")
        self.a.set("time", date="2026-11-07", at="07:00")
        self.assertEqual(self.a.next_ring(at(*SAT, 0, 30)), "Saturday 07:00 (just that day)")
        self.assertEqual(self.a.next_ring(at(*SAT, 9, 0)), "Monday 06:30")
        self.a.set("off")
        self.assertIsNone(self.a.next_ring(at(*SAT, 9, 0)))

    def test_his_words_that_turn_it_off(self):
        for t in ("It's Saturday, there's no school, stop waking me up.", "I'm up",
                  "Okay okay enough", "turn it off", "let me sleep"):
            self.assertTrue(W.TURN_OFF.search(t), t)
        for t in ("what time is it", "good morning"):
            self.assertFalse(W.TURN_OFF.search(t), t)
        self.assertFalse(any("school day" in line for lines in W.LINES for line in lines))

    def test_no_school_is_skipped(self):
        self.a.set("skip", date="2026-11-05")
        self.assertFalse(self.a.due(at(*THU, 6, 35)))
        self.assertFalse(self.a.tomorrow(at(2026, 11, 4, 20, 0))["will_ring"])

    def test_it_keeps_going_while_hes_in_bed_and_gets_louder(self):
        levels = set()
        for i in range(40):
            self.now[0] = at(*THU, 6, 30) + i * 20
            out = self.a.step({"lying": True, "person": True})
            self.assertNotIn("done", out)
            if "level" in out:
                levels.add(out["level"])
        self.assertEqual(levels, {0, 1, 2})

    def test_out_of_bed_ends_it(self):
        self.a.step({"lying": True, "person": True})
        self.now[0] += 20
        self.a.step({"lying": False, "person": True})
        self.now[0] += W.UP_CONFIRM_S
        out = self.a.step({"lying": False, "person": False})
        self.assertEqual(out["done"], "he's up")
        self.assertEqual(out["how"], "out of bed")           # the log says which
        self.assertFalse(self.a.due(self.now[0]))            # not again today

    def test_at_his_desk_or_close_to_the_camera_ends_it(self):
        self.assertEqual(self.a.step({"at_desk": True})["done"], "he's up")
        b = W.WakeAlarm(os.path.join(tempfile.mkdtemp(), "a.json"), clock=lambda: self.now[0])
        self.assertEqual(b.step({"face_h": 0.3})["how"], "close to the camera")

    def test_a_dark_room_is_never_taken_for_an_empty_bed(self):
        self.a.step({"lying": True, "person": True})
        for i in range(1, 10):
            self.now[0] += 20
            out = self.a.step({"lying": None, "person": False, "dark": True})
            self.assertNotIn("done", out)

    def test_it_gives_up_eventually(self):
        self.a.step({"lying": True})
        self.now[0] += W.MAX_S
        self.assertEqual(self.a.step({"lying": True})["done"], "gave up")

    def test_settings_are_kept(self):
        self.a.set("time", at="7:05")
        self.assertEqual(W.WakeAlarm(self.path).state["time"], "07:05")
        self.assertIn("error", self.a.set("explode"))


if __name__ == "__main__":
    unittest.main()

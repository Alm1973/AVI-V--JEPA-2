"""Demeanor: the mind sets it, nothing decides it from the clock."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from avi_bot.personality import mood as mood_mod              # noqa: E402


class Demeanor(unittest.TestCase):
    def test_it_starts_content_and_the_mind_can_change_it(self):
        m = mood_mod.Mood()
        self.assertEqual(m.emotion(), "content")
        m.set("sleepy")
        self.assertEqual(m.emotion(), "sleepy")
        m.set("neutral")
        self.assertEqual(m.emotion(), "content")

    def test_an_unknown_one_raises(self):
        with self.assertRaises(ValueError):
            mood_mod.Mood().set("hangry")

    def test_the_hour_changes_nothing(self):
        """It used to be sleepy at 3 a.m. by rule. Now that's for the mind."""
        at = {"t": 0.0}
        m = mood_mod.Mood(clock=lambda: at["t"])
        before = m.emotion()
        at["t"] += 3600 * 12
        self.assertEqual(m.emotion(), before)

    def test_events_are_recorded_and_change_no_demeanor(self):
        m = mood_mod.Mood()
        m.set("happy")
        for name in mood_mod.EVENTS:
            m.event(name)
        self.assertEqual(m.emotion(), "happy")
        self.assertEqual(len(m.log), len(mood_mod.EVENTS))

    def test_an_unknown_event_raises(self):
        with self.assertRaises(ValueError):
            mood_mod.Mood().event("nope")

    def test_presence_and_focus_flags(self):
        m = mood_mod.Mood()
        m.event("arrived")
        m.event("focus_start")
        self.assertTrue(m.present and m.focus)
        m.event("left")
        m.event("focus_end")
        self.assertFalse(m.present or m.focus)

    def test_snapshot_is_json_safe(self):
        json.dumps(mood_mod.Mood().snapshot())


class Style(unittest.TestCase):
    def test_every_demeanor_has_a_motion_style(self):
        for name in mood_mod.AROUSAL:
            self.assertIn(name, mood_mod.STYLES)

    def test_style_for_returns_a_copy(self):
        a = mood_mod.style_for("happy")
        a["speed"] = 99
        self.assertNotEqual(mood_mod.style_for("happy")["speed"], 99)

    def test_unknown_styles_read_as_content(self):
        self.assertEqual(mood_mod.style_for("?"), mood_mod.STYLES["content"])

    def test_a_sulk_starts_late(self):
        self.assertGreater(mood_mod.start_delay_for("sulky"), 0.0)
        self.assertEqual(mood_mod.start_delay_for("happy"), 0.0)


if __name__ == "__main__":
    unittest.main()

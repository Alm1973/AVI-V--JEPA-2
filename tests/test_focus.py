"""Focus: a timed session he asked for. Nudging is the mind's call now."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from avi_bot.brain import speech                              # noqa: E402
from avi_bot.skills import focus as focus_mod                 # noqa: E402


def focus():
    t = {"now": 1000.0}
    return focus_mod.Focus(clock=lambda: t["now"]), t


class Lifecycle(unittest.TestCase):
    def test_start_and_stop(self):
        f, t = focus()
        self.assertEqual(f.start(25)[0], "Focusing for 25.")
        self.assertTrue(f.active)
        t["now"] += 1500
        text, data = f.stop()
        self.assertEqual(data["minutes"], 25)
        self.assertIn("25 minutes", text)
        self.assertFalse(f.active)

    def test_starting_twice_keeps_the_first(self):
        f, _ = focus()
        f.start()
        self.assertEqual(f.start()[0], "Already focusing.")
        self.assertEqual(len(f.history), 1)

    def test_stopping_with_nothing_running(self):
        f, _ = focus()
        self.assertEqual(f.stop()[0], "Not focusing.")
        self.assertEqual(f.status()[0], "Not focusing.")

    def test_status_counts_down(self):
        f, t = focus()
        f.start(25)
        t["now"] += 600
        self.assertEqual(f.status()[0], "15 minutes left.")

    def test_status_counts_up_without_a_length(self):
        f, t = focus()
        f.start()
        t["now"] += 600
        self.assertEqual(f.status()[0], "10 minutes in.")

    def test_changes_are_reported_and_a_bad_listener_changes_nothing(self):
        seen = []
        f = focus_mod.Focus(on_change=seen.append)
        f.start()
        f.stop()
        self.assertEqual(seen, ["focus_start", "focus_end"])

        def boom(event):
            raise RuntimeError
        f = focus_mod.Focus(on_change=boom)
        f.start()
        self.assertTrue(f.active)

    def test_every_sentence_is_short(self):
        f, t = focus()
        for text in (f.start(25)[0], f.status()[0], f.stop()[0]):
            self.assertLessEqual(len(text.split()), speech.MAX_WORDS, text)

    def test_handlers(self):
        f, _ = focus()
        h = focus_mod.make(f)
        self.assertEqual(sorted(h), ["focus_start", "focus_status", "focus_stop"])


if __name__ == "__main__":
    unittest.main()

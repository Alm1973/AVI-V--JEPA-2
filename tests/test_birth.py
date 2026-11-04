"""Launch day: only when marked ready, only on those words, and only once."""
import os
import tempfile
import unittest

from avi_bot import birth


class Birth(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "birth.json")

    def mark_ready(self):
        with open(self.path, "w") as f:
            f.write('{"ready": true}')

    def test_nothing_happens_until_it_is_marked_ready(self):
        self.assertFalse(birth.ready(self.path))
        self.assertEqual(birth.profile(self.path), "dev")

    def test_ready_then_born_once(self):
        self.mark_ready()
        self.assertTrue(birth.ready(self.path))
        self.assertEqual(birth.profile(self.path), "dev")
        state = birth.mark_born(self.path, clock=lambda: 1000.0)
        self.assertEqual(state["born_at"], 1000.0)
        self.assertFalse(birth.ready(self.path))
        self.assertEqual(birth.profile(self.path), "live")

    def test_every_store_has_a_live_home_to_move_to(self):
        """A store with no live name would stop the body from starting on launch day."""
        import re
        from pathlib import Path
        from avi_bot.senses import store as senses_store
        root = Path(__file__).resolve().parents[1]
        source = (root / "avi_bot" / "dashboard" / "server.py").read_text(encoding="utf-8")
        for dev, live in re.findall(r'\{"dev": "([^"]+)",\s*"live": "([^"]+)"\}', source):
            self.assertNotEqual(dev, live)
            self.assertNotIn("dev", live)
        self.assertIn("live", senses_store.PROFILES)
        for module, name in (("avi_bot.memory.desk", "PROFILES"), ("avi_bot.perception.presence", "PROFILES")):
            try:
                mod = __import__(module, fromlist=[name])
            except ImportError:
                continue
            self.assertIn("live", getattr(mod, name), module)

    def test_only_those_words(self):
        for words in ("wake up", "hey AVI, wake up", "Hey AVI, wake up!", "please wake up",
                      "hey V, wake up", "Hey V wake up."):
            self.assertTrue(birth.hears_wake_up(words), words)
        for words in ("did you wake up early", "wake up at seven", "", None):
            self.assertFalse(birth.hears_wake_up(words), words)


if __name__ == "__main__":
    unittest.main()

"""Its name is V (2026-11-03). "Hey V" wakes it; talk that only sounds like it doesn't."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from avi_bot.hearing import ear   # noqa: E402


class HeyV(unittest.TestCase):
    def test_hey_v_wakes_it(self):
        for text, rest in (("Hey V, look left.", "look left."), ("hey v", ""),
                           ("Hey Vee, what time is it?", "what time is it?"),
                           ("Hey, V. Dance.", "Dance."), ("Hey AVI, look up", "look up")):
            woke, got = ear.wake_split(text)
            self.assertTrue(woke, text)
            self.assertEqual(got, rest, text)

    def test_talk_that_sounds_like_it_doesnt(self):
        for text in ("Hey, we should go.", "hey by the way", "Hey, be careful.",
                     "hey why not", "Hey, very funny.", "hey free food", "We did it.",
                     "Hey everybody"):
            self.assertFalse(ear.wake_split(text)[0], text)


if __name__ == "__main__":
    unittest.main()

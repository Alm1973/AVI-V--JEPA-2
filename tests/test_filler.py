"""Words that change nothing don't send a quick request to the cloud."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from avi_bot.brain import intents   # noqa: E402


class Filler(unittest.TestCase):
    def test_the_same_request_with_filler_matches_the_same(self):
        for plain, padded in (("what time is it", "what time is it real quick?"),
                              ("look up", "ok look up real quick"),
                              ("look left", "okay so look left please"),
                              ("set a timer for 5 minutes", "um set a timer for 5 minutes for me")):
            a, b = intents.match(plain), intents.match(padded)
            self.assertIsNotNone(b, padded)
            self.assertEqual((a.tool, a.args), (b.tool, b.args), padded)

    def test_filler_alone_is_nothing(self):
        for words in ("ok", "real quick", "okay so", "um?"):
            self.assertIsNone(intents.match(words), words)


if __name__ == "__main__":
    unittest.main()

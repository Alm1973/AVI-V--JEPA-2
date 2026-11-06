"""AVI's voice reaches a speaker -- only when switched on."""
import io
import sys
import threading
import time
import unittest
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from avi_bot.voice import output                                    # noqa: E402


class Spoken:
    def __init__(self, text):
        self.samples, self.rate, self.text = [0.1, -0.1] * 100, 22050, text


class FakeVoice:
    def stream(self, text):
        return [Spoken(s) for s in text.split(". ")]


def speaker(on):
    played = []
    return output.Speaker(voice=FakeVoice(), play=played.append,
                          enabled=lambda: on,
                          note=lambda m: None), played


class Speaking(unittest.TestCase):
    def test_off_by_default_says_nothing(self):
        sp, played = speaker(False)
        self.assertFalse(sp.say("Found your keys."))
        self.assertEqual(played, [])

    def test_on_plays_each_sentence(self):
        sp, played = speaker(True)
        self.assertTrue(sp.say("Found your keys. Left of the laptop."))
        self.assertEqual(len(played), 2)
        with wave.open(io.BytesIO(played[0])) as w:
            self.assertEqual((w.getnchannels(), w.getsampwidth(),
                              w.getframerate()), (1, 2, 22050))

    def test_the_rest_plays_as_one_sound_with_no_long_gap(self):
        # One at a time, each made only after the last ended, left 1-2 s gaps and he
        # started talking into them (2026-11-06).
        sp, played = speaker(True)
        self.assertTrue(sp.say("One. Two. Three. Four"))
        self.assertEqual(len(played), 2)                 # the first, then the rest together
        with wave.open(io.BytesIO(played[1])) as w:
            rest_s = w.getnframes() / w.getframerate()
        each = 200 / 22050
        self.assertLess(rest_s, 3 * each + 2 * output.GAP_S + 0.01)

    def test_a_voice_that_fails_still_fails_loudly(self):
        class Broken:
            def stream(self, text):
                raise RuntimeError("no voice")
                yield
        sp = output.Speaker(voice=Broken(), play=lambda w: None, enabled=lambda: True,
                            note=lambda m: None)
        with self.assertRaises(RuntimeError):
            sp.say("hi")


class Chirps(unittest.TestCase):
    def test_nothing_checks_the_clock(self):
        sp, played = speaker(True)
        self.assertTrue(sp.chirp("happy"))
        self.assertEqual(len(played), 1)


class AStuckSpeaker(unittest.TestCase):
    """A device that never finishes a sound must not collect a thread for every
    sound asked of it after."""

    def test_the_line_behind_it_is_capped(self):
        stuck, started = threading.Event(), threading.Event()

        def play(wav):
            started.set()
            stuck.wait(10)
        sp = output.Speaker(voice=FakeVoice(), play=play, enabled=lambda: True,
                            note=lambda m: None)

        def mine():
            return [t for t in threading.enumerate()
                    if t.name in ("say-later", "chirp-later")]
        try:
            sp.say_later("one")
            self.assertTrue(started.wait(5))
            for i in range(30):
                (sp.say_later if i % 2 else sp.chirp_later)(
                    "again" if i % 2 else "happy")
            deadline = time.time() + 5
            while len(mine()) > output.MAX_WAITING and time.time() < deadline:
                time.sleep(0.02)
            self.assertLessEqual(len(mine()), output.MAX_WAITING)
            self.assertGreater(sp.dropped, 0)
            self.assertEqual(sp.status()["waiting"], output.MAX_WAITING)
        finally:
            stuck.set()
        deadline = time.time() + 5
        while mine() and time.time() < deadline:
            time.sleep(0.02)
        self.assertEqual(mine(), [])
        self.assertEqual(sp.status()["waiting"], 0)

    def test_a_sound_that_fails_leaves_the_line(self):
        def play(wav):
            raise OSError("device gone")
        sp = output.Speaker(voice=FakeVoice(), play=play, enabled=lambda: True,
                            note=lambda m: None)
        for _ in range(output.MAX_WAITING * 3):
            with self.assertRaises(OSError):
                sp.say("hi")
        self.assertEqual(sp.status()["waiting"], 0)
        self.assertEqual(sp.dropped, 0)


class TheHostUsesIt(unittest.TestCase):
    def test_with_a_voice_a_beep_needs_no_nod(self):
        from avi_bot.dashboard import brain_host as bh
        self.assertIsNone(bh.body_move(None, "neutral", have_speaker=True))


if __name__ == "__main__":
    unittest.main()

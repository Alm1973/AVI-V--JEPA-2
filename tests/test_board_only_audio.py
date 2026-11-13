"""His decision (2026-11-13): the ReSpeaker Lite is V's only microphone and speaker. If
it is missing, V says it has no working speaker or microphone; it never switches to the
laptop's speakers, the laptop's mics, the webcam's mic or Windows' default device."""
import threading
import unittest
from pathlib import Path

try:
    import numpy as np
    from avi_bot.voice import output as output_mod
    from avi_bot.hearing import ear as ear_mod
except ImportError:                        # pragma: no cover
    np = None

from tests.test_mind import BASE, state_mod

ROOT = Path(__file__).resolve().parents[1]


class Voice:
    """A voice that makes one sentence of sound."""

    def stream(self, text):
        class Bit:
            samples, rate, backend = [0.1] * 2205, 22050, "fake"
        yield Bit()


@unittest.skipIf(np is None, "needs numpy")
class NoSpeaker(unittest.TestCase):
    def test_every_sound_fails_with_the_reason(self):
        play = output_mod.no_speaker(ear_mod.NO_BOARD)
        with self.assertRaises(output_mod.NoSpeaker) as e:
            play(output_mod.to_wav([0.0] * 100, 22050))
        self.assertIn("no working speaker", str(e.exception))
        self.assertIn("ReSpeaker Lite", str(e.exception))
        self.assertEqual(play.padded_s, 0.0)
        self.assertEqual(play.missing, ear_mod.NO_BOARD)

    def test_a_line_is_never_counted_as_said(self):
        sounds = []
        sp = output_mod.Speaker(voice=Voice(), play=output_mod.no_speaker(ear_mod.NO_BOARD),
                                enabled=lambda: True, note=lambda m: None,
                                on_sound=lambda on: sounds.append(on))
        with self.assertRaises(output_mod.NoSpeaker):
            sp.say("hello")
        self.assertEqual(sp.said, 0)
        self.assertEqual(sounds, [True, False])          # the echo gate is closed again
        self.assertFalse(sp.playing)

    def test_a_chirp_fails_quietly_with_the_reason_kept(self):
        notes = []
        sp = output_mod.Speaker(voice=Voice(), play=output_mod.no_speaker(ear_mod.NO_BOARD),
                                enabled=lambda: True, note=notes.append)
        sp._safely(sp.say, "hello")
        self.assertIn("no working speaker", sp.last_error)
        self.assertTrue(any("no working speaker" in n for n in notes))


class TheMindIsTold(unittest.TestCase):
    def test_no_speaker_and_no_microphone_are_said(self):
        line = state_mod.describe({"now": BASE, "sound": {"speaker": "the ReSpeaker Lite is not connected",
                                                          "microphone": "the ReSpeaker Lite is not connected"}})
        self.assertIn("you have no working speaker (the ReSpeaker Lite is not connected)", line)
        self.assertIn("he can't hear anything you say", line)
        self.assertIn("you have no working microphone", line)
        self.assertIn("he can still type to you on the page", line)

    def test_working_sound_adds_nothing(self):
        self.assertEqual(state_mod.describe({"now": BASE, "sound": {}}), state_mod.describe({"now": BASE}))


class BodyWiring(unittest.TestCase):
    """server.py can't be imported on the Mac; its wiring is checked in the source."""

    def setUp(self):
        self.src = (ROOT / "avi_bot" / "dashboard" / "server.py").read_text()

    def test_no_fallback_to_windows_default(self):
        body = self.src.split("    def _speaker_play(self):")[1].split("\n    def ")[0]
        self.assertNotIn("winsound_play", body)
        self.assertIn("output_mod.no_speaker(why)", body)
        self.assertIn("self.speaker_missing = why", body)

    def test_a_missing_microphone_says_which(self):
        self.assertIn('"why": "no microphone: " + ear_mod.NO_BOARD', self.src)

    def test_the_mind_and_the_page_are_told(self):
        self.assertIn('"sound": self.sound_devices()}', self.src)
        self.assertIn('"sound": arm.sound_devices(),', self.src)
        self.assertIn('<div id="sound"></div>', self.src)
        self.assertEqual(self.src.count("  showSound(s);\n"), 2)

    def test_nothing_else_in_the_body_plays_to_windows_default(self):
        self.assertEqual(self.src.count("winsound_play"), 0)


if __name__ == "__main__":
    unittest.main()

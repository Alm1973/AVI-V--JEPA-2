"""A switch turned on stays on across a restart."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from avi_bot.dashboard import settings                         # noqa: E402


class Survives(unittest.TestCase):
    def setUp(self):
        self.p = os.path.join(tempfile.mkdtemp(), "s.json")

    def test_nothing_saved_is_empty(self):
        self.assertEqual(settings.load(self.p), {})

    def test_a_switch_is_remembered(self):
        settings.save(self.p, "latents", True)
        self.assertTrue(settings.load(self.p)["latents"])
        settings.save(self.p, "latents", False)
        self.assertFalse(settings.load(self.p)["latents"])

    def test_other_switches_are_kept(self):
        settings.save(self.p, "a", 1)
        settings.save(self.p, "b", 2)
        self.assertEqual(settings.load(self.p), {"a": 1, "b": 2})

    def test_a_broken_file_does_not_stop_startup(self):
        with open(self.p, "w") as f:
            f.write("{not json")
        self.assertEqual(settings.load(self.p), {})


class HearingDebug(unittest.TestCase):
    """His words are kept only while he is deliberately testing."""

    def setUp(self):
        self.p = os.path.join(tempfile.mkdtemp(), "s.json")

    def test_off_by_default(self):
        self.assertFalse(settings.hearing_debug(self.p, now=100.0))

    def test_on_for_fifteen_minutes_then_off_by_itself(self):
        settings.set_hearing_debug(self.p, True, now=100.0)
        self.assertTrue(settings.hearing_debug(self.p, now=100.0 + 899))
        self.assertFalse(settings.hearing_debug(self.p, now=100.0 + 901))
        self.assertIs(settings.load(self.p)["hearing_debug"], False)
        self.assertFalse(settings.hearing_debug(self.p, now=100.0 + 10))

    def test_turned_off_by_hand(self):
        settings.set_hearing_debug(self.p, True, now=100.0)
        settings.set_hearing_debug(self.p, False, now=101.0)
        self.assertFalse(settings.hearing_debug(self.p, now=102.0))

    def test_a_plain_true_in_the_file_still_expires(self):
        settings.save(self.p, "hearing_debug", True)
        self.assertTrue(settings.hearing_debug(self.p, now=500.0))
        self.assertTrue(settings.hearing_debug(self.p, now=500.0 + 899))
        self.assertFalse(settings.hearing_debug(self.p, now=500.0 + 901))

    def test_junk_in_the_file_is_off(self):
        for junk in ("yes", [], {}, None, 0, -5):
            settings.save(self.p, "hearing_debug", junk)
            self.assertFalse(settings.hearing_debug(self.p, now=100.0), junk)


class TheDashboardUsesIt(unittest.TestCase):
    def test_server_restores_and_saves_latents(self):
        src = (Path(__file__).resolve().parents[1]
               / "avi_bot/dashboard/server.py").read_text()
        self.assertIn('settings_mod.load(settings_mod.path()).get("latents")',
                      src)
        self.assertIn('settings_mod.save(settings_mod.path(), "latents"', src)

    def test_server_wires_the_hearing_windows_and_test_mode(self):
        # server.py needs the MSI's modules to import, so this reads the source
        src = (Path(__file__).resolve().parents[1]
               / "avi_bot/dashboard/server.py").read_text()
        for want in ("settings_mod.hearing_debug(settings_mod.path())",
                     "settings_mod.set_hearing_debug(",
                     "said.put_nowait((utt, ear.last_began))",
                     "hearing.hear(samples, began)",
                     "host.ask(text, quick=quick)\n            # A move with no speech",
                     "self.listener.speaking(on, self.speaker_padded_s)"):
            self.assertIn(want, src)


if __name__ == "__main__":
    unittest.main()

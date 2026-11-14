"""Two checks in V's hearing (his go, 2026-11-13), after the chair test with his fan and
music on: the quick model found "hey V" in only 2 of 6 tries, and a sound from the music
20 s after V spoke would have been taken as his reply. Scripted models and synthetic
levels; the numbers are the ones measured in chair tests v2 and v3."""
import unittest

try:
    import numpy as np
except ImportError:                       # pragma: no cover
    np = None

from avi_bot.hearing import ear as ear_mod

HIS = -26.0        # his normal voice at the board (chair tests: -22 to -30 dBFS)
WHISPER = -39.0    # his quietest reply that was heard (v2)
MUSIC = -47.7      # the music's false reply (v3)


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def sound(db, seconds=2.0):
    a = np.full(int(16000 * seconds), round(32768 * 10 ** (db / 20.0)), dtype=np.int16)
    a[1::2] *= -1                         # its RMS is that level
    return a


def model(script):
    """A scripted speech model: each call takes the next (text, how sure)."""
    script = list(script)
    calls = []

    def scored(samples, rate=16000):
        calls.append(len(samples))
        return script.pop(0)

    def plain(samples, rate=16000):
        return scored(samples, rate)[0]
    plain.scored = scored
    plain.calls = calls
    return plain


@unittest.skipIf(np is None, "needs numpy")
class MissedWake(unittest.TestCase):
    def hearing(self, quick, careful):
        self.quick, self.careful, self.clock = model(quick), model(careful), Clock()
        return ear_mod.Hearing(self.quick, self.careful, clock=self.clock)

    def test_the_v3_miss_is_caught_when_the_quick_model_heard_nothing(self):
        h = self.hearing([("", None)], [("Hey V, what time is it?", -0.3)])
        self.assertEqual(h.hear(sound(HIS)), ("command", "what time is it?"))
        self.assertEqual((h.checked, h.recovered, h.woke), (1, 1, 1))

    def test_and_when_it_heard_something_but_was_not_sure(self):
        h = self.hearing([("they be what time is", -1.1)], [("Hey V, what time is it?", -0.4)])
        self.assertEqual(h.hear(sound(HIS)), ("command", "what time is it?"))
        self.assertEqual(h.recovered, 1)

    def test_a_bare_hey_v_opens_the_command_window(self):
        h = self.hearing([("", None)], [("Hey V.", -0.2)])
        self.assertEqual(h.hear(sound(HIS, 1.0)), ("wake", ""))

    def test_clear_talk_the_quick_model_was_sure_of_costs_nothing(self):
        h = self.hearing([("turn the music down", -0.2), ("hey everybody", -0.3)], [])
        self.assertIsNone(h.hear(sound(HIS)))
        self.assertIsNone(h.hear(sound(HIS)))
        self.assertEqual((h.checked, self.careful.calls), (0, []))

    def test_the_careful_model_must_be_sure(self):
        h = self.hearing([("", None)], [("Hey V, what time is it?", -1.3)])
        self.assertIsNone(h.hear(sound(HIS)))
        self.assertEqual((h.checked, h.recovered, h.woke), (1, 0, 0))

    def test_only_a_plain_hey_v_at_the_start_wakes_it(self):
        """Lyrics and talk that sound a bit like it: the ordinary check would take some
        of these ("hey Abby" is a near miss for it), this one takes none."""
        lyrics = ["Hey baby, what time is it?", "Hey Abby, come here.", "Hey bee, oh oh.",
                  "Oh, hey V", "Hey everybody.", "I said hey, V is late", "hey, b"]
        h = self.hearing([("", None)] * len(lyrics), [(t, -0.2) for t in lyrics])
        for text in lyrics:
            self.assertIsNone(h.hear(sound(HIS)), text)
        self.assertEqual((h.checked, h.recovered, h.woke), (len(lyrics), 0, 0))

    def test_a_long_utterance_is_not_rechecked(self):
        h = self.hearing([("", None)], [])
        self.assertIsNone(h.hear(sound(HIS, ear_mod.NEAR_MAX_S + 1)))
        self.assertEqual(h.checked, 0)

    def test_inside_the_reply_window_the_reply_path_decides_once(self):
        h = self.hearing([("", None)], [("Hey V, what time is it?", -0.3)])
        h.spoke()
        self.assertEqual(h.hear(sound(HIS)), ("followup", "what time is it?"))   # as before
        self.assertEqual((h.checked, len(self.careful.calls)), (0, 1))

    def test_a_sound_far_quieter_than_him_is_not_rechecked(self):
        h = self.hearing([("", None)] * 3 + [("", None)],
                         [("Hey V.", -0.2)] * 3)
        for _ in range(3):
            h.hear(sound(HIS, 1.0))
            self.clock.t += 60
        self.assertIsNotNone(h.voice_db())
        self.assertIsNone(h.hear(sound(MUSIC)))
        self.assertEqual(h.checked, 3)            # the three wakes; not the music


@unittest.skipIf(np is None, "needs numpy")
class SureButWrong(unittest.TestCase):
    """Room test (2026-11-13): away from his chair the quick model was sure, and wrong,
    on 6 of 11 of his "hey V"s; the careful model heard every word of all 11."""

    def hearing(self, quick, careful):
        self.quick, self.careful, self.clock = model(quick), model(careful), Clock()
        return ear_mod.Hearing(self.quick, self.careful, clock=self.clock)

    def learn_him(self, h):
        for _ in range(ear_mod.VOICE_MIN):
            self.assertEqual(h.hear(sound(HIS))[0], "command")
            self.clock.t += 120

    def test_the_room_test_miss_is_caught_once_his_level_is_known(self):
        h = self.hearing([("hey V what time is it", -0.2)] * 3 + [("what time is it", -0.3)],
                         [("Hey V, what time is it?", -0.2)] * 3 + [("Hey V, what time is it?", -0.4)])
        self.learn_him(h)
        self.assertEqual(h.hear(sound(-36.0)), ("command", "what time is it?"))    # from his bed
        self.assertEqual((h.checked_sure, h.recovered), (1, 1))

    def test_after_a_restart_the_kept_level_lets_the_first_miss_be_caught(self):
        """Room test 2: his level was relearned from scratch and arrived at the last try."""
        class Kept:
            def levels_db(self):
                return [HIS] * 3
            def vector(self, samples):
                return None
        h = ear_mod.Hearing(model([("what time is it", -0.3)]), model([("Hey V, what time is it?", -0.4)]),
                            clock=Clock(), voice_id=Kept())
        self.assertEqual(h.hear(sound(-36.0)), ("command", "what time is it?"))
        self.assertEqual(h.checked_sure, 1)

    def test_before_his_level_is_known_a_sure_miss_is_not_rechecked(self):
        h = self.hearing([("what time is it", -0.3)], [])
        self.assertIsNone(h.hear(sound(HIS)))
        self.assertEqual(h.checked, 0)

    def test_sure_talk_at_his_level_costs_one_check_and_does_not_wake_it(self):
        h = self.hearing([("hey V what time is it", -0.2)] * 3 + [("turn the music down", -0.2),
                                                                  ("hey everybody", -0.2)],
                         [("Hey V, what time is it?", -0.2)] * 3 + [("Turn the music down.", -0.2),
                                                                    ("Hey everybody.", -0.2)])
        self.learn_him(h)
        self.assertIsNone(h.hear(sound(HIS)))
        self.assertIsNone(h.hear(sound(HIS)))
        self.assertEqual((h.checked_sure, h.recovered, h.woke), (2, 0, 3))

    def test_the_careful_model_must_still_be_sure(self):
        h = self.hearing([("hey V what time is it", -0.2)] * 3 + [("what time is it", -0.3)],
                         [("Hey V, what time is it?", -0.2)] * 3 + [("Hey V, what time is it?", -1.4)])
        self.learn_him(h)
        self.assertIsNone(h.hear(sound(HIS)))

    def test_a_sound_well_under_his_level_is_not_rechecked(self):
        h = self.hearing([("hey V what time is it", -0.2)] * 3 + [("the", -0.2)],
                         [("Hey V, what time is it?", -0.2)] * 3)
        self.learn_him(h)
        self.assertIsNone(h.hear(sound(HIS - ear_mod.RESCUE_NEAR_DB - 1)))
        self.assertEqual(h.checked_sure, 0)

    def test_lyrics_at_his_level_still_do_not_wake_it(self):
        lyrics = ["Hey baby, what time is it?", "Hey bee, oh oh.", "Oh, hey V", "hey, b"]
        h = self.hearing([("hey V what time is it", -0.2)] * 3 + [("la la", -0.2)] * len(lyrics),
                         [("Hey V, what time is it?", -0.2)] * 3 + [(t, -0.2) for t in lyrics])
        self.learn_him(h)
        for _ in lyrics:
            self.assertIsNone(h.hear(sound(HIS)))
        self.assertEqual((h.recovered, h.woke), (0, 3))


@unittest.skipIf(np is None, "needs numpy")
class QuietReplies(unittest.TestCase):
    def hearing(self, quick, careful):
        self.quick, self.careful, self.clock = model(quick), model(careful), Clock()
        return ear_mod.Hearing(self.quick, self.careful, clock=self.clock)

    def learn_him(self, h, n=3, db=HIS):
        for _ in range(n):
            self.assertEqual(h.hear(sound(db)), ("command", "what time is it?"))
            self.clock.t += 120

    def test_his_level_is_learned_from_his_wakes(self):
        h = self.hearing([("hey V what time is it", -0.2)] * 3, [("Hey V, what time is it?", -0.2)] * 3)
        self.assertIsNone(h.voice_db())
        self.learn_him(h)
        self.assertAlmostEqual(h.voice_db(), HIS, delta=0.2)

    def test_the_v3_music_reply_is_dropped_in_the_window(self):
        h = self.hearing([("hey V what time is it", -0.2)] * 3 + [("la la the night", -0.6)],
                         [("Hey V, what time is it?", -0.2)] * 3)
        self.learn_him(h)
        h.spoke()
        self.clock.t += 20                        # 20 s after V spoke, as in v3
        before = len(self.careful.calls)
        self.assertIsNone(h.hear(sound(MUSIC)))
        self.assertEqual(h.too_quiet, 1)
        self.assertEqual(len(self.careful.calls), before)    # not even transcribed

    def test_his_quietest_reply_is_still_heard(self):
        h = self.hearing([("hey V what time is it", -0.2)] * 3 + [("yes please", -0.4)],
                         [("Hey V, what time is it?", -0.2)] * 3 + [("Yes, please.", -0.3)])
        self.learn_him(h)
        h.spoke()
        self.assertEqual(h.hear(sound(WHISPER)), ("followup", "Yes, please."))
        self.assertEqual(h.too_quiet, 0)

    def test_a_dropped_sound_leaves_the_window_as_it_was(self):
        h = self.hearing([("hey V what time is it", -0.2)] * 3 + [("mm", -0.9), ("no thanks", -0.3)],
                         [("Hey V, what time is it?", -0.2)] * 3 + [("No, thanks.", -0.2)])
        self.learn_him(h)
        h.spoke()
        until = h.follow_until
        self.assertIsNone(h.hear(sound(MUSIC)))
        self.assertEqual(h.follow_until, until)
        self.assertEqual(h.hear(sound(HIS)), ("followup", "No, thanks."))

    def test_after_a_bare_hey_v_a_faint_sound_is_not_the_command(self):
        h = self.hearing([("hey V what time is it", -0.2)] * 3 + [("hey V", -0.2), ("", None), ("lamp off", -0.3)],
                         [("Hey V, what time is it?", -0.2)] * 3 + [("Hey V.", -0.2), ("Turn the lamp off.", -0.2)])
        self.learn_him(h)
        self.assertEqual(h.hear(sound(HIS, 1.0)), ("wake", ""))
        self.assertIsNone(h.hear(sound(MUSIC)))
        self.assertEqual(h.hear(sound(HIS)), ("command", "Turn the lamp off."))

    def test_stop_is_never_dropped(self):
        h = self.hearing([("hey V what time is it", -0.2)] * 3 + [("stop", -0.5)],
                         [("Hey V, what time is it?", -0.2)] * 3)
        self.learn_him(h)
        h.spoke()
        self.assertEqual(h.hear(sound(MUSIC))[0], "stop")

    def test_before_his_level_is_known_nothing_is_dropped(self):
        """The limit: until three of his wakes have been heard since the body started,
        a faint sound in the window is still taken as a reply."""
        h = self.hearing([("la la the night", -0.6)], [("La la, the night.", -0.9)])
        h.spoke()
        self.assertEqual(h.hear(sound(MUSIC))[0], "followup")
        self.assertEqual(h.too_quiet, 0)


@unittest.skipIf(np is None, "needs numpy")
class Level(unittest.TestCase):
    def test_level_is_where_it_is_loudest(self):
        a = np.concatenate([sound(-60, 1.0), sound(HIS, 1.0)])
        self.assertAlmostEqual(ear_mod.level_db(a), HIS, delta=0.2)

    def test_the_measured_gaps_against_the_margin(self):
        self.assertLess(HIS - WHISPER, ear_mod.QUIET_REPLY_DB)      # his quietest is kept
        self.assertGreater(HIS - MUSIC, ear_mod.QUIET_REPLY_DB)     # the music is dropped


if __name__ == "__main__":
    unittest.main()

"""Whose voice is it (his go, 2026-11-13). In chair test v4, with his music as loud as
his voice, all 13 music sounds in a reply window would have been taken as his words,
and 3 of 3 bare "hey V"s got the music as their command. Voice vectors here are made up
(a stand-in for the model); the cut-off is the measured one."""
import os
import shutil
import tempfile
import unittest

try:
    import numpy as np
except ImportError:                       # pragma: no cover
    np = None

from avi_bot.hearing import ear as ear_mod
from avi_bot.hearing import voice_id as vid

if np is not None:
    RNG = np.random.default_rng(7)
    HIM, MUSIC, GUEST = (vid.unit(RNG.normal(0, 1, 256)) for _ in range(3))


def near(v, spread=0.25):
    return vid.unit(v + RNG.normal(0, spread / 16, 256))


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def tagged(who, seconds=2.0, db=-26.0):
    """An utterance whose first sample says whose voice it is (the stand-in reads it)."""
    a = np.full(int(16000 * seconds), round(32768 * 10 ** (db / 20.0)), dtype=np.int16)
    a[1::2] *= -1
    a[0] = {"him": 1, "music": 2, "guest": 3}[who]
    return a


class StandIn(vid.VoiceID):
    """VoiceID with the model replaced: a vector near whoever the utterance says."""

    def vector(self, samples):
        return near({1: HIM, 2: MUSIC, 3: GUEST}[int(abs(samples[0]))])


def model(script):
    script = list(script)

    def plain(samples, rate=16000):
        return script.pop(0) if script else ""
    return plain


@unittest.skipIf(np is None, "needs numpy")
class Voiceprint(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "voiceprint-dev.json")
        self.v = vid.VoiceID(lambda f: None, self.path)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_a_first_voice_is_learned_only_with_his_face_in_view(self):
        self.assertFalse(self.v.learn(near(GUEST), his_face=False))
        self.assertTrue(self.v.learn(near(HIM), his_face=True))
        self.assertEqual(self.v.status()["wakes"], 1)

    def test_it_is_used_from_the_third_wake(self):
        for i in range(vid.MIN_PRINT):
            self.assertIsNone(self.v.him(near(HIM)))
            self.v.learn(near(HIM), his_face=True)
        self.assertGreater(self.v.him(near(HIM)), vid.MATCH)
        self.assertLess(self.v.him(near(MUSIC)), vid.MATCH)

    def test_once_it_exists_a_guest_wake_never_joins_it_even_with_his_face_in_view(self):
        for _ in range(vid.MIN_PRINT):
            self.v.learn(near(HIM), his_face=True)
        self.assertFalse(self.v.learn(near(GUEST), his_face=True))
        self.assertTrue(self.v.learn(near(HIM), his_face=False))   # his own: kept anyway

    def test_it_survives_a_restart_and_a_damaged_file_is_not_fatal(self):
        for _ in range(vid.MIN_PRINT):
            self.v.learn(near(HIM), his_face=True)
        again = vid.VoiceID(lambda f: None, self.path)
        self.assertTrue(again.is_him(near(HIM)))
        with open(self.path, "w") as f:
            f.write("{not json")
        self.assertEqual(vid.VoiceID(lambda f: None, self.path).status()["wakes"], 0)

    def test_his_level_is_kept_with_it_and_survives_a_restart(self):
        for db in (-30.0, -32.0, -31.0):
            self.v.learn(near(HIM), his_face=True, level=db)
        self.assertFalse(self.v.learn(near(GUEST), his_face=True, level=-10.0))   # not his
        again = vid.VoiceID(lambda f: None, self.path)
        self.assertEqual(again.levels_db(), [-30.0, -32.0, -31.0])

    def test_hearing_knows_his_level_from_the_first_utterance_after_a_start(self):
        for db in (-30.0, -32.0, -31.0):
            self.v.learn(near(HIM), his_face=True, level=db)
        h = ear_mod.Hearing(lambda s, r: "", lambda s, r: "", voice_id=vid.VoiceID(lambda f: None, self.path))
        self.assertAlmostEqual(h.voice_db(), -31.0)

    def test_an_older_file_without_levels_still_loads(self):
        import json
        with open(self.path, "w") as f:
            json.dump({"wakes": [near(HIM).tolist()] * 3}, f)
        v = vid.VoiceID(lambda f: None, self.path)
        self.assertEqual((v.status()["wakes"], v.levels_db()), (3, []))

    def test_only_the_newest_wakes_are_kept(self):
        for _ in range(vid.KEEP + 5):
            self.v.learn(near(HIM), his_face=True)
        self.assertEqual(self.v.status()["wakes"], vid.KEEP)

    def test_features_put_a_tone_in_the_right_band(self):
        t = np.arange(16000) / 16000.0
        f = vid.features(10000 * np.sin(2 * np.pi * 1000 * t))
        self.assertEqual(f.shape, (98, 80))
        self.assertLess(abs(float(f.mean())), 1e-3)          # mean-normalised
        self.assertIsNone(vid.VoiceID(lambda f: np.ones(256)).vector(np.zeros(4000)))   # too short


@unittest.skipIf(np is None, "needs numpy")
class Hearing(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.voices = StandIn(lambda f: None)
        self.guest = [False]
        self.face = [True]

    def hearing(self, quick, careful):
        return ear_mod.Hearing(model(quick), model(careful), clock=self.clock, voice_id=self.voices,
                               his_face=lambda: self.face[0], guest_here=lambda: self.guest[0])

    def learn_him(self, h, n=vid.MIN_PRINT):
        for _ in range(n):
            self.assertEqual(h.hear(tagged("him"))[0], "command")
            self.clock.t += 120
        self.assertTrue(self.voices.status()["ready"])

    def test_v4_music_in_the_reply_window_is_dropped(self):
        h = self.hearing(["hey V what time is it"] * 3 + ["la la"] * 5,
                         ["Hey V, what time is it?"] * 3)
        self.learn_him(h)
        h.spoke()
        for _ in range(5):
            self.assertIsNone(h.hear(tagged("music", db=-19.0)))   # as loud as him
            self.clock.t += 3
        self.assertEqual(h.not_their_voice, 5)

    def test_his_reply_still_gets_through(self):
        h = self.hearing(["hey V what time is it"] * 3 + ["yes please"],
                         ["Hey V, what time is it?"] * 3 + ["Yes, please."])
        self.learn_him(h)
        h.spoke()
        self.assertEqual(h.hear(tagged("him")), ("followup", "Yes, please."))

    def test_v4_music_after_a_bare_hey_v_is_not_the_command(self):
        h = self.hearing(["hey V what time is it"] * 3 + ["hey V", "la la", "lamp off"],
                         ["Hey V, what time is it?"] * 3 + ["Hey V.", "Turn the lamp off."])
        self.learn_him(h)
        self.assertEqual(h.hear(tagged("him", 1.0)), ("wake", ""))
        self.assertIsNone(h.hear(tagged("music", db=-19.0)))
        self.assertEqual(h.hear(tagged("him")), ("command", "Turn the lamp off."))

    def test_a_guest_who_said_hey_v_can_reply(self):
        h = self.hearing(["hey V what time is it"] * 3 + ["hey V what's your name", "I'm Sam"],
                         ["Hey V, what time is it?"] * 3 + ["Hey V, what's your name?", "I'm Sam."])
        self.learn_him(h)
        self.face[0] = False
        self.assertEqual(h.hear(tagged("guest")), ("command", "what's your name?"))
        h.spoke()
        self.assertEqual(h.hear(tagged("guest")), ("followup", "I'm Sam."))
        self.assertFalse(self.voices.is_him(near(GUEST)))       # not learned as him

    def test_a_guest_in_view_can_answer_v_without_saying_hey_v(self):
        """V greets someone new and asks their name: they answer with no wake word."""
        h = self.hearing(["hey V what time is it"] * 3 + ["I'm Sam"],
                         ["Hey V, what time is it?"] * 3 + ["I'm Sam."])
        self.learn_him(h)
        self.guest[0] = True
        h.spoke()
        self.assertEqual(h.hear(tagged("guest")), ("followup", "I'm Sam."))

    def test_stop_is_never_dropped(self):
        h = self.hearing(["hey V what time is it"] * 3 + ["stop"], ["Hey V, what time is it?"] * 3)
        self.learn_him(h)
        h.spoke()
        self.assertEqual(h.hear(tagged("music"))[0], "stop")

    def test_before_any_voice_is_known_nothing_is_dropped(self):
        h = self.hearing(["la la"], ["La la."])
        h.spoke()
        self.assertEqual(h.hear(tagged("music")), ("followup", "La la."))
        self.assertEqual(h.not_their_voice, 0)

    def test_without_the_model_hearing_is_as_before(self):
        h = ear_mod.Hearing(model(["la la"]), model(["La la."]), clock=self.clock)
        h.spoke()
        self.assertEqual(h.hear(tagged("music")), ("followup", "La la."))

    def test_a_broken_model_never_stops_him_being_heard(self):
        class Broken(StandIn):
            def vector(self, samples):
                raise RuntimeError("onnx went away")
        h = ear_mod.Hearing(model(["hey V what time is it", "yes"]), model(["Hey V, what time is it?", "Yes."]),
                            clock=self.clock, voice_id=Broken(lambda f: None))
        self.assertEqual(h.hear(tagged("him"))[0], "command")
        h.spoke()
        self.assertEqual(h.hear(tagged("him")), ("followup", "Yes."))
        self.assertEqual(h.voice_errors, 2)

    def test_a_guest_wake_does_not_let_music_in(self):
        h = self.hearing(["hey V what time is it"] * 3 + ["hey V what's up", "la la"],
                         ["Hey V, what time is it?"] * 3 + ["Hey V, what's up?"])
        self.learn_him(h)
        self.face[0] = False
        h.hear(tagged("guest"))
        h.spoke()
        self.assertIsNone(h.hear(tagged("music", db=-19.0)))

    def test_an_old_talker_is_forgotten(self):
        h = self.hearing(["hey V what time is it"] * 3 + ["hey V hi", "hello again"],
                         ["Hey V, what time is it?"] * 3 + ["Hey V, hi."])
        self.learn_him(h)
        self.face[0] = False
        h.hear(tagged("guest"))
        self.clock.t += ear_mod.TALKER_S + 1
        h.spoke()
        self.assertIsNone(h.hear(tagged("guest")))


if __name__ == "__main__":
    unittest.main()

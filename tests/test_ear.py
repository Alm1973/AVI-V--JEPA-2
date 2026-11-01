"""The live ear: utterance endpointing and "hey AVI", with scripted models.

The real models (faster-whisper tiny.en and small.en) only run on the MSI
(assistant/hearing_check.py runs them on TTS speech); here the levels are
synthetic and the transcripts scripted, so every boundary is exact.
"""
import io
import sys
import unittest
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

try:
    import numpy as np
    from avi_bot.hearing import ear as ear_mod                # noqa: E402
    from avi_bot.voice import output as output_mod            # noqa: E402
except ImportError:                                           # pragma: no cover
    np = None
from avi_bot.hearing import listener as listener_mod          # noqa: E402
from avi_bot.dashboard import health as health_mod            # noqa: E402

class Echo(unittest.TestCase):
    def test_its_own_words_are_not_him(self):
        said = "What are we watching? Give me a title and I'll be ready."
        self.assertTrue(ear_mod.echo_of("What are we watching?", said))
        self.assertFalse(ear_mod.echo_of("nothing, it's a movie", said))
        self.assertFalse(ear_mod.echo_of("yes", "yes I can"))

    def test_captions_whisper_makes_up_are_not_speech(self):
        for text in ("this video and subscribe!", "Thanks for watching!"):
            self.assertTrue(ear_mod.NOT_SPEECH.search(text), text)
        self.assertFalse(ear_mod.NOT_SPEECH.search("what are you watching?"))


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def frame(level=0):
    f = np.full(1280, level, dtype=np.int16)
    if level:
        f[1::2] = -level             # rms == level
    return f


@unittest.skipIf(np is None, "needs numpy")
class EarTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.listener = listener_mod.Listener(clock=self.clock)
        self.ear = ear_mod.Ear(self.listener)

    def feed(self, frames):
        out = []
        for f in frames:
            got = self.ear.feed(f)
            if got is not None:
                out.append(got)
        return out

    def test_silence_is_not_an_utterance(self):
        self.assertEqual(self.feed([frame(20)] * 200), [])

    def test_speech_ends_on_silence_with_preroll(self):
        got = self.feed([frame(20)] * 30 + [frame(2000)] * 20
                        + [frame(20)] * 30)
        self.assertEqual(len(got), 1)
        n = len(got[0]) // 1280
        pre = ear_mod._frames(ear_mod.PREROLL_S)
        # the pre-roll ends on the START_FRAMES loud frames that opened it
        self.assertEqual(n, pre + 20 - ear_mod.START_FRAMES
                         + ear_mod._frames(ear_mod.END_SILENCE_S))
        quiet = [i for i, f in enumerate(got[0].reshape(-1, 1280))
                 if ear_mod.rms(f) < 100]
        self.assertEqual(quiet[0], 0)            # the "h" of "hey" is kept

    def test_a_click_is_dropped(self):
        self.assertEqual(self.feed([frame(20)] * 30 + [frame(3000)] * 2
                                   + [frame(20)] * 30), [])
        self.assertEqual(self.ear.utterances, 0)

    def test_one_loud_frame_does_not_start_speech(self):
        self.feed([frame(20)] * 30 + [frame(3000)] + [frame(20)])
        self.assertFalse(self.ear.listening)

    def test_endless_talk_is_cut_at_max(self):
        got = self.feed([frame(20)] * 30 + [frame(3000)] * 200)
        n = len(got[0]) // 1280
        self.assertEqual(n, ear_mod._frames(ear_mod.PREROLL_S)
                         + ear_mod._frames(ear_mod.MAX_S))

    def test_two_commands_two_utterances(self):
        one = [frame(2000)] * 10 + [frame(20)] * 15
        self.assertEqual(len(self.feed([frame(20)] * 30 + one + one)), 2)

    def test_echo_gate_blocks_speech_while_avi_speaks(self):
        self.feed([frame(20)] * 30)
        self.listener.speaking(True)
        self.assertEqual(self.feed([frame(2000)] * 10 + [frame(20)] * 15), [])
        self.assertGreater(self.ear.ignored, 0)
        self.listener.speaking(False)
        self.clock.t += 1.0                      # past the echo tail
        self.assertEqual(len(self.feed([frame(2000)] * 10
                                       + [frame(20)] * 15)), 1)

    def test_floor_adapts_to_a_noisy_room(self):
        self.feed([frame(400)] * 400)            # a loud fan
        self.assertGreater(self.ear.threshold(), 1000)
        self.assertEqual(self.feed([frame(400)] * 100), [])
        self.assertEqual(len(self.feed([frame(4000)] * 10
                                       + [frame(400)] * 15)), 1)


@unittest.skipIf(np is None, "needs numpy")
class HearingTest(unittest.TestCase):
    """Which utterances reach the brain. The models are scripted."""

    def setUp(self):
        self.clock = Clock()
        self.spots, self.careful = [], []

    def make(self, rough, careful):
        rough, careful = list(rough), list(careful)

        def spot(s, r):
            self.spots.append(len(s))
            return rough.pop(0)

        def transcribe(s, r):
            self.careful.append(len(s))
            return careful.pop(0)
        return ear_mod.Hearing(spot, transcribe, clock=self.clock)

    def test_command_in_one_breath(self):
        h = self.make(["Hey Avi, look left."], ["Hey AVI, look left."])
        self.assertEqual(h.hear(np.zeros(16000 * 5, np.int16)),
                         ("command", "look left."))
        # the wake check only reads the first SPOT_S seconds
        self.assertEqual(self.spots, [int(ear_mod.SPOT_S * ear_mod.RATE)])
        self.assertEqual(self.careful, [16000 * 5])

    def test_talk_without_the_wake_word_is_dropped_unread(self):
        h = self.make(["I think the weather is nice."], [])
        self.assertIsNone(h.hear(np.zeros(16000, np.int16)))
        self.assertEqual(self.careful, [])       # never transcribed properly
        self.assertEqual(h.woke, 0)

    def test_talk_about_avi_is_not_to_avi(self):
        h = self.make(["Avi is so slow today."], [])
        self.assertIsNone(h.hear(np.zeros(16000, np.int16)))

    def test_bare_wake_then_the_command(self):
        h = self.make(["Hey Avi.", "Do a little dance."],
                      ["Hey Avi.", "Do a little dance."])
        self.assertEqual(h.hear(np.zeros(16000, np.int16)), ("wake", ""))
        self.clock.t += 2.0
        self.assertEqual(h.hear(np.zeros(16000, np.int16)),
                         ("command", "Do a little dance."))

    def test_the_wake_window_closes(self):
        h = self.make(["Hey Avi.", "Do a little dance."], ["Hey Avi."])
        h.hear(np.zeros(16000, np.int16))
        self.clock.t += ear_mod.AWAKE_S + 0.1
        self.assertIsNone(h.hear(np.zeros(16000, np.int16)))

    def test_careful_model_misspells_the_wake_word(self):
        h = self.make(["Hey Avi, what time is it"],
                      ["Hey Abby, what time is it?"])
        self.assertEqual(h.hear(np.zeros(16000, np.int16)),
                         ("command", "what time is it?"))

    def test_stop_needs_no_wake_word_and_no_careful_model(self):
        for words in ("Stop.", "stop it", "Be quiet", "Hey Avi, stop.",
                      "shut up", "stop moving"):
            h = self.make([words], [])
            self.assertEqual(h.hear(np.zeros(16000, np.int16))[0], "stop", words)
        self.assertEqual(self.careful, [])

    def test_talk_that_contains_stop_is_not_a_stop(self):
        h = self.make(["I need to stop by the store on my way home"], [])
        self.assertIsNone(h.hear(np.zeros(16000, np.int16)))

    def test_a_stop_cancels_the_open_windows(self):
        h = self.make(["Stop.", "what about now"], [])
        h.spoke()
        h.awake_until = self.clock() + 5
        h.hear(np.zeros(16000, np.int16))
        self.assertIsNone(h.hear(np.zeros(16000, np.int16)))

    def test_his_reply_right_after_avi_spoke_needs_no_wake_word(self):
        h = self.make(["Sure, go ahead"], ["Sure, go ahead."])
        h.spoke()
        self.clock.t += 3.0
        self.assertEqual(h.hear(np.zeros(16000, np.int16)),
                         ("followup", "Sure, go ahead."))

    def test_the_followup_window_closes_and_opens_once(self):
        h = self.make(["Sure", "Later on"], ["Sure."])
        h.spoke()
        self.clock.t += ear_mod.FOLLOW_S + 1
        self.assertIsNone(h.hear(np.zeros(16000, np.int16)))
        self.assertIsNone(h.hear(np.zeros(16000, np.int16)))

    def test_a_wake_during_the_followup_window_is_a_command(self):
        h = self.make(["Hey Avi, look left"], ["Hey AVI, look left."])
        h.spoke()
        self.assertEqual(h.hear(np.zeros(16000, np.int16)),
                         ("command", "look left."))

    def test_wake_split(self):
        for heard, want in (("Hey AVI, move left.", (True, "move left.")),
                            ("Hey, Avi. What time is it?",
                             (True, "What time is it?")),
                            ("Hey A.V.I. look up", (True, "look up")),
                            ("hey avvy do a dance", (True, "do a dance")),
                            ("Okay Avi turn right", (True, "turn right")),
                            ("Hey Avi.", (True, "")),
                            ("Avi, look up", (False, "")),
                            ("Hey everyone", (False, "")),
                            ("Hey, have you seen it", (False, "")),
                            ("I told Avi hi", (False, ""))):
            self.assertEqual(ear_mod.wake_split(heard), want, heard)


class FakeSD:
    def __init__(self, devices, apis):
        self.devices, self.apis = devices, apis
        self.played = []

    def query_devices(self, i=None):
        return self.devices if i is None else self.devices[i]

    def query_hostapis(self):
        return self.apis

    def play(self, a, rate, device=None):
        self.played.append((len(a), rate, device))

    def wait(self):
        pass


def dev(name, api, i=0, o=0):
    return {"name": name, "hostapi": api, "max_input_channels": i,
            "max_output_channels": o}


@unittest.skipIf(np is None, "needs numpy")
class DeviceTest(unittest.TestCase):
    SD = FakeSD([dev("Microphone (Logi C270)", 0, i=1),
                 dev("Microphone (ReSpeaker Lite)", 1, i=2),
                 dev("Microphone (ReSpeaker Lite)", 0, i=2),
                 dev("Speakers (ReSpeaker Lite)", 0, o=2),
                 dev("Speakers (Realtek)", 0, o=2)],
                [{"name": "MME"}, {"name": "Windows WASAPI"}])

    def test_picks_the_respeaker_on_mme(self):
        self.assertEqual(ear_mod.pick_device(self.SD, "input"), 2)
        self.assertEqual(ear_mod.pick_device(self.SD, "output"), 3)

    def test_without_it_the_laptops_own_mic_and_speakers(self):
        sd = FakeSD([dev("Headset (AirPods)", 0, i=1, o=2),
                     dev("Microphone (Logi C270)", 0, i=1),
                     dev("Microphone Array (Intel Smart Sound)", 0, i=2),
                     dev("Speakers (Realtek(R) Audio)", 0, o=2)],
                    [{"name": "MME"}])
        self.assertEqual(ear_mod.pick_device(sd, "input"), 2)
        self.assertEqual(ear_mod.pick_device(sd, "output"), 3)

    def test_webcam_mic_is_the_last_resort(self):
        sd = FakeSD([dev("Headset (AirPods)", 0, i=1),
                     dev("Microphone (Logi C270)", 0, i=1)],
                    [{"name": "MME"}])
        self.assertEqual(ear_mod.pick_device(sd, "input"), 1)

    def test_none_when_nothing_known_is_plugged_in(self):
        sd = FakeSD([dev("Headset (AirPods)", 0, i=1, o=2)],
                    [{"name": "MME"}])
        self.assertIsNone(ear_mod.pick_device(sd, "input"))
        self.assertIsNone(ear_mod.pick_device(sd, "output"))

    def test_device_play_sends_the_wav_to_that_device(self):
        sd = FakeSD([], [])
        wav = output_mod.to_wav([0.0, 0.5, -0.5] * 100, 22050)
        output_mod.device_play(sd, 5)(wav)
        pad = int(output_mod.TAIL_S * 22050)      # so the end is not cut off
        self.assertEqual(sd.played, [(300 + pad, 22050, 5)])

    def test_from_wav_round_trip(self):
        a, rate = output_mod.from_wav(output_mod.to_wav([0.0, 1.0], 16000))
        self.assertEqual(rate, 16000)
        self.assertEqual(list(a), [0, 32767])


class SpeakerGateTest(unittest.TestCase):
    def test_on_sound_brackets_every_sound(self):
        if np is None:
            self.skipTest("needs numpy")
        events = []

        class Spoken:
            samples, rate, backend = [0.1] * 10, 16000, "piper"

        class Voice:
            def stream(self, text):
                yield Spoken()

        spk = output_mod.Speaker(
            voice=Voice(), enabled=lambda: True,
            play=lambda wav: events.append("play"),
            on_sound=lambda on: events.append(on))
        self.assertTrue(spk.say("hi"))
        self.assertEqual(events, [True, "play", False])

    def test_gate_reopens_when_playback_fails(self):
        if np is None:
            self.skipTest("needs numpy")
        events = []

        def boom(wav):
            raise OSError("device gone")

        class Spoken:
            samples, rate, backend = [0.1] * 10, 16000, "piper"

        class Voice:
            def stream(self, text):
                yield Spoken()

        spk = output_mod.Speaker(voice=Voice(), enabled=lambda: True,
                                 play=boom, on_sound=events.append)
        with self.assertRaises(OSError):
            spk.say("hi")
        self.assertEqual(events, [True, False])


class SpeakerHaltTest(unittest.TestCase):
    def test_halt_stops_the_rest_of_what_it_was_saying(self):
        if np is None:
            self.skipTest("needs numpy")
        played = []

        class Spoken:
            samples, rate, backend = [0.1] * 10, 16000, "piper"

        class Voice:
            def stream(self, text):
                yield Spoken()
                yield Spoken()
                yield Spoken()

        spk = None

        def play(wav):
            played.append(1)
            spk.halt()

        spk = output_mod.Speaker(voice=Voice(), enabled=lambda: True, play=play)
        spk.say("one. two. three.")
        self.assertEqual(len(played), 1)
        self.assertFalse(spk.playing)

    def test_halt_stops_the_device_too(self):
        if np is None:
            self.skipTest("needs numpy")
        stopped = []

        class SD(FakeSD):
            def stop(self):
                stopped.append(1)
        spk = output_mod.Speaker(play=output_mod.device_play(SD([], []), 1))
        spk.halt()
        self.assertEqual(stopped, [1])


class WakeStripTest(unittest.TestCase):
    def test_what_whisper_writes(self):
        for heard, want in (("Hey AVI, move left.", "move left."),
                            ("Hey, Avi. What time is it?",
                             "What time is it?"),
                            ("Hey Avi.", ""),
                            ("I read about Avi", "I read about Avi"),
                            ("move left", "move left")):
            self.assertEqual(listener_mod.strip_wake_word(heard), want,
                             heard)


class HealthTest(unittest.TestCase):
    def test_hearing_reported_and_broken_counts(self):
        h = health_mod.check(0, hearing={"state": "broken", "why": "x"})
        self.assertEqual(h["hearing"]["state"], "broken")
        self.assertIn("hearing", h["summary"])
        h = health_mod.check(0, presence_last_ts=0,
                             hearing={"state": "ok", "heard": 2})
        self.assertEqual(h["hearing"], {"state": "ok", "heard": 2})
        self.assertNotIn("hearing", h["summary"])


if __name__ == "__main__":
    unittest.main()

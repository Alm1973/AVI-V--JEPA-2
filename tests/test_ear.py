"""The live ear: wake word -> utterance endpointing, with a stub wake model.

The real models (openWakeWord, faster-whisper) only run on the MSI
(assistant/hearing_check.py runs them on the TTS fixtures); here the wake
score is a marker in the frame, so every boundary is exact.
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

WAKE = 7          # a frame starting with this value scores 1.0


def frame(level=0, wake=False):
    f = np.full(1280, level, dtype=np.int16)
    if level:
        f[1::2] = -level             # rms == level
    if wake:
        f[0] = WAKE
    return f


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


@unittest.skipIf(np is None, "needs numpy")
class EarTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.listener = listener_mod.Listener(
            detect_wake=lambda f, r: 1.0 if f[0] == WAKE else 0.0,
            clock=self.clock)
        self.woke = []
        self.resets = []
        self.ear = ear_mod.Ear(self.listener,
                               on_wake=lambda: self.woke.append(1),
                               reset_wake=lambda: self.resets.append(1))

    def feed(self, frames):
        out = []
        for f in frames:
            got = self.ear.feed(f)
            if got is not None:
                out.append(got)
        return out

    def test_silence_never_wakes(self):
        self.assertEqual(self.feed([frame(20)] * 200), [])
        self.assertEqual(self.woke, [])

    def test_command_after_wake_ends_on_silence(self):
        quiet = [frame(20)] * 30
        cmd = [frame(2000)] * 20                       # 1.6 s of speech
        got = self.feed(quiet + [frame(20, wake=True)] + cmd
                        + [frame(20)] * 30)
        self.assertEqual(len(got), 1)
        self.assertEqual(self.woke, [1])
        self.assertEqual(self.resets, [1])
        n = len(got[0]) // 1280
        pre = ear_mod._frames(ear_mod.PREROLL_S)
        # pre-roll (ending in the wake frame) + speech + END_SILENCE_S
        self.assertEqual(n, pre + 20 + ear_mod._frames(ear_mod.END_SILENCE_S))

    def test_preroll_keeps_the_words_before_the_wake_frame(self):
        said = [frame(1500)] * 10
        got = self.feed([frame(20)] * 30 + said + [frame(20, wake=True)]
                        + [frame(2000)] * 5 + [frame(20)] * 20)
        x = got[0].reshape(-1, 1280)
        loud = [i for i, f in enumerate(x) if ear_mod.rms(f) > 1000]
        self.assertEqual(loud[:10], list(range(loud[0], loud[0] + 10)))
        self.assertLess(loud[0], ear_mod._frames(ear_mod.PREROLL_S) - 10)

    def test_nobody_speaks_after_wake(self):
        got = self.feed([frame(20)] * 30 + [frame(20, wake=True)]
                        + [frame(20)] * 80)
        self.assertEqual(len(got), 1)
        n = len(got[0]) // 1280
        self.assertEqual(n, ear_mod._frames(ear_mod.PREROLL_S)
                         + ear_mod._frames(ear_mod.START_TIMEOUT_S))

    def test_endless_talk_is_cut_at_max(self):
        got = self.feed([frame(20)] * 30 + [frame(20, wake=True)]
                        + [frame(3000)] * 200)
        n = len(got[0]) // 1280
        self.assertEqual(n, ear_mod._frames(ear_mod.PREROLL_S)
                         + ear_mod._frames(ear_mod.MAX_S))

    def test_refractory_after_an_utterance(self):
        first = self.feed([frame(20)] * 30 + [frame(20, wake=True)]
                          + [frame(2000)] * 5 + [frame(20)] * 10)
        self.assertEqual(len(first), 1)
        # the wake model still high right after: ignored for REFRACTORY_S
        self.feed([frame(20, wake=True)] * 3)
        self.assertEqual(self.woke, [1])
        self.feed([frame(20)] * ear_mod._frames(ear_mod.REFRACTORY_S))
        self.feed([frame(20, wake=True)])
        self.assertEqual(self.woke, [1, 1])

    def test_echo_gate_blocks_wake_while_avi_speaks(self):
        self.listener.speaking(True)
        self.feed([frame(20)] * 10 + [frame(20, wake=True)])
        self.assertEqual(self.woke, [])
        self.assertEqual(self.ear.ignored, 1)
        self.assertEqual(self.listener.ignored, 1)
        self.listener.speaking(False)
        self.clock.t += 1.0                      # past the echo tail
        self.feed([frame(20)] * ear_mod._frames(ear_mod.REFRACTORY_S)
                  + [frame(20, wake=True)])
        self.assertEqual(self.woke, [1])

    def test_floor_adapts_to_a_noisy_room(self):
        self.feed([frame(400)] * 400)            # a loud fan
        self.assertGreater(self.ear.threshold(), 1000)
        got = self.feed([frame(400, wake=True)] + [frame(400)] * 100)
        # the fan alone is not speech: ends at the start timeout
        n = len(got[0]) // 1280
        self.assertEqual(n, ear_mod._frames(ear_mod.PREROLL_S)
                         + ear_mod._frames(ear_mod.START_TIMEOUT_S))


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

    def test_none_when_unplugged(self):
        sd = FakeSD([dev("Speakers (Realtek)", 0, o=2)], [{"name": "MME"}])
        self.assertIsNone(ear_mod.pick_device(sd, "input"))

    def test_device_play_sends_the_wav_to_that_device(self):
        sd = FakeSD([], [])
        wav = output_mod.to_wav([0.0, 0.5, -0.5] * 100, 22050)
        output_mod.device_play(sd, 5)(wav)
        self.assertEqual(sd.played, [(300, 22050, 5)])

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


class WakeStripTest(unittest.TestCase):
    def test_what_whisper_writes(self):
        for heard, want in (("Hey Jarvis, move left.", "move left."),
                            ("Hey, Jarvis. What time is it?",
                             "What time is it?"),
                            ("Jarvis, look up", "look up"),
                            ("hey javis do a dance", "do a dance"),
                            ("Okay Jarvis turn right", "turn right"),
                            ("Hey Jarvis.", ""),
                            ("I read about Jarvis", "I read about Jarvis"),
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

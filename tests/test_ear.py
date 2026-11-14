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

class WhereWhisperRuns(unittest.TestCase):
    def test_the_gpu_when_it_can_and_the_cpu_when_it_cannot(self):
        tried = []

        def whisper(model, device, compute_type):
            tried.append(device)
            if device == "cuda":
                raise RuntimeError("no cublas")
            return device
        self.assertEqual(ear_mod.open_whisper("small.en", whisper, cuda=True), "cpu")
        self.assertEqual(tried, ["cuda", "cpu"])
        self.assertEqual(ear_mod.open_whisper("small.en", lambda m, device, compute_type: device, cuda=True), "cuda")
        self.assertEqual(ear_mod.open_whisper("small.en", lambda m, device, compute_type: device, cuda=False), "cpu")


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

    def test_speech_begun_in_the_echo_tail_keeps_its_first_words(self):
        self.feed([frame(20)] * 30)
        self.listener.speaking(True)
        self.feed([frame(20)] * 5)
        self.listener.speaking(False)             # the tail starts
        self.assertTrue(self.listener.in_tail)
        # he starts talking right away, under the tail; the first frame is marked
        self.assertEqual(self.feed([frame(1500)] + [frame(2000)] * 3), [])
        self.clock.t += 1.0                       # the tail ends
        got = self.feed([frame(2000)] * 6 + [frame(20)] * 15)
        self.assertEqual(len(got), 1)
        self.assertEqual(round(ear_mod.rms(got[0][:1280])), 1500)
        self.assertEqual(self.ear.ignored, 1)     # counted once, not per frame

    def test_its_own_voice_is_still_not_kept_while_it_speaks(self):
        self.feed([frame(20)] * 30)
        self.listener.speaking(True)
        self.feed([frame(2000)] * 6)              # its voice, loud
        self.listener.speaking(False)
        self.clock.t += 1.0
        self.assertEqual(self.feed([frame(20)] * 20), [])   # nothing carried over
        self.assertFalse(self.ear.listening)

    def test_an_utterance_cut_by_avi_is_counted(self):
        self.feed([frame(20)] * 30 + [frame(2000)] * 5)
        self.assertTrue(self.ear.listening)
        self.listener.speaking(True)
        self.feed([frame(2000)])
        self.assertEqual((self.ear.cut, self.ear.ignored), (1, 1))

    def test_clicks_are_counted_and_the_start_time_is_kept(self):
        self.ear = ear_mod.Ear(self.listener, clock=self.clock)
        self.clock.t = 50.0
        self.feed([frame(20)] * 30 + [frame(3000)] * 2 + [frame(20)] * 30)
        self.assertEqual(self.ear.clicks, 1)
        self.clock.t = 60.0
        got = self.feed([frame(2000)] * 10 + [frame(20)] * 15)
        self.assertEqual(len(got), 1)
        self.assertEqual(self.ear.last_began, 60.0)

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
        # the name alone is a near-miss: the careful model checks, hears no "hey"
        h = self.make(["Avi is so slow today."], ["Avi is so slow today."])
        self.assertIsNone(h.hear(np.zeros(16000, np.int16)))
        self.assertEqual(h.woke, 0)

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


WAKES = (
    ("hey Ava, what time is it", "what time is it"),
    ("Hey Abby look left", "look left"),
    ("hey ay vee, do a dance", "do a dance"),
    ("A V I look left", "look left"),
    ("a. v. i. stop that", "stop that"),
    ("hey, Avi turn right", "turn right"),
    ("Hey Avery, what's up", "what's up"),
    ("hey, ABI", ""),
    ("hay avvy", ""),
    ("Hi Avie look up", "look up"),
    ("ok ay vee", ""),
)
NOT_WAKES = (
    "Hey everybody", "have a good one", "hey every time I try", "Hey Eva",
    "hey Ivy", "hey Evie", "hey away from there", "a bee flew in",
    "hey there", "hey, how are you", "hey look at that", "hi everyone",
    "okay so I was thinking", "Avi, look up", "Abby told me about it",
    "Ava is my friend", "hey, I wanted to ask", "have you seen it",
    "hey a lot of people", "I told Avi hi", "hey Amy", "hey above it",
)


@unittest.skipIf(np is None, "needs numpy")
class WakeWordTest(unittest.TestCase):
    def test_how_a_far_mic_mishears_hey_avi(self):
        for heard, rest in WAKES:
            self.assertEqual(ear_mod.wake_split(heard), (True, rest), heard)

    def test_ordinary_talk_does_not_wake_it(self):
        for heard in NOT_WAKES:
            self.assertEqual(ear_mod.wake_split(heard), (False, ""), heard)

    def test_near_misses_are_close_names_not_any_talk(self):
        for heard in ("Avi, look up", "Abby told me", "hey Amy", "Ava is nice"):
            self.assertTrue(ear_mod.wake_near(heard), heard)
        for heard in ("hey everybody", "have a good one", "hey there",
                      "turn left", "hey Dad", "okay so",
                      "hey Abby look"):          # that one is a wake, not near
            self.assertFalse(ear_mod.wake_near(heard), heard)

    def test_fillers(self):
        for text in ("", "um", "Um...", "uh, hmm", "[coughs]", "(sighs) um",
                     "*cough*", "I", "."):
            self.assertTrue(ear_mod.is_filler(text), text)
        for text in ("yes", "no", "ok", "Sure, go ahead", "um, yes"):
            self.assertFalse(ear_mod.is_filler(text), text)


@unittest.skipIf(np is None, "needs numpy")
class HearingMissesTest(unittest.TestCase):
    """The spotter's misses, the windows, and the counts. Models are scripted."""

    def setUp(self):
        self.clock = Clock()
        self.careful = []

    def make(self, rough, careful, **kw):
        rough, careful = list(rough), list(careful)

        def transcribe(s, r):
            self.careful.append(len(s))
            return careful.pop(0)
        return ear_mod.Hearing(lambda s, r: rough.pop(0), transcribe,
                               clock=self.clock, **kw)

    def secs(self, n):
        return np.zeros(int(16000 * n), np.int16)

    def test_a_near_miss_is_rescued_by_the_careful_model(self):
        h = self.make(["Avi, what time is it"], ["Hey AVI, what time is it?"])
        self.assertEqual(h.hear(self.secs(2)), ("command", "what time is it?"))
        self.assertEqual((h.near, h.rescued, h.woke), (1, 1, 1))
        self.assertEqual(self.careful, [32000])          # one careful pass

    def test_a_near_miss_the_careful_model_does_not_confirm(self):
        h = self.make(["Abby told me so"], ["Abby told me so."])
        self.assertIsNone(h.hear(self.secs(2)))
        self.assertEqual((h.near, h.rescued, h.woke), (1, 0, 0))

    def test_a_long_utterance_is_not_reheard(self):
        h = self.make(["Avi, what time is it"], [])
        self.assertIsNone(h.hear(self.secs(ear_mod.NEAR_MAX_S + 1)))
        self.assertEqual((self.careful, h.near), ([], 0))

    def test_ordinary_talk_never_costs_a_careful_pass(self):
        h = self.make(["hey everybody", "have a good one", "turn left"], [])
        for _ in range(3):
            self.assertIsNone(h.hear(self.secs(2)))
        self.assertEqual((self.careful, h.near), ([], 0))

    def test_a_missed_wake_in_the_followup_window_is_one_careful_pass(self):
        h = self.make(["Avi what is that"], ["Hey Abby what is that?"])
        h.spoke()
        self.assertEqual(h.hear(self.secs(2)), ("command", "what is that?"))
        self.assertEqual(len(self.careful), 1)

    def test_the_followup_text_is_reused_not_transcribed_twice(self):
        h = self.make(["Abby told me so"], ["Abby told me so."])
        h.spoke()
        self.assertEqual(h.hear(self.secs(2)), ("followup", "Abby told me so."))
        self.assertEqual(len(self.careful), 1)

    def test_blank_utterances_are_counted(self):
        # A blank one is short and the quick model heard nothing in it, so the careful
        # model is asked once each (2026-11-13); it hears nothing either.
        h = self.make(["", None, "hello"], ["", ""])
        for _ in range(3):
            h.hear(self.secs(1))
        self.assertEqual((h.spotted, h.blank), (3, 2))
        self.assertEqual((h.checked, h.recovered), (2, 0))

    def test_an_um_does_not_use_up_the_followup(self):
        h = self.make(["um", "[coughs]", "sure thing"],
                      ["Um.", "", "Sure thing."])
        h.spoke()
        self.assertIsNone(h.hear(self.secs(1)))
        self.assertIsNone(h.hear(self.secs(1)))
        self.assertEqual(h.hear(self.secs(1)), ("followup", "Sure thing."))
        self.assertEqual(h.fillers, 2)

    def test_the_window_still_ends_on_time_after_an_um(self):
        h = self.make(["um", "sure thing"], ["Um."])
        h.spoke()
        h.hear(self.secs(1))
        self.clock.t += ear_mod.FOLLOW_S + 1
        self.assertIsNone(h.hear(self.secs(1)))

    def test_captions_whisper_invents_do_not_use_it_up_either(self):
        h = self.make(["thanks for watching", "yes"],
                      ["Thanks for watching!", "Yes."])
        h.spoke()
        self.assertIsNone(h.hear(self.secs(1)))
        self.assertEqual(h.hear(self.secs(1)), ("followup", "Yes."))

    # --- the conversation window ------------------------------------------
    def test_a_reply_twenty_seconds_after_avi_spoke_still_needs_no_wake_word(self):
        h = self.make(["sure"], ["Sure."])
        h.spoke()
        self.clock.t += 20.0
        self.assertEqual(h.hear(self.secs(1)), ("followup", "Sure."))

    def test_the_window_is_about_twenty_five_seconds(self):
        self.assertEqual(ear_mod.FOLLOW_S, 25.0)

    def test_avi_answering_starts_the_window_again(self):
        h = self.make(["sure", "and one more thing", "later"],
                      ["Sure.", "And one more thing.", "Later."])
        for _ in range(3):
            h.spoke()
            self.clock.t += ear_mod.FOLLOW_S - 5.0       # nearly out each time
            self.assertEqual(h.hear(self.secs(1))[0], "followup")

    def test_he_can_add_to_what_he_said_before_avi_answers(self):
        h = self.make(["ok then can you start", "tracking me actively"],
                      ["Ok then can you start?", "Tracking me actively."])
        h.spoke()
        self.clock.t += ear_mod.FOLLOW_S - 5.0
        self.assertEqual(h.hear(self.secs(1))[0], "followup")
        self.clock.t += ear_mod.FOLLOW_MORE_S - 2.0      # past the first window
        self.assertEqual(h.hear(self.secs(1))[0], "followup")

    def test_with_someone_in_view_no_wake_word_is_needed(self):
        h = self.make(["what's the weather"], ["What's the weather?"])
        h.seen_someone()
        self.clock.t += 5.0
        self.assertEqual(h.hear(self.secs(1)), ("followup", "What's the weather?"))

    def test_with_nobody_in_view_it_still_is(self):
        h = self.make(["what's the weather"], ["What's the weather?"])
        h.seen_someone()
        self.clock.t += ear_mod.PRESENT_S + 1
        self.assertIsNone(h.hear(self.secs(1)))

    def test_people_talking_cant_hold_the_window_open(self):
        # V said one thing, and then a conversation in the room carried on without it.
        lines = 40
        h = self.make(["and then we went"] * lines, ["And then we went."] * lines)
        h.spoke()
        got = 0
        for _ in range(lines):
            self.clock.t += 5.0
            if h.hear(self.secs(1)):
                got += 1
        self.assertLessEqual(got * 5.0, ear_mod.FOLLOW_CAP_S)

    def test_a_late_reply_after_it_closes_needs_the_wake_word(self):
        h = self.make(["sure"], [])
        h.spoke()
        self.clock.t += ear_mod.FOLLOW_S + 1
        self.assertIsNone(h.hear(self.secs(1)))

    def test_what_he_really_answers_gets_through(self):
        for words in ("Yes.", "No.", "Thanks.", "Sure.", "Okay.", "Go ahead.", "Stop.",
                      "No, I'm good.", "Thank you.", "Not now.", "Nothing.", "Morning.",
                      "What are you watching?", "It was time to go.", "Maybe later.",
                      "Watching a movie."):
            h = self.make(["x"], [words])
            h.spoke()
            got = h.hear(self.secs(1))
            self.assertEqual(got, ("followup", words), words)

    def test_garbage_does_not_count_as_him_talking(self):
        for words in ("Watching!", "watching", "It was time!", "you", "You.", "The end.",
                      "Thanks for watching!", "Thank you for watching.", "Please subscribe",
                      "See you in the next video", "Subtitles by the Amara.org community",
                      "...", "[Music]", "Um."):
            h = self.make(["x"], [words])
            h.spoke()
            self.assertIsNone(h.hear(self.secs(1)), words)
            self.assertEqual(h.fillers, 1, words)

    def test_garbage_leaves_the_window_open_for_what_he_says_next(self):
        h = self.make(["x", "x"], ["Watching!", "Yes."])
        h.spoke()
        self.assertIsNone(h.hear(self.secs(1)))
        self.assertEqual(h.hear(self.secs(1)), ("followup", "Yes."))

    def test_garbage_is_only_judged_where_there_is_a_window(self):
        """Outside one nothing is heard at all; the filter adds no new way in."""
        h = self.make(["watching"], [])
        self.assertIsNone(h.hear(self.secs(1)))
        self.assertEqual(h.fillers, 0)

    def test_the_wake_word_still_gets_a_command_through_whatever_follows_it(self):
        h = self.make(["Hey Avi, you"], ["Hey AVI, watching!"])
        h.spoke()
        self.assertEqual(h.hear(self.secs(1)), ("command", "watching!"))

    def test_the_filter_table(self):
        for text, garbage in (("watching!", True), ("it was time!", True),
                              ("yes", False), ("no", False), ("thanks", False),
                              ("sure", False), ("stop", False), ("okay", False),
                              ("go ahead", False), ("what are you watching", False),
                              ("this video is great", True), ("", False),
                              ("Shhh!", True), ("shh", True), ("sh sh", True),
                              ("shut up", False), ("show me", False)):
            self.assertEqual(ear_mod.not_a_reply(text), garbage, text)

    def test_an_um_after_a_bare_wake_keeps_the_command_window(self):
        h = self.make(["Hey Avi.", "uh", "turn left"],
                      ["Hey Avi.", "Uh.", "Turn left."])
        self.assertEqual(h.hear(self.secs(1)), ("wake", ""))
        self.assertIsNone(h.hear(self.secs(1)))
        self.assertEqual(h.hear(self.secs(1)), ("command", "Turn left."))

    def test_speech_that_began_in_the_window_counts_after_it_closes(self):
        h = self.make(["sure"], ["Sure."])
        h.spoke()
        began = self.clock()
        self.clock.t += ear_mod.FOLLOW_S + 2     # talked, then transcribing
        self.assertEqual(h.hear(self.secs(1), began=began + 8.0),
                         ("followup", "Sure."))

    def test_speech_that_began_after_the_window_does_not(self):
        h = self.make(["sure"], [])
        h.spoke()
        self.clock.t += ear_mod.FOLLOW_S + 2
        self.assertIsNone(h.hear(self.secs(1), began=self.clock() - 0.5))

    def test_a_command_opens_a_window_with_no_sound_at_all(self):
        # a move with no speech: nothing ever calls spoke() from the speaker
        h = self.make(["Hey Avi, look left", "and a bit more"],
                      ["Hey AVI, look left.", "And a bit more."])
        self.assertEqual(h.hear(self.secs(2))[0], "command")
        self.clock.t += 7.0
        self.assertEqual(h.hear(self.secs(1)), ("followup", "And a bit more."))

    def test_a_followup_can_be_followed_up(self):
        h = self.make(["sure", "and again"], ["Sure.", "And again."])
        h.spoke()
        h.hear(self.secs(1))
        self.clock.t += 5.0
        self.assertEqual(h.hear(self.secs(1))[0], "followup")

    def test_a_stop_closes_the_command_window(self):
        h = self.make(["Hey Avi, look left", "stop", "more"],
                      ["Hey AVI, look left."])
        h.hear(self.secs(2))
        h.hear(self.secs(1))
        self.assertIsNone(h.hear(self.secs(1)))

    def test_the_trace_exists_only_while_the_test_mode_is_on(self):
        on = []
        h = self.make(["hello"], [], debug=lambda: bool(on))
        h.hear(self.secs(1))
        self.assertIsNone(h.trace)
        on.append(1)
        h = self.make(["Avi, look"], ["Hey Avi, look."],
                      debug=lambda: bool(on))
        h.hear(self.secs(1))
        self.assertEqual(h.trace, {"spot": "Avi, look",
                                   "careful": "Hey Avi, look.", "got": "command"})
        line = ear_mod.trace_line(h.trace, 0)
        self.assertIn("spot='Avi, look'", line)
        self.assertTrue(line.endswith("-> command\n"))

    def test_nothing_is_kept_when_the_test_mode_is_off(self):
        h = self.make(["private words"], [])
        h.hear(self.secs(1))
        self.assertIsNone(h.trace)
        self.assertNotIn("private words", repr(vars(h)))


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

    def test_without_it_nothing_else_is_used(self):
        """His decision (2026-11-13): the ReSpeaker Lite only. The laptop's mic array,
        the webcam's mic and the laptop's speakers used to be taken instead."""
        sd = FakeSD([dev("Headset (AirPods)", 0, i=1, o=2),
                     dev("Microphone (Logi C270)", 0, i=1),
                     dev("Microphone Array (Intel Smart Sound)", 0, i=2),
                     dev("Speakers (Realtek(R) Audio)", 0, o=2),
                     dev("MSI MAG274R2 (NVIDIA High Definition Audio)", 0, o=2)],
                    [{"name": "MME"}])
        self.assertIsNone(ear_mod.pick_device(sd, "input"))
        self.assertIsNone(ear_mod.pick_device(sd, "output"))

    def test_only_the_board_is_on_either_list(self):
        self.assertEqual(ear_mod.MICS, ("respeaker",))
        self.assertEqual(ear_mod.SPEAKERS, ("respeaker",))

    def test_a_caller_can_still_name_other_devices(self):
        sd = FakeSD([dev("Microphone (Logi C270)", 0, i=1)], [{"name": "MME"}])
        self.assertEqual(ear_mod.pick_device(sd, "input", ("c270",)), 0)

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

    def test_device_play_says_how_much_silence_it_added(self):
        play = output_mod.device_play(FakeSD([], []), 5)
        self.assertEqual(play.padded_s, output_mod.TAIL_S)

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


class MicReportTest(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        import mic_report
        self.mic_report = mic_report

    def test_counts_are_listed_and_no_words_are_needed(self):
        text = "\n".join(self.mic_report.report({
            "state": "ok", "utterances": 24, "woke": 2, "commands": 4,
            "ignored": 75, "blank": 6, "near": 5, "rescued": 1,
            "fillers": 2, "cut": 3, "clicks": 9, "level": 800, "floor": 35}))
        for want in ("ignored", "75", "blank", "near", "rescued", "level",
                     "echo gate", "hearing_debug"):
            self.assertIn(want, text)

    def test_missing_or_off_hearing_still_reports(self):
        self.assertEqual(self.mic_report.report(None), ["hearing: not reported"])
        out = self.mic_report.report({"state": "off", "why": "no microphone"})
        self.assertIn("no microphone", out[0])

    def test_it_asks_the_dashboard_with_the_shared_host(self):
        sent = []

        class Reply:
            def read(self):
                return b'{"hearing": {"state": "ok", "blank": 1}}'

            def __enter__(self):
                return self

            def __exit__(self, *a):
                pass

        mr = self.mic_report
        real_host, real_open = mr._host, mr.urllib.request.urlopen
        mr._host = lambda: "http://robot:8000"
        mr.urllib.request.urlopen = lambda req, timeout=0: (
            sent.append((req.full_url, req.data)) or Reply())
        try:
            self.assertEqual(mr.post("/health"),
                             {"hearing": {"state": "ok", "blank": 1}})
        finally:
            mr._host, mr.urllib.request.urlopen = real_host, real_open
        self.assertEqual(sent, [("http://robot:8000/health", b"{}")])


if __name__ == "__main__":
    unittest.main()


class EchoOfItsOwnVoice(unittest.TestCase):
    def test_his_short_line_sharing_words_with_its_own_is_not_an_echo(self):
        # Dropped as an echo of "...until you're out of bed" (2026-11-07).
        said = "It's 7:02. I'm not stopping until you're out of bed."
        self.assertFalse(ear_mod.echo_of("I'm out of bed, look.", said))
        self.assertTrue(ear_mod.echo_of("until you're out of bed", said))
        self.assertTrue(ear_mod.echo_of("It's 7:02, I'm not stopping until you're out of bed", said))


class ForV(unittest.TestCase):
    """Only words meant for V reach the mind (Phase 0, 2026-11-09)."""
    import re as _re
    NAMES = _re.compile(r"\b(V|AVI|Vee)\b")
    ASKS = _re.compile(r"^\W*(what|can you|look)\b", _re.I)

    def f(self, text, kind="followup", since=None, asked=False, looking=False):
        return ear_mod.for_v(kind, text, since, asked, looking, self.NAMES, self.ASKS)

    def test_rules(self):
        self.assertTrue(self.f("anything", kind="command"))
        self.assertTrue(self.f("thanks V"))
        self.assertTrue(self.f("green", since=5, asked=True))
        self.assertTrue(self.f("sure", since=5, looking=True))
        self.assertTrue(self.f("what time is it", looking=True))
        self.assertFalse(self.f("what time is it"))
        self.assertFalse(self.f("did you see the game", since=17))
        self.assertFalse(self.f("green", since=40, asked=True))
        self.assertFalse(self.f("green", since=-3, asked=True))
        self.assertFalse(self.f("so anyway", looking=True))

    def test_speaking_marks_when_v_finished(self):
        t = [100.0]
        h = ear_mod.Hearing(lambda s, r: "", lambda s, r: "", clock=lambda: t[0])
        self.assertEqual(h.spoke_at, 0.0)
        h.spoke()
        self.assertEqual(h.spoke_at, 100.0)


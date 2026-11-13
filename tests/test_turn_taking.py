"""Turn-taking, first step (his go-ahead, 2026-11-13): the echo gate opens 0.25 s later
(listener.PATH_S), so V does not hear the end of its own line, and what he says right
after V finishes is still heard whole and handed on no later. Synthetic frames on a
fake clock, 80 ms each, laid out the way the ReSpeaker Lite measured: V's sound comes
back on its mic about 0.63 s after the play call, and V's named-device playback adds
0.4 s of silence before the gate is told it stopped."""
import unittest

try:
    import numpy as np
except ImportError:                       # pragma: no cover
    np = None

from avi_bot.hearing import ear as ear_mod
from avi_bot.hearing import listener as listener_mod

FRAME_S = ear_mod.FRAME / ear_mod.RATE    # 0.08 s
QUIET, V_ECHO, HIM_FIRST, HIM = 20, 3000, 1500, 2000


def frame(level):
    f = np.full(ear_mod.FRAME, level, dtype=np.int16)
    if level:
        f[1::2] = -level                  # rms == level
    return f


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def line(echo_after=2, him_at=None, him_frames=10, path_s=listener_mod.PATH_S):
    """One line of V's, then whatever follows. echo_after: frames of V's own sound that
    still arrive after the gate is told V stopped (2 = the measured 0.13 s). him_at: the
    frame (counted from that moment) at which he starts talking, or None.
    Returns (utterances, frame index each was handed on at, the ear)."""
    clock = Clock()
    lis = listener_mod.Listener(clock=clock, path_s=path_s)
    ear = ear_mod.Ear(lis, clock=clock)
    out, at = [], []

    def feed(levels):
        for level in levels:
            got = ear.feed(frame(level))
            if got is not None:
                out.append(got)
                at.append(round(clock.t / FRAME_S))
            clock.t += FRAME_S

    feed([QUIET] * 40)                            # the room, so the floor is learned
    lis.speaking(True)
    feed([V_ECHO] * 30)                           # V's line coming back
    lis.speaking(False, padded_s=0.4)             # as V's named-device playback does
    after = [V_ECHO] * echo_after + [QUIET] * 30
    if him_at is not None:
        for i in range(him_frames):
            after[him_at + i] = HIM_FIRST if i == 0 else HIM
    base = round(clock.t / FRAME_S)
    feed(after)
    return out, [a - base for a in at], ear


@unittest.skipIf(np is None, "needs numpy")
class OwnFinalSyllables(unittest.TestCase):
    def test_the_measured_case_is_not_heard_either_way(self):
        for path in (0.0, listener_mod.PATH_S):
            got, _, _ = line(echo_after=2, path_s=path)
            self.assertEqual(got, [], path)

    def test_a_last_syllable_arriving_late_was_heard_before_and_is_not_now(self):
        """The old gate opened 30 ms before the end of V's line got back. Two frames
        later than measured, the old gate took V's own last syllable for him."""
        old, _, _ = line(echo_after=4, path_s=0.0)
        new, _, ear = line(echo_after=4)
        self.assertEqual(len(old), 1)
        self.assertEqual(new, [])
        self.assertEqual(ear.utterances, 0)

    def test_the_new_gate_holds_up_to_a_quarter_second_more_of_it(self):
        for frames in range(0, 5):                # up to 0.32 s of its own sound after
            got, _, _ = line(echo_after=frames)
            self.assertEqual(got, [], frames)


@unittest.skipIf(np is None, "needs numpy")
class HeardRightAfter(unittest.TestCase):
    def test_he_is_heard_whole_whenever_he_starts_after_v_finished(self):
        """From the moment V's sound stops arriving (frame 2) onwards, his first frame
        is kept and he is heard as one utterance, under the new gate as the old."""
        for start in range(3, 12):                # 0.24 s to 0.88 s after the gate was told
            for path in (0.0, listener_mod.PATH_S):
                got, _, _ = line(him_at=start, path_s=path)
                self.assertEqual(len(got), 1, (start, path))
                levels = [round(ear_mod.rms(got[0][i:i + ear_mod.FRAME]))
                          for i in range(0, len(got[0]), ear_mod.FRAME)]
                self.assertIn(HIM_FIRST, levels, (start, path))

    def test_he_is_answered_no_later(self):
        """The utterance is handed on when he stops talking, not when the gate opened:
        the extra quarter second costs nothing once he has said anything at all."""
        for start in range(3, 12):
            _, old_at, _ = line(him_at=start, path_s=0.0)
            _, new_at, _ = line(him_at=start)
            self.assertEqual(old_at, new_at, start)

    def test_a_very_short_answer_right_after_is_kept_too(self):
        got, _, _ = line(him_at=3, him_frames=4)  # "yes", 0.32 s, straight after V
        self.assertEqual(len(got), 1)

    def test_starting_while_v_still_sounds_is_not_heard_from_its_start(self):
        """Talking over V is not part of this step: what he says while V's own sound is
        still arriving is lost from its start, as before."""
        got, _, _ = line(echo_after=2, him_at=0, him_frames=12)
        self.assertEqual(len(got), 1)
        levels = [round(ear_mod.rms(got[0][i:i + ear_mod.FRAME]))
                  for i in range(0, len(got[0]), ear_mod.FRAME)]
        self.assertNotIn(HIM_FIRST, levels)


if __name__ == "__main__":
    unittest.main()

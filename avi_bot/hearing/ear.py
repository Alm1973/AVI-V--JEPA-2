"""Live hearing: the mic -> "hey AVI" -> one command -> text.

THE WAKE WORD IS HEARD BY SPEECH RECOGNITION, NOT A WAKE MODEL
He wants "hey AVI". openWakeWord has no pretrained "hey AVI", and training
one means thousands of synthetic clips and a long GPU run on a card that is
already full. So the wake word is spotted the way a person would: every
stretch of speech is transcribed by a small fast model (tiny.en, ~0.2 s on
the CPU for a few seconds of audio), and only one that STARTS with "hey AVI"
goes on. That one is transcribed again by the accurate model (small.en),
and everything after the wake word is the command.

What is said without "hey AVI" is dropped right there: not logged, not
kept, not sent anywhere. The mic is in his room.

THE PIECES
- Ear cuts the stream into utterances: speech start (energy over an
  adaptive floor, two frames in a row) to END_SILENCE_S of quiet, with a
  short pre-roll so the "h" of "hey" is not clipped. Counted in frames, not
  wall time, so the tests are exact.
- Hearing decides what an utterance is: nothing, a stop, a bare wake ("hey
  AVI" and a pause: the next utterance within AWAKE_S is the command, no wake
  word needed), a command, or a follow-up (his answer right after AVI spoke,
  which needs no wake word either).
- A stop works with no wake word and no model: the fast transcript alone
  decides, so "stop" can't wait on the cloud. The off switch is not up to AVI.
- The echo gate (listener.deaf) stops an utterance from starting while AVI
  is making sound. On the laptop's mic and speakers that gate is all there
  is; a ReSpeaker adds its own echo canceller, because AVI's voice then
  plays through the same board.
"""
import collections
import re
import time

import numpy as np

from avi_bot.hearing.listener import HEY_AVI

RATE = 16000
FRAME = 1280                 # 80 ms
PREROLL_S = 0.4
START_FRAMES = 2             # loud frames in a row that start speech
MIN_VOICED_S = 0.25          # shorter is a click or a cough
END_SILENCE_S = 0.8
MAX_S = 8.0
# int16 units; a floor under the adaptive one. It was 300, set for the ReSpeaker. On the
# laptop mic his normal voice peaks around 1100-2600 over a noise floor of about 35, so
# its RMS rarely reached 300 and whole sentences were never noticed (2026-11-01).
MIN_SPEECH_RMS = 90.0
SPEECH_OVER_FLOOR = 3.0
TARGET_PEAK = 0.5            # what a utterance is scaled to before transcribing
MAX_GAIN = 12.0
SPOT_S = 3.0                 # the wake word is in the first seconds
AWAKE_S = 6.0                # after a bare "hey AVI", the command window
FOLLOW_S = 10.0              # after AVI speaks, his reply needs no wake word
STOP_MAX_WORDS = 5           # longer is talk that happens to contain "stop"
SPOT_MODEL = "tiny.en"
ASR_MODEL = "small.en"
MICS = ("respeaker", "microphone array", "c270")
SPEAKERS = ("respeaker", "realtek")

# "Stop", "AVI stop", "stop it", "stop moving", "be quiet", "shut up".
STOP_WORDS = re.compile(
    r"\b(?:stop|shut up|be quiet|quiet|enough|halt|freeze)\b", re.I)


def is_stop(text):
    """A short utterance that is a command to stop, wake word or not."""
    text = (text or "").strip()
    return bool(text and len(text.split()) <= STOP_MAX_WORDS
                and STOP_WORDS.search(text))


def wake_split(text):
    """'Hey AVI, look left.' -> (True, 'look left.'); no wake -> (False, '')."""
    m = HEY_AVI.match(text or "")
    if not m:
        return False, ""
    return True, text[m.end():].strip()


def _frames(seconds):
    return max(1, int(round(seconds * RATE / FRAME)))


def rms(frame):
    x = np.asarray(frame, dtype=np.float32)
    return float(np.sqrt((x * x).mean())) if x.size else 0.0


# What Whisper writes for noise and for videos in the room, learned from its
# training captions. Never a reply to AVI.
NOT_SPEECH = re.compile(r"\b(for watching|subscribe|this video|see you (in the )?next)\b", re.I)
ECHO_WINDOW_S = 20.0


def echo_of(heard, said):
    """Is this AVI's own voice coming back through the mic? Most of the words
    heard are words it just said."""
    words = re.findall(r"[a-z']+", (heard or "").lower())
    spoken = set(re.findall(r"[a-z']+", (said or "").lower()))
    return len(words) >= 2 and sum(w in spoken for w in words) / len(words) >= 0.75


class Ear:
    """Utterances out of a stream of FRAME-sized int16 chunks."""

    def __init__(self, listener=None):
        self.listener = listener
        self.pre = collections.deque(maxlen=_frames(PREROLL_S))
        self.buf = None
        self.floor = None
        self.loud = 0
        self.utterances = 0
        self.ignored = 0             # speech starts dropped by the echo gate

    def threshold(self):
        return max(MIN_SPEECH_RMS, SPEECH_OVER_FLOOR * (self.floor or 0.0))

    def _track_floor(self, level):
        # Up slowly (talk barely moves it), down fast. Always tracked: gated
        # on "below the threshold", a fan louder than MIN_SPEECH_RMS from the
        # first frame never became the floor and counted as speech forever.
        if self.floor is None:
            self.floor = level
        elif level < self.floor:
            self.floor = 0.9 * self.floor + 0.1 * level
        else:
            self.floor = 0.999 * self.floor + 0.001 * level

    @property
    def listening(self):
        return self.buf is not None

    def feed(self, frame):
        """One FRAME of int16 mono. Returns a finished utterance or None."""
        frame = np.asarray(frame, dtype=np.int16)
        level = rms(frame)
        loud = level >= self.threshold()
        if self.buf is None:
            self.pre.append(frame)
            self.loud = self.loud + 1 if loud else 0
            self._track_floor(level)
            if self.loud < START_FRAMES:
                return None
            if self.listener is not None and self.listener.deaf:
                self.ignored += 1
                self.loud = 0
                return None
            self.buf = list(self.pre)
            self.voiced = self.loud
            self.silent = 0
            self.loud = 0
            return None
        if self.listener is not None and self.listener.deaf:
            # AVI started talking over this, so the rest would be its own voice.
            self.buf = None
            self.pre.clear()
            self.ignored += 1
            return None
        self.buf.append(frame)
        if loud:
            self.voiced += 1
            self.silent = 0
        else:
            self.silent += 1
        if (self.silent < _frames(END_SILENCE_S)
                and len(self.buf) < _frames(PREROLL_S) + _frames(MAX_S)):
            return None
        out, voiced = np.concatenate(self.buf), self.voiced
        self.buf = None
        self.pre.clear()
        if voiced < _frames(MIN_VOICED_S):
            return None
        self.utterances += 1
        return out


class Hearing:
    """An utterance -> ("stop", text), ("command", text), ("followup", text),
    ("wake", "") or None."""

    def __init__(self, spot, transcribe, clock=time.time, awake_s=AWAKE_S):
        self.spot = spot                  # (samples, rate) -> rough text
        self.transcribe = transcribe      # (samples, rate) -> careful text
        self.clock = clock
        self.awake_s = awake_s
        self.awake_until = 0.0
        self.follow_until = 0.0
        self.spotted = 0                  # utterances checked for the wake
        self.woke = 0

    def spoke(self, follow_s=FOLLOW_S):
        """AVI just finished speaking: his next words may be the reply."""
        self.follow_until = self.clock() + follow_s

    def _careful(self, samples):
        text = (self.transcribe(samples, RATE) or "").strip()
        woke, rest = wake_split(text)
        return rest if woke else text

    def hear(self, samples):
        self.spotted += 1
        rough = self.spot(samples[:int(SPOT_S * RATE)], RATE) or ""
        if is_stop(rough) or is_stop(wake_split(rough)[1]):
            self.awake_until = self.follow_until = 0.0
            return ("stop", rough.strip())
        now = self.clock()
        if now < self.awake_until:
            # Right after a bare "hey AVI": this is the command.
            self.awake_until = 0.0
            text = self._careful(samples)
            return ("command", text) if text else None
        if wake_split(rough)[0]:
            self.woke += 1
            self.follow_until = 0.0
            text = (self.transcribe(samples, RATE) or "").strip()
            woke, rest = wake_split(text)
            if not woke:
                # The careful model heard the wake word differently ("Hey,
                # everybody"); the fast one already placed it at the start.
                rest = " ".join(text.split()[2:])
            if not rest:
                self.awake_until = now + self.awake_s
                return ("wake", "")
            return ("command", rest)
        if now < self.follow_until:
            self.follow_until = 0.0
            text = self._careful(samples)
            return ("followup", text) if text and not NOT_SPEECH.search(text) else None
        return None                       # not for AVI: dropped, unlogged


# --- the real devices and models (MSI only; imported lazily) -------------

def pick_device(sd, kind, names=None):
    """The best device's index for "input" or "output", or None.

    names is in order of preference. The ReSpeaker comes first so a new
    board takes over by being plugged in. Without it (the first one burned
    out, 2026-10-30) it is the laptop's own mic and speakers, by name: the
    Windows default can be a Bluetooth headset that is not even in the room.

    MME first within a name: Windows resamples there, so any rate works.
    """
    names = names or (MICS if kind == "input" else SPEAKERS)
    key = "max_input_channels" if kind == "input" else "max_output_channels"
    apis = sd.query_hostapis()
    devices = list(sd.query_devices())
    for name in names:
        found = [(0 if apis[d["hostapi"]]["name"] == "MME" else 1, i)
                 for i, d in enumerate(devices)
                 if name in d["name"].lower() and d[key] > 0]
        if found:
            return min(found)[1]
    return None


def load_asr(model=ASR_MODEL, hint=None):
    """faster-whisper on the CPU: the GPU's 6 GB already hold V-JEPA and
    the detector, and a short command takes about a second on the CPU.

    hint: words to bias toward ("Hey AVI"). Safe because the bias cannot
    wake AVI by itself: the spotter's text must still match HEY_AVI, and
    the careful model only runs once the spotter has. Without it on the
    careful model, "Hey A.V.I., what time is it?" came out "Hey AV, High,
    what time is it?" and the command started with "High".
    """
    from faster_whisper import WhisperModel
    m = WhisperModel(model, device="cpu", compute_type="int8")

    def transcribe(samples, rate=RATE):
        audio = np.asarray(samples, dtype=np.float32) / 32768.0
        # A quiet mic gives Whisper little to go on. Bring speech up, within reason.
        peak = float(np.abs(audio).max()) if audio.size else 0.0
        if peak > 0.0:
            audio = audio * min(TARGET_PEAK / peak, MAX_GAIN)
        segments, _ = m.transcribe(audio, language="en", beam_size=1,
                                   vad_filter=True, hotwords=hint,
                                   condition_on_previous_text=False)
        return " ".join(s.text.strip() for s in segments
                        if s.no_speech_prob < 0.6 and s.avg_logprob > -1.5).strip()
    return transcribe

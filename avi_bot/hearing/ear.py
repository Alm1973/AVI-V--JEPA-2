"""Live hearing: the ReSpeaker mic -> wake word -> one command -> text.

listener.py was written before the hardware arrived and takes whole clips:
detect the wake word on a clip, transcribe the same clip. A live mic is a
stream, and the command comes AFTER the wake word, so the clip that holds the
wake word is not the clip that holds the command. The Ear is the missing
half: it scores every 80 ms frame for the wake word and, once it fires,
collects the command until he stops talking, then hands the whole utterance
to the transcriber.

THE PRE-ROLL. openWakeWord fires a few frames after "Jarvis" ends. Said in
one breath, "hey jarvis what time is it" has "what" under way by then, so the
utterance starts PREROLL_S back and the transcript keeps the wake word, which
strip_wake_word then removes. Losing the first word of a command is worse
than transcribing two extra ones.

ENDPOINTING is energy against an adaptive floor, counted in frames, not wall
time, so the tests are exact and a stalled stream cannot end an utterance
early. Speech that never starts ends after START_TIMEOUT_S; speech that never
stops ends at MAX_S.

The echo gate (listener.deaf) only blocks the WAKE WORD while AVI is making
sound; the ReSpeaker's own echo cancellation handles the rest, because AVI's
voice plays through the same board.

Nothing is written to disk. The mic is in his room.
"""
import collections

import numpy as np

RATE = 16000
FRAME = 1280                 # 80 ms: openWakeWord's step
PREROLL_S = 1.5
START_TIMEOUT_S = 4.0        # woke, then nobody spoke
END_SILENCE_S = 0.8
MAX_S = 8.0
REFRACTORY_S = 1.0           # the wake model stays high for a few frames
MIN_SPEECH_RMS = 300.0       # int16 units; a floor under the adaptive one
SPEECH_OVER_FLOOR = 3.0
ASR_MODEL = "small.en"


def _frames(seconds):
    return max(1, int(round(seconds * RATE / FRAME)))


def rms(frame):
    x = np.asarray(frame, dtype=np.float32)
    return float(np.sqrt((x * x).mean())) if x.size else 0.0


class Ear:
    def __init__(self, listener, on_wake=None, reset_wake=None):
        self.listener = listener
        self.on_wake = on_wake
        self.reset_wake = reset_wake
        self.pre = collections.deque(maxlen=_frames(PREROLL_S))
        self.buf = None
        self.floor = None
        self.quiet = 0               # refractory frames left
        self.woke = 0
        self.ignored = 0             # wake words heard while AVI spoke
        self.last_score = 0.0

    def threshold(self):
        return max(MIN_SPEECH_RMS, SPEECH_OVER_FLOOR * (self.floor or 0.0))

    def _track_floor(self, level):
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
        if self.buf is None:
            return self._idle(frame, level)
        self.buf.append(frame)
        self.n += 1
        if level >= self.threshold():
            self.spoke = True
            self.silent = 0
        else:
            self.silent += 1
        done = (self.n >= _frames(MAX_S)
                or (not self.spoke and self.n >= _frames(START_TIMEOUT_S))
                or (self.spoke and self.silent >= _frames(END_SILENCE_S)))
        if not done:
            return None
        out = np.concatenate(self.buf)
        self.buf = None
        self.pre.clear()
        self.quiet = _frames(REFRACTORY_S)
        if self.reset_wake is not None:
            self.reset_wake()
        return out

    def _idle(self, frame, level):
        self.pre.append(frame)
        # Always tracked: gated on "below the threshold", a fan louder than
        # MIN_SPEECH_RMS from the first frame never became the floor and
        # counted as speech forever. Up is slow (talk without the wake word
        # barely moves it), down is fast.
        self._track_floor(level)
        # Scored even when it will be ignored: the wake model keeps a
        # running feature window, and gaps in it make the next score wrong.
        score = float(self.listener.detect_wake(frame, RATE) or 0.0)
        self.last_score = score
        if self.quiet:
            self.quiet -= 1
            return None
        if score < self.listener.wake_threshold:
            return None
        if self.listener.deaf:
            self.ignored += 1
            self.listener.ignored += 1
            self.quiet = _frames(REFRACTORY_S)
            return None
        self.woke += 1
        self.buf = list(self.pre)
        self.n = 0
        self.spoke = False
        self.silent = 0
        if self.on_wake is not None:
            self.on_wake()
        return None


# --- the real devices and models (MSI only; imported lazily) -------------

def pick_device(sd, kind, name="respeaker"):
    """The ReSpeaker's index for "input" or "output", or None.

    MME first: Windows resamples there, so any rate works, and its 31
    character name limit still fits "Microphone (ReSpeaker Lite)".
    """
    key = "max_input_channels" if kind == "input" else "max_output_channels"
    apis = sd.query_hostapis()
    found = []
    for i, d in enumerate(sd.query_devices()):
        if name in d["name"].lower() and d[key] > 0:
            api = apis[d["hostapi"]]["name"]
            found.append((0 if api == "MME" else 1, i))
    return min(found)[1] if found else None


class WakeWord:
    """openWakeWord's pretrained "hey jarvis", ONNX on the CPU."""

    def __init__(self, name="hey_jarvis"):
        import openwakeword.utils
        from openwakeword.model import Model
        try:
            self.model = Model(wakeword_models=[name],
                               inference_framework="onnx")
        except Exception:
            # First run: the models are a download, a few MB, once.
            openwakeword.utils.download_models(model_names=[name])
            self.model = Model(wakeword_models=[name],
                               inference_framework="onnx")

    def __call__(self, frame, rate=RATE):
        scores = self.model.predict(np.asarray(frame, dtype=np.int16))
        return max(scores.values()) if scores else 0.0

    def reset(self):
        self.model.reset()


def load_wake():
    return WakeWord()


def load_asr(model=ASR_MODEL):
    """faster-whisper on the CPU: the GPU's 6 GB already hold V-JEPA and
    the detector, and a short command takes about a second on the CPU."""
    from faster_whisper import WhisperModel
    m = WhisperModel(model, device="cpu", compute_type="int8")

    def transcribe(samples, rate=RATE):
        audio = np.asarray(samples, dtype=np.float32) / 32768.0
        segments, _ = m.transcribe(audio, language="en", beam_size=1,
                                   vad_filter=True,
                                   condition_on_previous_text=False)
        return " ".join(s.text.strip() for s in segments
                        if s.no_speech_prob < 0.6).strip()
    return transcribe

"""V's voice and chirps, out of a real speaker.

The voice (tts.py, Piper, measured 26x faster than real time on the MSI) and
the chirp language (beeps.py) both existed and produced audio that went
nowhere: nothing played it. The robot's own speakers land Thursday, but the
MSI has speakers today, and Windows can play a WAV from memory with the
standard library (winsound), so nothing has to be installed.

OFF unless switched on (dashboard-settings.json "speak"): a laptop that
starts talking in his room is his call. When on, when to make a sound is up to
V: nothing here checks the clock.
"""
import io
import queue
import threading
import time
import wave

import numpy as np


TAIL_S = 0.4       # silence after each sound on a named device
MAX_WAITING = 4    # sounds in line behind the one playing; more are dropped


def to_wav(samples, rate):
    """float samples in [-1, 1] -> 16-bit mono WAV bytes."""
    a = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0)
    pcm = (a * 32767.0).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(rate))
        w.writeframes(pcm)
    return buf.getvalue()


def winsound_play(wav_bytes):
    """Blocking playback from memory. Windows only, standard library."""
    import winsound
    winsound.PlaySound(wav_bytes, winsound.SND_MEMORY)


class NoSpeaker(RuntimeError):
    """There is no approved speaker to play to."""


def no_speaker(why):
    """A player for when there is no approved speaker: every sound fails, with why, so
    nothing is counted as said and nothing goes to another device (his decision,
    2026-11-13: V says it has no working speaker rather than use the laptop's)."""
    def play(wav_bytes):
        raise NoSpeaker(f"no working speaker: {why}")
    play.padded_s = 0.0
    play.missing = why
    return play


def from_wav(wav_bytes):
    """16-bit WAV bytes -> (int16 array, rate)."""
    with wave.open(io.BytesIO(wav_bytes), "rb") as w:
        rate = w.getframerate()
        a = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
        if w.getnchannels() > 1:
            a = a.reshape(-1, w.getnchannels())
    return a, rate


GAP_S = 0.15       # between sentences played as one sound, like a breath


def _joined(spoken):
    """Sentences as few sounds as their rates allow, a short breath between them."""
    out = []
    for sp in spoken:
        samples = np.asarray(sp.samples, dtype=np.float32).reshape(-1)
        if out and out[-1][1] == sp.rate:
            gap = np.zeros(int(GAP_S * sp.rate), dtype=np.float32)
            out[-1] = (np.concatenate([out[-1][0], gap, samples]), sp.rate)
        else:
            out.append((samples, sp.rate))
    return out


def device_play(sd, device):
    """Blocking playback to one named device, not Windows' default.

    The voice must go out through the ReSpeaker: its echo canceller only
    removes what it played itself, so a voice from the laptop speakers would
    be heard as a command.
    """
    def play(wav_bytes):
        a, rate = from_wav(wav_bytes)
        # Closing the stream drops what the driver has not played yet: "10:32"
        # ended at the start of "two" (2026-10-31). The padding is what gets
        # dropped instead.
        tail = np.zeros((int(TAIL_S * rate),) + a.shape[1:], dtype=a.dtype)
        sd.play(np.concatenate([a, tail]), rate, device=device)
        sd.wait()
    play.stop = getattr(sd, "stop", None)
    play.padded_s = TAIL_S          # the echo gate counts this as tail already
    return play


class Speaker:
    def status(self):
        """For /health: on/off, which voice spoke last, how often, errors."""
        return {"on": bool(self.enabled()), "backend": self.last_backend,
                "said": self.said, "error": self.last_error,
                "waiting": self._waiting, "dropped": self.dropped}

    def __init__(self, voice=None, play=winsound_play, enabled=lambda: False,
                 note=print, on_sound=None):
        self.voice = voice
        self.play = play
        self.enabled = enabled
        self.note = note
        # on_sound(True/False) around every sound: the listener's echo gate.
        self.on_sound = on_sound
        self.playing = False
        self.halted = 0              # bumped by halt(): stops a sentence stream
        # One sound at a time; a chirp must not talk over a sentence.
        self._lock = threading.Lock()
        # Each sound waiting for that lock is a thread. If a device stops
        # finishing, the line is capped instead of growing a thread per sound.
        self._line = threading.Lock()
        self._waiting = 0
        self.dropped = 0
        # For /health: with speech on and nothing logged, a voice that had
        # quietly fallen back to Silent looked exactly like a working one.
        self.said = 0
        self.last_text, self.last_at = "", 0.0
        self.last_backend = None
        self.last_error = None

    def say(self, text, on_sentence=None):
        """Speak, sentence by sentence. Returns True if anything played. on_sentence(i,
        seconds) is told as each one starts, so the body can move with the words."""
        if not text or not self.enabled() or self.voice is None:
            return False
        if not self._join_line():
            return False
        played = False
        self.last_text, self.last_at = text, time.time()
        try:
            with self._lock:
                halted = self.halted
                # The next sentences are made while the first plays, and play as one
                # sound: one at a time, each made after the last ended and padded with
                # silence, left 1-2 s gaps, and he thought it was done and started
                # talking (2026-11-06).
                ahead = queue.Queue()

                def make():
                    try:
                        for spoken in self.voice.stream(text):
                            if self.halted != halted:
                                break
                            ahead.put(spoken)
                    except Exception as exc:
                        ahead.put(exc)
                    finally:
                        ahead.put(None)
                threading.Thread(target=make, name="voice-ahead", daemon=True).start()

                def take():
                    got = ahead.get()
                    if isinstance(got, Exception):
                        raise got
                    return got

                n_sentence = 0
                first = take()
                while first is not None and not first.samples:
                    first = take()
                if first is not None and self.halted == halted:
                    self.last_backend = getattr(first, "backend", None)
                    self._sentence(on_sentence, 0, first.samples, first.rate)
                    self._play(to_wav(first.samples, first.rate))
                    played, n_sentence = True, 1
                    rest = []
                    while True:
                        got = take()
                        if got is None:
                            break
                        if got.samples:
                            rest.append(got)
                    if rest and self.halted == halted:
                        for chunk, rate in _joined(rest):
                            self._sentence(on_sentence, n_sentence, chunk, rate)
                            n_sentence += 1
                            self._play(to_wav(chunk, rate))
        finally:
            self._leave_line()
        if played:
            self.said += 1
        return played

    @staticmethod
    def _sentence(on_sentence, i, samples, rate):
        if on_sentence is not None:
            try:
                on_sentence(i, len(samples) / float(rate))
            except Exception:
                pass

    def chirp(self, emotion):
        """The beep for an emotion. Returns True if it played."""
        from avi_bot.voice import beeps
        if not self.enabled():
            return False
        name = beeps.for_emotion(emotion)
        if name is None:
            return False
        if not self._join_line():
            return False
        try:
            with self._lock:
                self._play(to_wav(beeps.render(name), beeps.SR))
        finally:
            self._leave_line()
        return True

    def _join_line(self):
        with self._line:
            if self._waiting >= MAX_WAITING:
                self.dropped += 1
                return False
            self._waiting += 1
            return True

    def _leave_line(self):
        with self._line:
            self._waiting -= 1

    def halt(self):
        """Stop now: the sound playing, and the rest of what it was saying."""
        self.halted += 1
        stop = getattr(self.play, "stop", None)
        if stop is not None:
            stop()

    def _play(self, wav_bytes):
        self.playing = True
        if self.on_sound is not None:
            self.on_sound(True)
        try:
            self.play(wav_bytes)
        finally:
            self.playing = False
            if self.on_sound is not None:
                self.on_sound(False)

    def say_later(self, text):
        """Speak without holding up the caller (an HTTP reply, a tick)."""
        threading.Thread(target=self._safely, args=(self.say, text),
                         name="say-later", daemon=True).start()

    def chirp_later(self, emotion):
        threading.Thread(target=self._safely, args=(self.chirp, emotion),
                         name="chirp-later", daemon=True).start()

    def _safely(self, fn, arg):
        try:
            fn(arg)
        except Exception as exc:
            self.last_error = repr(exc)[:160]
            self.note(f"speaker: {exc!r}")

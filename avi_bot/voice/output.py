"""AVI's voice and chirps, out of a real speaker.

The voice (tts.py, Piper, measured 26x faster than real time on the MSI) and
the chirp language (beeps.py) both existed and produced audio that went
nowhere: nothing played it. The robot's own speakers land Thursday, but the
MSI has speakers today, and Windows can play a WAV from memory with the
standard library (winsound), so nothing has to be installed.

OFF unless switched on (dashboard-settings.json "speak"): a laptop that
starts talking in his room is his call. When on, when to make a sound is up to
AVI: nothing here checks the clock.
"""
import io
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


def from_wav(wav_bytes):
    """16-bit WAV bytes -> (int16 array, rate)."""
    with wave.open(io.BytesIO(wav_bytes), "rb") as w:
        rate = w.getframerate()
        a = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
        if w.getnchannels() > 1:
            a = a.reshape(-1, w.getnchannels())
    return a, rate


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
                n_sentence = 0
                for spoken in self.voice.stream(text):
                    if self.halted != halted:
                        break              # told to stop mid-sentence
                    self.last_backend = getattr(spoken, "backend", None)
                    if spoken.samples:
                        if on_sentence is not None:
                            try:
                                on_sentence(n_sentence, len(spoken.samples) / float(spoken.rate))
                            except Exception:
                                pass
                        n_sentence += 1
                        self._play(to_wav(spoken.samples, spoken.rate))
                        played = True
        finally:
            self._leave_line()
        if played:
            self.said += 1
        return played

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

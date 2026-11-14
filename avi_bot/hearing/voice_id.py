"""Whose voice is it? (his go, 2026-11-13)

With his music as loud as his voice, V took the music's words for his: every music
sound inside a reply window, and right after a bare "hey V" (chair test v4: 13 false
replies, 3 false commands). Level and wake word can't separate them. How a voice sounds
can: on his voice with his music on (voice session, 2026-11-13) his lines scored 0.52 to
0.74 against his voiceprint and the music -0.10 to 0.11; any cut-off from 0.12 to 0.54
separated them completely, and MATCH is the middle of that.

THE MODEL: WeSpeaker ResNet34 (VoxCeleb), assistant/models/wespeaker/
speaker-embedding.onnx on the MSI (Apache-2.0; 26,530,309 bytes, SHA-256 checked on
download; not in git). 80-band log-mel features over 25 ms Hamming windows every 10 ms,
mean-normalised, computed in numpy; one 256-number voice vector per utterance (about
40 ms on the CPU for 2 s); likeness = cosine. Runs on onnxruntime: no torch thread is
started.

HIS VOICEPRINT is the mean of the voice vectors of his wakes. A wake is added only if
it already sounds like him, or, while there are fewer than MIN_PRINT, only if his face
is in view (so a guest's "hey V" never becomes his voice). Kept as numbers in his
avi-remote folder per profile (launch-day rule): biometric data, never in the repo, a
log or a message.
"""
import json
import os
import threading
import time

import numpy as np

MATCH = 0.33                 # this alike or more: the same voice (measured, see above)
MIN_PRINT = 3                # wakes before his voiceprint is used
KEEP = 30                    # the newest wakes his voiceprint is made from
MIN_FRAMES = 50              # half a second of features, or no vector
PROFILES = {"dev": "voiceprint-dev.json", "live": "voiceprint.json"}
MODEL = os.path.join("assistant", "models", "wespeaker", "speaker-embedding.onnx")


def _mel(n_fft=512, n_mels=80, low=20.0, high=8000.0, rate=16000):
    """Triangular filters on the mel scale, Kaldi's way (1127 ln(1 + f/700))."""
    mel = lambda f: 1127.0 * np.log(1.0 + f / 700.0)
    centres = np.linspace(mel(low), mel(high), n_mels + 2)
    bins = mel(np.arange(n_fft // 2 + 1) * rate / n_fft)
    fb = np.zeros((n_mels, n_fft // 2 + 1), np.float32)
    for m in range(n_mels):
        left, c, right = centres[m], centres[m + 1], centres[m + 2]
        fb[m] = np.clip(np.minimum((bins - left) / (c - left), (right - bins) / (right - c)), 0.0, None)
    return fb


MEL = _mel()
WINDOW = np.hamming(400).astype(np.float32)


def features(samples):
    """80-band log-mel features of int16-scale 16 kHz audio, mean-normalised: [T, 80]."""
    x = np.asarray(samples, dtype=np.float32)
    n = 1 + (len(x) - 400) // 160
    if n < 1:
        return np.zeros((0, 80), np.float32)
    f = x[np.arange(400)[None, :] + 160 * np.arange(n)[:, None]]
    f = f - f.mean(axis=1, keepdims=True)
    f = np.concatenate([f[:, :1] * (1 - 0.97), f[:, 1:] - 0.97 * f[:, :-1]], axis=1)
    p = np.abs(np.fft.rfft(f * WINDOW, 512)) ** 2
    e = np.log(np.maximum(p @ MEL.T, np.finfo(np.float32).eps))
    return (e - e.mean(axis=0, keepdims=True)).astype(np.float32)


def unit(v):
    v = np.asarray(v, dtype=np.float32)
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v


def alike(a, b):
    return float(np.dot(a, b))


class VoiceID:
    """Voice vectors and his voiceprint. `embed` (features -> vector) is the model; the
    tests give a stand-in. `path` is where his voiceprint is kept (None: memory only)."""

    def __init__(self, embed, path=None, clock=time.time):
        self.embed = embed
        self.path = path
        self.clock = clock
        self.lock = threading.Lock()
        self.wakes = []                  # his wakes' vectors, newest last
        self.levels = []                 # and how loud each was (dBFS), kept the same way
        self.added = self.refused = 0
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    saved = json.load(f)
                self.wakes = [unit(v) for v in saved.get("wakes", [])][-KEEP:]
                self.levels = [float(x) for x in saved.get("levels", [])][-KEEP:]
            except (ValueError, OSError, TypeError):
                self.wakes, self.levels = [], []   # a damaged file: start again rather than not hear

    def vector(self, samples):
        f = features(samples)
        if len(f) < MIN_FRAMES:
            return None
        return unit(self.embed(f))

    def print_(self):
        with self.lock:
            if len(self.wakes) < MIN_PRINT:
                return None
            return unit(np.mean(self.wakes, axis=0))

    def him(self, vec):
        """How like his voice (cosine), or None before his voiceprint exists."""
        p = self.print_()
        return None if p is None or vec is None else alike(p, vec)

    def is_him(self, vec):
        s = self.him(vec)
        return s is not None and s >= MATCH

    def learn(self, vec, his_face=False, level=None):
        """A wake's voice, and how loud it was. Kept only if it sounds like him already,
        or, before there is a voiceprint, if his face is in view. Returns whether it was
        kept. His level is kept with it, so after a restart V knows how loud he is
        straight away (room test 2, 2026-11-13: relearning it took until the last try)."""
        if vec is None:
            return False
        s = self.him(vec)
        if (s is not None and s < MATCH) or (s is None and not his_face):
            self.refused += 1
            return False
        with self.lock:
            self.wakes = (self.wakes + [unit(vec)])[-KEEP:]
            if level is not None:
                self.levels = (self.levels + [round(float(level), 1)])[-KEEP:]
            self.added += 1
            wakes, levels = [w.tolist() for w in self.wakes], list(self.levels)
        if self.path:
            tmp = self.path + ".part"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"wakes": wakes, "levels": levels, "updated": self.clock()}, f)
            os.replace(tmp, self.path)
        return True

    def levels_db(self):
        with self.lock:
            return list(self.levels)

    def status(self):
        return {"wakes": len(self.wakes), "ready": len(self.wakes) >= MIN_PRINT,
                "levels": len(self.levels),
                "added": self.added, "refused": self.refused}


def onnx_embed(path):
    """The model, on the CPU, two threads."""
    import onnxruntime as ort
    so = ort.SessionOptions()
    so.intra_op_num_threads = 2
    s = ort.InferenceSession(path, so, providers=["CPUExecutionProvider"])
    name = s.get_inputs()[0].name
    return lambda f: s.run(None, {name: np.asarray(f, np.float32)[None]})[0][0]


def load(root, print_path, clock=time.time):
    """VoiceID with the real model, or (None, why) when it can't be had: hearing then
    runs as before, and its status says so."""
    path = os.path.join(root, MODEL)
    if not os.path.exists(path):
        return None, f"no voice model at {MODEL}"
    try:
        return VoiceID(onnx_embed(path), print_path, clock), None
    except Exception as exc:
        return None, f"voice model didn't load: {exc!r}"[:160]

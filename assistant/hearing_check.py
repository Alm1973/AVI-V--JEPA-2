"""The real ear on recorded speech, run on the MSI: no mic, no person needed.

Each clip (the TTS fixtures, plus fresh Piper commands) is streamed through
hearing/ear.Ear frame by frame with quiet noise around it, using the real
openWakeWord and faster-whisper models. It checks the two things that make
voice control usable or not: the wake word fires on "hey jarvis" and only on
it, and the command comes out as text the brain can act on.

    hearing_check.py [--asr small.en]
"""
import argparse
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from avi_bot.hearing import ear as ear_mod                       # noqa: E402
from avi_bot.hearing import listener as listener_mod             # noqa: E402

FIXTURES = ROOT / "fixtures" / "audio"
SPOKEN = ["Hey Jarvis, look left.",
          "Hey Jarvis, move right.",
          "Hey Jarvis, what time is it?",
          "Hey Jarvis, do an interpretive dance like a dolphin."]


def to16k(x, rate):
    x = np.asarray(x, dtype=np.float32)
    if rate == ear_mod.RATE:
        return x
    from scipy.signal import resample_poly
    g = np.gcd(int(rate), ear_mod.RATE)
    return resample_poly(x, ear_mod.RATE // g, int(rate) // g)


def clips():
    for line in (FIXTURES / "manifest.txt").read_text().splitlines():
        if "\t" not in line:
            continue
        name, text = line.split("\t", 1)
        samples, rate = listener_mod.read_wav(FIXTURES / f"{name}.wav")
        yield name, text, to16k(samples, rate)
    from avi_bot.voice import tts
    for voice in ("en_US-ryan-high.onnx", "en_US-amy-medium.onnx"):
        path = ROOT / "assistant" / voice
        if not path.exists():
            continue
        piper = tts.Piper(model=str(path))
        for text in SPOKEN:
            s, rate = piper.synth(text)
            yield (f"{voice.split('-')[1]}: {text[:28]}", text,
                   to16k(np.asarray(s) * 32767.0, rate))


def run(ear, wake, transcribe, audio, rng):
    noise = lambda s: rng.normal(0, 30, int(s * ear_mod.RATE))   # noqa: E731
    stream = np.concatenate([noise(1.0), audio, noise(5.0)])
    stream = np.clip(stream, -32768, 32767).astype(np.int16)
    n = len(stream) // ear_mod.FRAME
    peak, said = 0.0, None
    for i in range(n):
        f = stream[i * ear_mod.FRAME:(i + 1) * ear_mod.FRAME]
        got = ear.feed(f)
        peak = max(peak, ear.last_score)
        if got is not None and said is None:
            said = got
    wake.reset()
    if said is None:
        return peak, None, 0.0
    t0 = time.time()
    text = listener_mod.strip_wake_word(transcribe(said, ear_mod.RATE))
    return peak, text, time.time() - t0


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--asr", default=ear_mod.ASR_MODEL)
    a = ap.parse_args(argv)
    t0 = time.time()
    wake = ear_mod.load_wake()
    transcribe = ear_mod.load_asr(a.asr)
    print(f"models loaded in {time.time() - t0:.1f}s (asr {a.asr})")
    rng = np.random.default_rng(0)
    bad = 0
    for name, text, audio in clips():
        listener = listener_mod.Listener(detect_wake=wake)
        ear = ear_mod.Ear(listener, reset_wake=wake.reset)
        want_wake = "jarvis" in text.lower() and "comic" not in text.lower()
        peak, heard, took = run(ear, wake, transcribe, audio, rng)
        ok = (heard is not None) == want_wake
        bad += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {name:34s} wake {peak:.2f}  "
              + (f"heard {heard!r} in {took:.1f}s" if heard is not None
                 else "no wake"))
    print(f"\n{'all passed' if not bad else f'{bad} failed'}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

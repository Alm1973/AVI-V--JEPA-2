"""The real ear on recorded speech, run on the MSI: no mic, no person needed.

Each clip (the TTS fixtures, plus fresh Piper speech) is streamed through
hearing/ear.Ear frame by frame with quiet noise around it, and each
utterance goes through ear.Hearing with the real faster-whisper models. It checks the two things that make
voice control usable or not: "hey AVI" wakes it and nothing else does, and
the command comes out as text the brain can act on.

    hearing_check.py [--spot tiny.en] [--asr small.en]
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
# (text Piper reads, the command expected after the wake word, or None for
# speech that must NOT wake AVI). Piper reads "Avi" and "Ah-vee" alike;
# "A.V.I." is the letters.
SPOKEN = [("Hey Avi, look left.", "look left"),
          ("Hey Ah-vee, move right.", "move right"),
          ("Hey A.V.I., what time is it?", "what time is it"),
          ("Hey Avi, do an interpretive dance like a dolphin.",
           "do an interpretive dance like a dolphin"),
          ("Hey Avi.", ""),
          ("I have to leave soon.", None),
          ("Hey, have you seen my phone?", None),
          ("Avi is so slow today.", None),
          ("Navy blue is my favorite color.", None),
          ("Hey everybody, look at this.", None)]


def to16k(x, rate):
    x = np.asarray(x, dtype=np.float32)
    if rate == ear_mod.RATE:
        return x
    from scipy.signal import resample_poly
    g = np.gcd(int(rate), ear_mod.RATE)
    return resample_poly(x, ear_mod.RATE // g, int(rate) // g)


def norm(text):
    return " ".join("".join(c for c in (text or "").lower()
                            if c.isalnum() or c.isspace()).split())


def clips():
    """(label, expected command or None, 16 kHz audio)."""
    for line in (FIXTURES / "manifest.txt").read_text().splitlines():
        if "\t" not in line:
            continue
        name, text = line.split("\t", 1)
        samples, rate = listener_mod.read_wav(FIXTURES / f"{name}.wav")
        # The fixtures say "Hey Jarvis": none of them may wake AVI now.
        yield name, None, to16k(samples, rate)
    from avi_bot.voice import tts
    for voice in ("en_US-ryan-high.onnx", "en_US-amy-medium.onnx"):
        path = ROOT / "assistant" / voice
        if not path.exists():
            continue
        piper = tts.Piper(model=str(path))
        for text, want in SPOKEN:
            s, rate = piper.synth(text)
            yield (f"{voice.split('-')[1]}: {text[:30]}", want,
                   to16k(np.asarray(s) * 32767.0, rate))


def run(hearing, audio, rng):
    """Stream one clip through a fresh Ear; what reached the brain."""
    noise = lambda s: rng.normal(0, 30, int(s * ear_mod.RATE))   # noqa: E731
    stream = np.concatenate([noise(1.0), audio, noise(2.0)])
    stream = np.clip(stream, -32768, 32767).astype(np.int16)
    ear = ear_mod.Ear()
    out, took = [], 0.0
    for i in range(len(stream) // ear_mod.FRAME):
        utt = ear.feed(stream[i * ear_mod.FRAME:(i + 1) * ear_mod.FRAME])
        if utt is not None:
            t0 = time.time()
            got = hearing.hear(utt)
            took += time.time() - t0
            if got is not None:
                out.append(got)
    hearing.awake_until = 0.0
    return out, took


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--asr", default=ear_mod.ASR_MODEL)
    ap.add_argument("--spot", default=ear_mod.SPOT_MODEL)
    a = ap.parse_args(argv)
    t0 = time.time()
    hearing = ear_mod.Hearing(ear_mod.load_asr(a.spot, hint="Hey AVI"),
                              ear_mod.load_asr(a.asr, hint="Hey AVI"))
    print(f"models loaded in {time.time() - t0:.1f}s "
          f"(spot {a.spot}, asr {a.asr})")
    rng = np.random.default_rng(0)
    bad = 0
    for name, want, audio in clips():
        out, took = run(hearing, audio, rng)
        if want is None:
            ok = not out
        elif want == "":
            ok = out == [("wake", "")]
        else:
            ok = (len(out) == 1 and out[0][0] == "command"
                  and norm(out[0][1]) == norm(want))
        bad += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {name:38s} {took:4.1f}s  {out}")
    print(f"\n{'all passed' if not bad else f'{bad} failed'}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

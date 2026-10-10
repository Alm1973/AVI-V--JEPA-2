"""ReSpeaker Lite check, run on the MSI: is it there, does it hear, can it play.

    respeaker_probe.py              list devices, 3 s of mic levels per channel
    respeaker_probe.py --tone       also a quiet 0.6 s tone out of its speaker
    respeaker_probe.py --models     also fetch the wake-word and ASR models

Prints numbers only. No audio is written anywhere: the mic is in his room.
"""
import argparse
import sys
import time
from pathlib import Path

import numpy as np
import sounddevice as sd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from avi_bot.hearing import ear                                 # noqa: E402


def respeakers():
    out = []
    apis = sd.query_hostapis()
    for i, d in enumerate(sd.query_devices()):
        if "respeaker" in d["name"].lower():
            out.append((i, apis[d["hostapi"]]["name"], d["name"],
                        d["max_input_channels"], d["max_output_channels"],
                        d["default_samplerate"]))
    return out


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--tone", action="store_true")
    ap.add_argument("--models", action="store_true")
    ap.add_argument("--seconds", type=float, default=3.0)
    a = ap.parse_args(argv)

    found = respeakers()
    for row in found:
        print("device %d  %-22s %-40s in=%d out=%d rate=%d" % row)
    if not found:
        print("no ReSpeaker device")
        return 1

    mic =ear.pick_device(sd, "input")
    spk = ear.pick_device(sd, "output")
    print(f"picked mic={mic} speaker={spk}")

    if a.tone and spk is not None:
        t = np.arange(int(0.6 * 16000)) / 16000.0
        tone = (0.15 * np.sin(2 * np.pi * 660 * t)).astype(np.float32)
        tone[:160] *= np.linspace(0, 1, 160)
        tone[-800:] *= np.linspace(1, 0, 800)
        sd.play(tone, 16000, device=spk)
        sd.wait()
        print("tone played")

    if mic is not None:
        ch = sd.query_devices(mic)["max_input_channels"]
        rec = sd.rec(int(a.seconds * ear.RATE), samplerate=ear.RATE,
                     channels=ch, dtype="int16", device=mic)
        sd.wait()
        for c in range(ch):
            x = rec[:, c].astype(np.float32)
            frames = x[: len(x) // ear.FRAME * ear.FRAME].reshape(
                -1, ear.FRAME)
            rms = np.sqrt((frames ** 2).mean(axis=1))
            print(f"channel {c}: rms median {np.median(rms):.0f} "
                  f"p90 {np.percentile(rms, 90):.0f} max {rms.max():.0f} "
                  f"peak {np.abs(x).max():.0f}")

    if a.models:
        t0 = time.time()
        wake = ear.load_wake()
        print(f"wake model ready in {time.time() - t0:.1f}s:",
              wake(np.zeros(ear.FRAME, dtype=np.int16)))
        t0 = time.time()
        asr = ear.load_asr()
        print(f"asr ready in {time.time() - t0:.1f}s:",
              repr(asr(np.zeros(ear.RATE, dtype=np.int16), ear.RATE)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""Mic levels on every input device, 2 s each: numbers only, nothing saved.

For telling "this mic is muted or blocked" (every device reads zero) from
"this one device is silent" (only it reads zero).
"""
import sys

import numpy as np
import sounddevice as sd


def level(dev, rate, seconds=2.0):
    d = sd.query_devices(dev)
    ch = min(2, d["max_input_channels"])
    rec = sd.rec(int(seconds * rate), samplerate=rate, channels=ch,
                 dtype="int16", device=dev)
    sd.wait()
    return [int(np.abs(rec[:, c]).max()) for c in range(ch)]


def main(argv):
    apis = sd.query_hostapis()
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] <= 0:
            continue
        api = apis[d["hostapi"]]["name"]
        if api not in ("MME", "Windows WASAPI", "Windows WDM-KS"):
            continue
        try:
            peaks = level(i, int(d["default_samplerate"]))
            print(f"{i:3d} {api:15s} {d['name'][:45]:45s} peak {peaks}")
        except Exception as exc:
            print(f"{i:3d} {api:15s} {d['name'][:45]:45s} ERROR {exc!r:.80}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

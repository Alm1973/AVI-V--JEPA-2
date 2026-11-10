"""Milestone 3: does the body's real hearing path grow with varied speech?

Synthetic only: Piper speaks generated sentences; no microphone, no room audio,
nothing heard is kept. Uses ear.load_asr / ear.Hearing exactly as server.py does
(tiny.en spot + small.en careful, CUDA int8_float16 if available, same hints).

    python leak_ear.py <phase> [n]
      fixed     the same 4 s sentence every time (control)
      varied    lengths 0.5-8 s, wake and non-wake, seeded
      spot      varied, the spot model only
      careful   varied, the careful model only
      novad     varied, careful model with vad_filter off
      nohint    varied, careful model with no hotwords
Prints private memory (MB) and GPU memory every 25 utterances.
"""
import os
import random
import subprocess
import sys
import time

import numpy as np
import psutil

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.join(os.environ["USERPROFILE"], "avi")
sys.path.insert(0, ROOT)
from avi_bot.hearing import ear  # noqa: E402

PHASE = sys.argv[1]
N = int(sys.argv[2]) if len(sys.argv) > 2 else 300
proc = psutil.Process()
WORDS = ("the quick robot looks at a blue lamp near the window while a small clock ticks "
         "softly and the desk holds seven pencils three books one cup of tea and a red "
         "notebook full of plans for tomorrow morning").split()


def gpu_mb():
    """Total GPU memory in use. Windows (WDDM) doesn't give a per-process figure on this
    laptop, so V must be off and nothing else on the GPU while this runs."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True).stdout
        return int(out.strip().splitlines()[0])
    except Exception:
        return -1


def mem():
    return proc.memory_info().private / 1e6


from piper import PiperVoice  # noqa: E402
import glob  # noqa: E402
model = [p for p in glob.glob(os.path.join(ROOT, "**", "*.onnx"), recursive=True)
         if "ryan" not in p and os.path.exists(p + ".json")][0]
voice = PiperVoice.load(model)


def speak(text):
    chunks = [c for c in voice.synthesize(text)]
    a = np.concatenate([c.audio_int16_array for c in chunks]).astype(np.float32)
    rate = chunks[0].sample_rate
    t = np.linspace(0, len(a) / rate, int(len(a) * ear.RATE / rate), endpoint=False)
    return np.interp(t, np.arange(len(a)) / rate, a).astype(np.int16)


rng = random.Random(7)


def sentence():
    n = rng.randint(1, 22)                      # about 0.5 s to 8 s of speech
    words = " ".join(rng.choice(WORDS) for _ in range(n))
    return ("Hey V, " + words) if rng.random() < 0.5 else words.capitalize()


FIXED = "Hey V, the robot looks at the blue lamp near the window while the clock ticks."
print(f"phase={PHASE} n={N} voice={os.path.basename(model)}", flush=True)
clips = [speak(FIXED)] if PHASE == "fixed" else [speak(sentence()) for _ in range(60)]
print(f"clips ready: {len(clips)}, seconds {min(len(c) for c in clips)/ear.RATE:.1f}"
      f"-{max(len(c) for c in clips)/ear.RATE:.1f}", flush=True)

spot = ear.load_asr(ear.SPOT_MODEL, hint="Hey V")
careful = ear.load_asr(ear.ASR_MODEL, hint=ear.CAREFUL_HINT)
if PHASE in ("novad", "nohint"):
    m = ear.open_whisper(ear.ASR_MODEL)

    def careful(samples, rate=ear.RATE):
        audio = np.asarray(samples, dtype=np.float32) / 32768.0
        segs, _ = m.transcribe(audio, language="en", beam_size=1,
                               vad_filter=(PHASE != "novad"),
                               hotwords=(None if PHASE == "nohint" else ear.CAREFUL_HINT),
                               condition_on_previous_text=False)
        return " ".join(s.text.strip() for s in segs)

h = ear.Hearing(spot, careful)
start, g0 = mem(), gpu_mb()
print(f"GPU before models: see first line; idle GPU baseline {g0} MB after load", flush=True)
print(f"loaded: {start:.0f} MB private, GPU {g0} MB", flush=True)
for k in range(1, N + 1):
    clip = clips[(k - 1) % len(clips)]
    if PHASE == "spot":
        spot(clip[:int(ear.SPOT_S * ear.RATE)])
    elif PHASE in ("careful", "novad", "nohint"):
        careful(clip)
    else:
        h.seen_someone()                         # a follow window, as with someone in view
        h.hear(clip, time.time())
    if k % 25 == 0 or k == 1:
        print(f"{PHASE} {k}: {mem():.0f} MB (+{mem() - start:.0f}), GPU {gpu_mb()} MB", flush=True)
print("done", flush=True)

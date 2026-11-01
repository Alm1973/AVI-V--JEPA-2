#!/usr/bin/env python3
"""How fast can the MSI transcribe? scripts/mind.sh check scripts/asr_speed.py (run with the
.venv-yolo python). Times the same audio on CPU and GPU. Uses a model's worth of VRAM briefly."""
import sys
import time
import wave
from pathlib import Path

import numpy as np
try:
    import torch  # brings the CUDA libraries Whisper needs onto the path
    print("torch", torch.__version__, torch.cuda.is_available())
except ImportError:
    pass
from faster_whisper import WhisperModel

ROOT = Path(__file__).resolve().parent
wavs = sorted((Path.home() / "avi" / "assistant").glob("*.wav"))[:1]
if wavs:
    with wave.open(str(wavs[0])) as w:
        audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
        rate = w.getframerate()
    audio = np.interp(np.arange(0, len(audio), rate / 16000), np.arange(len(audio)), audio)[:16000 * 4]
    print("audio:", wavs[0].name, round(len(audio) / 16000, 1), "s")
else:
    audio = np.random.default_rng(0).normal(0, 0.02, 16000 * 4).astype(np.float32)
    print("audio: noise, 4 s")
audio = audio.astype(np.float32)
for model, device, compute in (("small.en", "cuda", "int8_float16"), ("tiny.en", "cuda", "int8_float16")):
    try:
        t0 = time.time()
        m = WhisperModel(model, device=device, compute_type=compute)
        loaded = time.time() - t0
        times = []
        for _ in range(2):
            t0 = time.time()
            segs, _i = m.transcribe(audio, language="en", beam_size=1, vad_filter=False,
                                    condition_on_previous_text=False)
            text = " ".join(s.text.strip() for s in segs)
            times.append(time.time() - t0)
        print(f"{model} {device}: load {loaded:.1f}s, transcribe {min(times):.2f}s best, {max(times):.2f}s worst: {text[:50]!r}")
        del m
    except Exception as exc:
        print(f"{model} {device}: {type(exc).__name__}: {str(exc)[:120]}")

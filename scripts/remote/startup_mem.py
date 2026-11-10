"""What does each model cost while it LOADS, not only once loaded? (2026-11-10)

The body peaked at 14.8 GB private with 11 MB of RAM free about 35 s after start.
Each step here loads one thing, in the body's order, while a 20 Hz sampler records
the highest private bytes, working set and lowest free system RAM during the step.
V must be off. GPU is system-wide.

    python startup_mem.py [steps...]     default: all
      imports whisper yolo vlm jepa piper
      vlm4    the vision model from a local 4-bit copy, if avi-remote/vlm-4bit exists
"""
import gc, os, subprocess, sys, threading, time

import psutil

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.join(os.environ["USERPROFILE"], "avi")
sys.path[:0] = [ROOT, os.path.join(ROOT, "assistant")]
os.chdir(os.path.join(ROOT, "assistant"))
P = psutil.Process()
STEPS = sys.argv[1:] or ["imports", "whisper", "yolo", "vlm", "jepa", "piper"]


def gpu():
    try:
        return int(subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                                  capture_output=True, text=True).stdout.split()[0])
    except Exception:
        return -1


class Peak:
    def __enter__(self):
        self.stop = threading.Event()
        m = P.memory_info()
        self.p0, self.r0 = m.private, m.rss
        self.private = self.rss = 0
        self.free = psutil.virtual_memory().available
        self.t0 = time.time()
        threading.Thread(target=self._run, daemon=True).start()
        return self

    def _run(self):
        while not self.stop.is_set():
            m = P.memory_info()
            self.private, self.rss = max(self.private, m.private), max(self.rss, m.rss)
            self.free = min(self.free, psutil.virtual_memory().available)
            time.sleep(0.05)

    def __exit__(self, *a):
        self.stop.set()


def step(name, fn):
    gc.collect()
    with Peak() as pk:
        keep = fn()
    gc.collect()
    m = P.memory_info()
    mb = lambda b: round(b / 1e6)
    print(f"{name:8s} {time.time() - pk.t0:5.1f}s | private {mb(pk.p0)} -> peak {mb(pk.private)} -> {mb(m.private)} MB"
          f" (transient +{mb(pk.private - m.private)}) | working set peak {mb(pk.rss)} -> {mb(m.rss)}"
          f" | free RAM min {mb(pk.free)} | GPU {gpu()}", flush=True)
    return keep


kept = {}


def imports():
    import torch, transformers, cv2  # noqa: F401
    import mediapipe  # noqa: F401


def whisper():
    from avi_bot.hearing import ear
    return ear.load_asr(ear.SPOT_MODEL, hint="Hey V"), ear.load_asr(ear.ASR_MODEL, hint=ear.CAREFUL_HINT)


def yolo():
    from detector import DeskDetector
    return DeskDetector()


def vlm():
    from vlm import DeskVLM
    return DeskVLM()


def vlm4():
    import settings
    from vlm import DeskVLM
    local = os.path.join(os.environ["USERPROFILE"], "avi-remote", "vlm-4bit")
    return DeskVLM(model_id=local) if os.path.isdir(local) else print("no local 4-bit copy")


def jepa():
    import latent_log
    return latent_log.Encoder(device="cpu" if "vlm" in kept or "vlm4" in kept else None)


def piper():
    from piper import PiperVoice
    return PiperVoice.load(os.path.join(ROOT, "assistant", "en_US-ryan-high.onnx"))


print(f"start: private {round(P.memory_info().private / 1e6)} MB, free RAM "
      f"{round(psutil.virtual_memory().available / 1e6)} MB, GPU {gpu()} MB (system-wide, idle)", flush=True)
for s in STEPS:
    kept[s] = step(s, globals()[s])
print("done", flush=True)

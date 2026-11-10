"""Save the vision model as it sits on the card (4-bit NF4) to a local folder, so a
start reads ~3 GB of quantized weights instead of ~9 GB of bf16 that it then
quantizes: that transit was the body's 14.8 GB startup peak (2026-11-10).
Checks the copy answers exactly like the original on a fixed picture. V must be off.
"""
import gc, os, sys
import numpy as np
sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.join(os.environ["USERPROFILE"], "avi")
sys.path[:0] = [ROOT, os.path.join(ROOT, "assistant")]
os.chdir(os.path.join(ROOT, "assistant"))
import torch
from vlm import DeskVLM
OUT = os.path.join(os.environ["USERPROFILE"], "avi-remote", "vlm-4bit")
img = np.zeros((480, 640, 3), np.uint8)
img[:, :, 1] = np.linspace(0, 255, 640, dtype=np.uint8)[None, :]
img[100:300, 200:400] = (0, 0, 255)                     # a red square (BGR)
Q = "What colour is the square, and where is it in the picture?"


def answer(v):
    torch.manual_seed(0)
    return v.describe(Q, img) if hasattr(v, "describe") else v.ask(Q, img)


a = DeskVLM()
first = answer(a)
print("original:", first, flush=True)
a.model.save_pretrained(OUT)
a.proc.save_pretrained(OUT)
import settings
with open(os.path.join(OUT, "source.txt"), "w", encoding="utf-8") as f:
    f.write(settings.VLM_MODEL)                         # which model this is a copy of
size = sum(os.path.getsize(os.path.join(OUT, f)) for f in os.listdir(OUT)) / 1e9
print(f"saved {OUT.replace(os.environ['USERPROFILE'], '~')}: {size:.2f} GB, {len(os.listdir(OUT))} files", flush=True)
del a; gc.collect(); torch.cuda.empty_cache()
b = DeskVLM(model_id=OUT)
second = answer(b)
print("copy:    ", second, flush=True)
print("SAME" if first == second else "DIFFERENT", flush=True)
print("done", flush=True)

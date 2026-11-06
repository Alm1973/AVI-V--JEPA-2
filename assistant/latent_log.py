"""Record V-JEPA latents of the desk, forever, and never a frame.

Step 2 of docs/LEARNING-DESIGN.md, and the experiment the whole learning stack
is gated on: if these vectors do not cluster into anything resembling his
actual life, nothing built on top of them can work either.

WHAT IT STORES, AND WHY THAT IS THE POINT
A frozen V-JEPA 2 encoder turns a short clip into one 1024-float vector. That
vector is what goes in the database; the pixels are discarded immediately and
nothing is ever written to disk as an image. Three things fall out of that:

  - a month of his life is a few hundred MB instead of terabytes
  - every model above this trains on vectors, in seconds, on this laptop
  - no frame is stored at all, which is stricter than the audit thumbnails

Latents are not images and there is no decoder here to turn them back into
one, but they ARE derived from them and still describe the room. They stay on
the MSI like everything else.

SAMPLING IS REGULAR, NOT ONLY ON CHANGE
change.py exists to fire when something happens, and the obvious thing would
be to log only then. That would be wrong: the predictor above this needs a
TIME SERIES, and a dataset made only of transitions has no examples of nothing
happening -- which is most of a day and is exactly what "he is focused" looks
like. So this samples on a fixed interval and records whether change fired as
a column. Absence of change is data.

    python latent_log.py --hours 8
    python latent_log.py --interval 15 --hours 8
"""
import argparse
import os
import sqlite3
import time
from datetime import datetime

import settings

MODEL_ID = "facebook/vjepa2-vitl-fpc64-256"
CLIP_FRAMES = 16
CLIP_SIZE = 256
# DEV BY DEFAULT, and that default is a safety feature rather than a
# convenience. Shaurya wants a LAUNCH DAY: he wakes AVI up, it is born that
# day, and it learns from that moment. A robot whose memory already holds
# months of development data was never born, it was restored from a backup,
# and the growth he wants to watch would have happened off-camera.
#
# So the live store is only ever written by an explicit --profile live. Every
# run before launch day lands in latents-dev.db without anyone having to
# remember anything, because "remember to delete it first" is the guard that
# fails exactly once and cannot be undone.
PROFILES = {"dev": "latents-dev.db", "live": "latents.db"}
LATENT_DB = PROFILES["dev"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS latents (
  id         INTEGER PRIMARY KEY,
  ts         REAL NOT NULL,
  local_time TEXT NOT NULL,
  hour       INTEGER NOT NULL,
  weekday    INTEGER NOT NULL,
  changed    INTEGER NOT NULL,
  light_mean REAL,
  light_sd   REAL,
  encode_ms  REAL,
  model      TEXT NOT NULL,
  pool       TEXT NOT NULL,
  dim        INTEGER NOT NULL,
  vec        BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS latents_ts ON latents(ts);
CREATE INDEX IF NOT EXISTS latents_hour ON latents(hour);
"""


def log(msg):
    print(f"[latent {datetime.now():%H:%M:%S}] {msg}", flush=True)


def open_db(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    # Where the joints were: without it these can't teach what a move does to the picture,
    # and it can't be worked out afterwards.
    if "pose" not in {r[1] for r in db.execute("PRAGMA table_info(latents)")}:
        db.execute("ALTER TABLE latents ADD COLUMN pose TEXT")
    db.commit()
    return db


class Encoder:
    """Frozen V-JEPA 2. Loaded once, never trained."""

    def __init__(self, model_id=MODEL_ID, device=None):
        import torch
        from transformers import AutoVideoProcessor
        import encoders
        self._torch = torch
        self.model_id = model_id
        self.proc = AutoVideoProcessor.from_pretrained(model_id)
        # encoders.load RAISES if any weight would be randomly initialised.
        # That guard matters more than it looks: a half-initialised encoder has
        # all the right shapes, so it benchmarks identically and fills the
        # database with confident garbage that nothing downstream can detect.
        self.model = encoders.load(model_id, dtype=torch.float16)
        self.device = None
        self.to(device or ("cuda" if torch.cuda.is_available() else "cpu"))
        # Mean over the token axis. V-JEPA 2 emits (1, 2048, 1024) for a
        # 16-frame clip, i.e. one token per space-time patch, and the mean is
        # the cheapest summary that keeps the whole clip. Recorded in the row
        # so a different pooling later is never silently mixed in with this.
        self.pool = "mean"

    def to(self, device):
        """Onto the card or the processor. On the processor it runs in float32:
        half precision there is slow and some of its layers have no half kernel.
        The dashboard moves it off the card to make room for the vision model."""
        torch = self._torch
        if device == self.device:
            return self
        dtype = torch.float16 if device == "cuda" else torch.float32
        self.model = self.model.to(device=device, dtype=dtype).eval()
        self.device, self.dtype = device, dtype
        if device == "cpu" and torch.cuda.is_available():
            torch.cuda.empty_cache()
        return self

    def _inputs(self, frames):
        inputs = self.proc(frames, return_tensors="pt")
        return {k: (v.to(self.device, dtype=self.dtype) if v.dtype.is_floating_point
                    else v.to(self.device)) for k, v in inputs.items()}

    def __call__(self, frames):
        torch = self._torch
        t0 = time.perf_counter()
        inputs = self._inputs(frames)
        with torch.inference_mode():
            out = self.model(**inputs)
        h = out.last_hidden_state                      # (1, tokens, dim)
        vec = h.float().mean(dim=1).squeeze(0).cpu().numpy()
        return vec, (time.perf_counter() - t0) * 1000.0


    def tokens(self, frames):
        """The spatial token grid, (16, 16, dim), averaged over time.

        __call__'s mean keeps WHAT is in view and throws away WHERE; judging
        which way the camera moved needs where (avi_bot/perception/
        verify.py). Same model, same frames; tokens come out time-major
        (Conv3d patches, flattened t, h, w), two frames per tubelet.
        """
        torch = self._torch
        inputs = self._inputs(frames)
        with torch.inference_mode():
            out = self.model(**inputs)
        h = out.last_hidden_state.float()[0]           # (tokens, dim)
        t = max(1, len(frames) // 2)
        g = int(round((h.shape[0] / t) ** 0.5))
        if t * g * g != h.shape[0]:
            raise ValueError(f"{h.shape[0]} tokens is not {t} x g x g")
        return h.reshape(t, g, g, -1).mean(0).cpu().numpy()


def grab_clip(cap, n, size):
    """n frames as RGB squares, plus the brightness of the last one.

    Brightness is kept because "no detections" and "the camera is pointed at a
    wall" are indistinguishable without it -- that cost an hour once.
    """
    import cv2
    import numpy as np
    frames = []
    gray = None
    for _ in range(n):
        ok, f = cap.read()
        if not ok:
            return None, None
        gray = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
        frames.append(cv2.resize(cv2.cvtColor(f, cv2.COLOR_BGR2RGB),
                                 (size, size), interpolation=cv2.INTER_AREA))
    light = (round(float(np.mean(gray)), 1), round(float(np.std(gray)), 1))
    return frames, light


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", choices=sorted(PROFILES), default="dev",
                    help="dev (default) or live. live is the robot's real "
                         "memory and should only be used from launch day on.")
    ap.add_argument("--db", default=None,
                    help="override the profile's filename entirely")
    ap.add_argument("--hours", type=float, default=8.0)
    ap.add_argument("--interval", type=float, default=15.0,
                    help="seconds between samples")
    ap.add_argument("--camera", type=int, default=settings.CAMERA_INDEX)
    ap.add_argument("--model", default=MODEL_ID)
    args = ap.parse_args()

    import cv2
    from change import ChangeDetector

    path = args.db or PROFILES[args.profile]
    db = open_db(path)
    have = db.execute("SELECT COUNT(*) c FROM latents").fetchone()["c"]
    log(f"[{args.profile}] db {os.path.abspath(path)} holds {have} latents")
    if args.profile == "live" and have == 0:
        log("this is the live store's first row: AVI's memory starts here")

    cap = cv2.VideoCapture(args.camera, cv2.CAP_DSHOW)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, settings.FRAME_WIDTH)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, settings.FRAME_HEIGHT)
    if not cap.isOpened():
        log(f"camera {args.camera} would not open")
        return
    log("camera open")

    log(f"loading {args.model} (frozen) ...")
    enc = Encoder(args.model)
    log(f"encoder ready on {enc.device}")

    change = ChangeDetector()
    deadline = time.time() + args.hours * 3600
    n = 0
    try:
        while time.time() < deadline:
            loop_start = time.time()
            frames, light = grab_clip(cap, CLIP_FRAMES, CLIP_SIZE)
            if frames is None:
                log("lost the camera; stopping")
                break
            now = time.time()
            # update() wants a full frame; the last grabbed one is fine and
            # costs nothing extra.
            fired = False
            ok, raw = cap.read()
            if ok:
                fired = bool(change.update(raw, now))
                if fired:
                    change.reset(raw)
            vec, ms = enc(frames)
            lt = datetime.fromtimestamp(now)
            db.execute(
                "INSERT INTO latents (ts, local_time, hour, weekday, changed,"
                " light_mean, light_sd, encode_ms, model, pool, dim, vec)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (now, lt.strftime("%Y-%m-%d %H:%M:%S"), lt.hour,
                 lt.weekday(), int(fired), light[0], light[1], round(ms, 1),
                 args.model, enc.pool, int(vec.shape[0]),
                 vec.astype("float16").tobytes()))
            db.commit()
            n += 1
            if n == 1 or n % 40 == 0:
                log(f"{n} latents, dim {vec.shape[0]}, {ms:.0f} ms, "
                    f"light {light[0]}/{light[1]}"
                    f"{', change' if fired else ''}")
            sleep = args.interval - (time.time() - loop_start)
            if sleep > 0:
                time.sleep(sleep)
    except KeyboardInterrupt:
        log("stopped by hand")
    finally:
        cap.release()
        total = db.execute("SELECT COUNT(*) c FROM latents").fetchone()["c"]
        log(f"wrote {n} this run; {total} in the db")
        db.close()


if __name__ == "__main__":
    main()

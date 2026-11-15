"""Milestone 3 integrated test: the real body (dashboard.py, same arguments as the
"AVI dashboard" task), with two things swapped in from outside, no code changed:
  - the microphone stream plays synthetic Piper speech instead (no room audio);
  - Windows playback sleeps instead of sounding (V's replies make no noise).
Everything else is real: hearing, the mind via the watchdog, camera and senses,
face-finding, model calls. Servo power stays off.

    python integrated_fake_mic.py <lines> <gap_s>
"""
import glob, os, random, sys, threading, time

import numpy as np

ROOT = os.path.join(os.environ["USERPROFILE"], "avi")
sys.path[:0] = [ROOT, os.path.join(ROOT, "assistant")]
N = int(sys.argv[1]) if len(sys.argv) > 1 else 100
GAP = float(sys.argv[2]) if len(sys.argv) > 2 else 12.0
sys.argv = [os.path.join(ROOT, "assistant", "dashboard.py"), "--port", "8000",
            "--minutes", "5256000", "--keep-awake"]
if os.environ.get("V_TEST_BACKEND"):           # "dry-run": COM5 is never opened, nothing can move
    sys.argv += ["--backend", os.environ["V_TEST_BACKEND"]]
if os.environ.get("V_TEST_BIND"):              # "127.0.0.1": no wait for a Tailscale address
    sys.argv += ["--bind", os.environ["V_TEST_BIND"]]
if os.environ.get("V_TEST_CAMERA") not in (None, "", "blank"):   # another camera index
    sys.argv += ["--camera", os.environ["V_TEST_CAMERA"]]

from avi_bot.hearing import ear as ear_mod   # noqa: E402
from piper import PiperVoice                 # noqa: E402
model = [p for p in glob.glob(os.path.join(ROOT, "**", "*.onnx"), recursive=True)
         if "ryan" not in p and os.path.exists(p + ".json")][0]
pv = PiperVoice.load(model)
ASKS = ["what's two plus five", "tell me a number between one and ten", "what day is it today",
        "say something short about clocks", "what's the capital of France",
        "how many legs does a spider have", "name a colour you like", "what's ten minus three",
        "give me one word that rhymes with cat", "how are you doing"]
rng = random.Random(11)


def speak(text):
    ch = list(pv.synthesize(text))
    a = np.concatenate([c.audio_int16_array for c in ch]).astype(np.float32)
    r = ch[0].sample_rate
    t = np.linspace(0, len(a) / r, int(len(a) * ear_mod.RATE / r), endpoint=False)
    return np.interp(t, np.arange(len(a)) / r, a).astype(np.int16)


SCRIPT = os.environ.get("V_TEST_SCRIPT")       # a text file: one line to say per row, in order
if SCRIPT:
    LINES = [speak(l.strip()) for l in open(SCRIPT, encoding="utf-8") if l.strip()]
    N = min(N, len(LINES)) if N else len(LINES)
else:
    LINES = [speak("Hey V, " + rng.choice(ASKS)) for _ in range(20)]
LOG = os.path.join(os.environ["USERPROFILE"], "avi-remote", "integrated_lines.out")


class FakeInputStream:
    """sounddevice.InputStream's shape, fed by a thread: quiet noise, and every GAP
    seconds one synthetic line, in 80 ms frames at real time."""

    def __init__(self, device=None, samplerate=16000, channels=1, dtype="int16",
                 blocksize=1280, callback=None, **kw):
        self.cb, self.ch, self.bs, self.alive = callback, channels, blocksize, False

    def _run(self):
        noise = np.random.default_rng(3)
        sent, next_at = 0, time.time() + 150.0          # let the mind come up first
        queue_ = []
        while self.alive:
            if not queue_ and sent < N and time.time() >= next_at:
                a = LINES[sent % len(LINES)]
                a = np.concatenate([a, np.zeros(self.bs - len(a) % self.bs, np.int16)])
                queue_ = list(a.reshape(-1, self.bs))
                sent += 1
                next_at = time.time() + GAP
                with open(LOG, "a") as f:
                    f.write(f"{time.strftime('%H:%M:%S')} line {sent}\n")
            frame = queue_.pop(0) if queue_ else noise.normal(0, 30, self.bs).astype(np.int16)
            data = np.repeat(frame.reshape(-1, 1), self.ch, axis=1)
            self.cb(data, self.bs, None, None)
            time.sleep(self.bs / 16000.0)
        with open(LOG, "a") as f:
            f.write(f"{time.strftime('%H:%M:%S')} stream closed\n")

    def __enter__(self):
        self.alive = True
        threading.Thread(target=self._run, daemon=True).start()
        return self

    def __exit__(self, *a):
        self.alive = False


import sounddevice   # noqa: E402
sounddevice.InputStream = FakeInputStream
if os.environ.get("V_TEST_DEVICES") == "fake":
    # The lab (2026-11-15): the body hears only through the ReSpeaker Lite and speaks
    # only through it. With it unplugged, a synthetic microphone (the stream above) and
    # a silent speaker stand in, so the body's device check finds both.
    FAKE_MIC, FAKE_SPK = 990, 991
    _query = sounddevice.query_devices

    def _devices(device=None, kind=None):
        if device == FAKE_MIC:
            return {"name": "lab synthetic microphone", "max_input_channels": 1,
                    "max_output_channels": 0, "hostapi": 0, "default_samplerate": 16000.0}
        if device == FAKE_SPK:
            return {"name": "lab silent speaker", "max_input_channels": 0,
                    "max_output_channels": 1, "hostapi": 0, "default_samplerate": 22050.0}
        return _query(device, kind) if device is not None or kind is not None else _query()
    sounddevice.query_devices = _devices
    sounddevice.play = lambda data, rate, **kw: time.sleep(len(data) / float(rate))
    sounddevice.wait = lambda: None
    sounddevice.stop = lambda *a, **kw: None
    ear_mod.pick_device = lambda sd, kind, names=None: FAKE_MIC if kind == "input" else FAKE_SPK
if os.environ.get("V_TEST_CAMERA") == "blank":
    # A plain grey picture instead of the camera: the room looks lit and empty, and
    # nothing from the real camera is read.
    import cv2   # noqa: E402

    class BlankCamera:
        def __init__(self, *a, **kw):
            self.frame = np.full((480, 640, 3), 110, np.uint8)

        def isOpened(self):
            return True

        def set(self, *a):
            return True

        def get(self, prop):
            return {cv2.CAP_PROP_FRAME_WIDTH: 640, cv2.CAP_PROP_FRAME_HEIGHT: 480}.get(prop, 0)

        def _noisy(self):
            # A little sensor noise, as a real camera has: an identical picture every
            # frame is (rightly) read as a frozen camera.
            noise = np.random.randint(-3, 4, self.frame.shape, dtype=np.int16)
            return np.clip(self.frame.astype(np.int16) + noise, 0, 255).astype(np.uint8)

        def read(self):
            time.sleep(1 / 15.0)
            return True, self._noisy()

        def grab(self):
            return True

        def retrieve(self):
            return True, self._noisy()

        def release(self):
            pass
    cv2.VideoCapture = BlankCamera
import winsound      # noqa: E402
import io, wave      # noqa: E402


def silent(sound, flags=0):
    try:
        with wave.open(io.BytesIO(sound)) as w:
            time.sleep(w.getnframes() / w.getframerate())
    except Exception:
        time.sleep(0.2)


winsound.PlaySound = silent
open(LOG, "w").close()
import avi_bot.dashboard.server as server_mod   # noqa: E402
if os.environ.get("V_TEST_MODEL_LOG"):
    # The lab (2026-11-14): every reply the mind gets from a model, whole, to a file the
    # mind can't see. Its own log keeps only the first 160 characters of a tool call.
    import avi_bot.body_api as _api
    import json as _json
    _think, _mlog = _api.think, os.environ["V_TEST_MODEL_LOG"]

    def _logged_think(*a, **kw):
        out = _think(*a, **kw)
        try:
            msg = ((out.get("result") or out).get("choices") or [{}])[0].get("message") or {}
            row = {"ts": time.time(), "content": msg.get("content"),
                   "tool_calls": [{"name": (c.get("function") or {}).get("name"),
                                   "arguments": (c.get("function") or {}).get("arguments")}
                                  for c in msg.get("tool_calls") or []]}
        except Exception as exc:
            row = {"ts": time.time(), "error": repr(exc)[:200]}
        with open(_mlog, "a", encoding="utf-8") as f:
            f.write(_json.dumps(row) + "\n")
        return out
    _api.think = _logged_think
import collections as _c, re as _re   # noqa: E402


def _thread_census():
    """Every 60 s: live Python threads by name (digits stripped), to a file."""
    out = os.path.join(os.environ["USERPROFILE"], "avi-remote", "thread_census.out")
    open(out, "w").close()
    while True:
        time.sleep(60)
        names = _c.Counter(_re.sub(r"\d+", "#", t.name) for t in threading.enumerate())
        with open(out, "a") as f:
            f.write(time.strftime("%H:%M:%S ") + f"total={threading.active_count()} "
                    + ", ".join(f"{n}={k}" for n, k in names.most_common(12)) + "\n")


threading.Thread(target=_thread_census, name="census", daemon=True).start()
if os.environ.get("V_TEST_FIX") == "detector":
    # Only the fix under test, on the otherwise-deployed body: every detector call on
    # one long-lived thread (the same class as the repo's server.py).
    class LockedDetector:
        """One detection at a time, always on the same thread.

        One at a time: presence, tracking, surveys, finds and every brain turn share one
        YOLO model, and ultralytics' predict is not thread-safe.

        The same thread (Milestone 3, 2026-11-10): torch on the CPU starts a pool of
        native worker threads for each thread that calls it, and never ends them. The
        body calls the detector from a new thread several times per reply (facing him,
        the reply's gesture), so the process gained ~20 OS threads and ~20 MB per heard
        line -- the "leak" behind the nightly 10+ GB. Measured: 20 calls from new threads
        took a process from 39 to 179 threads; through this one worker, 40 calls left it
        at 40.
        """

        def __init__(self, inner):
            from concurrent.futures import ThreadPoolExecutor
            self._inner = inner
            self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="detector")

        def _on_worker(self, fn, *a, **kw):
            if threading.current_thread().name.startswith("detector"):
                return fn(*a, **kw)              # already there: don't wait on itself
            return self._worker.submit(fn, *a, **kw).result()

        def everything(self, frame, **kw):
            return self._on_worker(self._inner.everything, frame, **kw)

        def __getattr__(self, name):
            attr = getattr(self._inner, name)
            if not callable(attr):
                return attr

            def on_worker(*a, **kw):
                return self._on_worker(attr, *a, **kw)
            return on_worker
    server_mod.LockedDetector = LockedDetector
# The nightly refresh (2-4 AM, > 9.5 GB) restarted the body 8 s after a reply in the
# first run and didn't exit; this test measures growth, so it is off here only.
server_mod.should_refresh = lambda *a, **k: False
if os.environ.get("V_TEST_STUB") == "say":
    # Run B: V's speaking (voice, reply gesture, per-sentence beats) replaced by an
    # instant "said"; the mind and its model calls through the body stay real.
    server_mod.Arm.body_say = lambda self, text, *a, **k: {"said": True}
if os.environ.get("V_TEST_STUB") == "motion":
    # Run C: the voice stays real; the motion around a reply (turn-and-gesture, and a
    # beat on each later sentence) does nothing.
    server_mod.Arm.body_language = lambda self, move=None: None
    server_mod.Arm.on_sentence = lambda self, i, seconds: None
if os.environ.get("V_TEST_STUB") == "voice":
    # Run D: the motion stays real (turn-and-gesture, a beat per later sentence); the
    # voice is replaced by two silent "sentences" of 1.5 s each.
    from avi_bot.voice import output as _out

    def _say(self, text, on_sentence=None):
        for i in range(2):
            if on_sentence:
                on_sentence(i, 1.5)
            time.sleep(1.5)
        return True
    _out.Speaker.say = _say
sys.exit(server_mod.main())

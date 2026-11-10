"""Milestone 3 isolation: the body's hearing pipeline, one layer at a time.

Synthetic audio only (Piper sentences, low noise, silence between); no microphone,
nothing heard is kept. V must be off: GPU numbers are system-wide, and the part
attributable to this process is system-wide minus the idle reading taken first.

    python leak_stage.py <stage> [utterances]
      vad       ear.Ear segmentation (energy VAD + buffering) only
      queue     + the body's threads and queues: frames -> ear.feed -> said -> worker,
                with the real ASR (tiny.en spot + small.en careful) in the worker
      state     + what _heard does after ASR: his_words deque, the 40-line note ring,
                a body_api.Bus event, and a spoken reply through the real Speaker
                (Piper voice; playback replaced by a sleep of the same length)
      detector  + the face-finding the body runs per line: YOLO-World everything()
                on a frame (synthetic), as find_him() does when no face is fresh
      mind      + body-to-mind: a local HTTP /events + /say server like body_api's,
                polled every 0.25 s by a mind thread, and one HTTPS round trip per line
                through urllib as providers.Chain makes them
Prints private memory and GPU every 25 utterances, with first/peak/final at the end.
"""
import collections, glob, io, json, os, queue, random, subprocess, sys, threading, time, wave
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import psutil

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.join(os.environ["USERPROFILE"], "avi")
sys.path[:0] = [ROOT, os.path.join(ROOT, "assistant")]
from avi_bot.hearing import ear as ear_mod, listener as listener_mod   # noqa: E402

STAGES = ["vad", "queue", "state", "detector", "mind"]
STAGE = sys.argv[1]
LEVEL = STAGES.index(STAGE)
N = int(sys.argv[2]) if len(sys.argv) > 2 else 300
proc = psutil.Process()


def gpu_mb():
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True).stdout
        return int(out.strip().splitlines()[0])
    except Exception:
        return -1


mem = lambda: proc.memory_info().private / 1e6
GPU_IDLE = gpu_mb()
M0 = mem()
print(f"stage={STAGE} n={N}  process start {M0:.0f} MB, GPU system-wide idle {GPU_IDLE} MB", flush=True)

# --- synthetic speech --------------------------------------------------------
from piper import PiperVoice   # noqa: E402
model = [p for p in glob.glob(os.path.join(ROOT, "**", "*.onnx"), recursive=True)
         if "ryan" not in p and os.path.exists(p + ".json")][0]
pv = PiperVoice.load(model)
WORDS = ("the quick robot looks at a blue lamp near the window while a small clock ticks softly "
         "and the desk holds seven pencils three books one cup of tea and a red notebook").split()
rng = random.Random(7)


def speak(text):
    ch = list(pv.synthesize(text))
    a = np.concatenate([c.audio_int16_array for c in ch]).astype(np.float32)
    r = ch[0].sample_rate
    t = np.linspace(0, len(a) / r, int(len(a) * ear_mod.RATE / r), endpoint=False)
    return np.interp(t, np.arange(len(a)) / r, a).astype(np.int16)


def sentence():
    w = " ".join(rng.choice(WORDS) for _ in range(rng.randint(1, 22)))
    return ("Hey V, " + w) if rng.random() < 0.5 else w.capitalize()


CLIPS = [speak(sentence()) for _ in range(40)]
noise = np.random.default_rng(1)


def frames_for(clip):
    """An utterance as the mic gives it: 0.6 s of quiet, the speech, 0.9 s of quiet."""
    quiet = lambda s: (noise.normal(0, 30, int(s * ear_mod.RATE))).astype(np.int16)
    a = np.concatenate([quiet(0.6), clip, quiet(0.9)])
    a = a[: len(a) // ear_mod.FRAME * ear_mod.FRAME]
    return a.reshape(-1, ear_mod.FRAME)


M_SETUP = mem()
print(f"after synthetic audio + Piper: {M_SETUP:.0f} MB", flush=True)

# --- the layers ----------------------------------------------------------------
listener = listener_mod.Listener()
ear = ear_mod.Ear(listener)
hearing = None
if LEVEL >= 1:
    spot = ear_mod.load_asr(ear_mod.SPOT_MODEL, hint="Hey V")
    careful = ear_mod.load_asr(ear_mod.ASR_MODEL, hint=ear_mod.CAREFUL_HINT)
    hearing = ear_mod.Hearing(spot, careful)
speaker = bus = None
his_words, notes = collections.deque(maxlen=8), []
if LEVEL >= 2:
    from avi_bot import body_api
    from avi_bot.voice import output as output_mod, tts as tts_mod
    bus = body_api.Bus()

    def silent_play(wav_bytes):
        with wave.open(io.BytesIO(wav_bytes)) as w:
            time.sleep(w.getnframes() / w.getframerate() / 8)   # an eighth of real time
    voice_model = os.path.join(ROOT, "assistant", "en_US-ryan-high.onnx")
    speaker = output_mod.Speaker(voice=tts_mod.Voice(backends=[tts_mod.Piper(model=voice_model),
                                                               tts_mod.Silent()]),
                                 enabled=lambda: True, note=lambda s: None, play=silent_play)
detector = None
if LEVEL >= 3:
    os.chdir(os.path.join(ROOT, "assistant"))
    from detector import DeskDetector
    detector = DeskDetector()
    FRAME_IMG = (np.random.default_rng(2).random((720, 1280, 3)) * 255).astype(np.uint8)
mind_seen = [0]
polls = [0, 0]   # polls made, events received
if LEVEL >= 4:
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            after = int(self.path.split("after=")[-1]) if "after=" in self.path else 0
            ev, _head = bus.after(after)   # (events, head seq), not a list
            body = json.dumps({"events": ev}, default=str).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0)); data = json.loads(self.rfile.read(n) or b"{}")
            speaker.say(data.get("text", "ok"))
            body = b'{"said": true}'
            self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 8799), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def mind():
        last = 0
        while True:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:8799/events?after={last}", timeout=5) as r:
                    evs = json.loads(r.read())["events"]
                polls[0] += 1; polls[1] += len(evs)
                for e in evs:
                    seq = e.get("seq", 0) if isinstance(e, dict) else 0
                    if seq <= last:
                        continue
                    last = seq
                    if (e.get("kind") if isinstance(e, dict) else None) == "reply":
                        mind_seen[0] += 1
                        # one HTTPS round trip, as the body makes for each model call
                        try:
                            urllib.request.urlopen("https://www.google.com/generate_204", timeout=10).read()
                        except Exception as exc:
                            print("https:", exc, flush=True)
                        req = urllib.request.Request("http://127.0.0.1:8799/say", method="POST",
                                                     data=json.dumps({"text": "Got it, the lamp is on."}).encode())
                        urllib.request.urlopen(req, timeout=10).read()
            except Exception as exc:
                print("mind:", exc, flush=True)
            time.sleep(0.25)
    threading.Thread(target=mind, daemon=True).start()

M_LOADED, G_LOADED = mem(), gpu_mb()
print(f"layers loaded: {M_LOADED:.0f} MB, GPU system-wide {G_LOADED} MB "
      f"(+{G_LOADED - GPU_IDLE} over idle)", flush=True)


def after_asr(kind, text):
    """What _heard does with words meant for V (stage state and up)."""
    t0 = time.time()
    his_words.append((t0, text))
    notes.append(f"{time.strftime('%H:%M:%S')}  heard {len(text.split())} words"); del notes[:-40]
    bus.publish("reply", {"text": text, "called": True, "named": True, "since_v": None})
    if detector is not None:
        detector.everything(FRAME_IMG, min_conf=0.35)
    if LEVEL < 4:
        speaker.say("Got it, the lamp is on.")


done = [0]
said = queue.Queue(maxsize=8)


def worker():
    while True:
        samples, began = said.get()
        got = hearing.hear(samples, began)
        if done[0] < 5 or os.environ.get("STAGE_DEBUG"):
            print(f"  heard[{done[0]}]: {len(samples)/ear_mod.RATE:.1f}s -> {got!r}", flush=True)
        if got and LEVEL >= 2:
            after_asr(*got) if got[0] in ("command", "followup") else None
        done[0] += 1


if LEVEL >= 1:
    threading.Thread(target=worker, daemon=True).start()
frames_q = queue.Queue(maxsize=250)


def producer():
    k = 0
    while True:
        for f in frames_for(CLIPS[k % len(CLIPS)]):
            frames_q.put(f.copy())
            time.sleep(0.02 if LEVEL >= 1 else 0)      # 4x real time once ASR runs
        k += 1


threading.Thread(target=producer, daemon=True).start()
utt, peak, first = 0, 0.0, None
while utt < N:
    hearing and hearing.seen_someone()
    u = ear.feed(frames_q.get())
    if u is None:
        continue
    utt += 1
    if LEVEL >= 1:
        said.put((u, ear.last_began))
    if utt == 1:
        first = mem()
    peak = max(peak, mem())
    if utt % 25 == 0 or utt == 1:
        print(f"{STAGE} {utt}: {mem():.0f} MB (+{mem() - M_LOADED:.0f} over loaded), "
              f"GPU {gpu_mb()} MB system-wide, asr done {done[0]}, mind saw {mind_seen[0]}, "
              f"bus seq {bus.seq if bus else 0}, polls {polls[0]}/{polls[1]}", flush=True)
end = time.time() + 60
while LEVEL >= 1 and done[0] < N and time.time() < end:
    time.sleep(0.5)
time.sleep(3)
final = mem()
print(f"RESULT {STAGE}: loaded {M_LOADED:.0f} MB | after 1st {first:.0f} | peak {max(peak, final):.0f} | "
      f"final {final:.0f} | growth 25->{N}: see lines | GPU final {gpu_mb()} MB system-wide "
      f"(idle {GPU_IDLE}) | utterances {utt}, asr {done[0]}, mind {mind_seen[0]}", flush=True)

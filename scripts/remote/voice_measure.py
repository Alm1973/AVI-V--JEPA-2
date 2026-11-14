"""Can V tell his voice from his music by how it sounds? (plan step 2, 2026-11-13)

V stays OFF: no body, no mind, no arm. Only the ReSpeaker Lite plays and listens. It
measures, and builds nothing: if no single cut-off lets through 95% or more of his lines
and 1% or less of the music, the voice match is not built.

THE MODEL: WeSpeaker ResNet34 (VoxCeleb), ~/avi/assistant/models/wespeaker/
speaker-embedding.onnx (Apache-2.0; size and SHA-256 checked on download). 80-band
log-mel features, 25 ms Hamming windows every 10 ms, mean-normalised, computed here in
numpy; one 256-number voice vector per utterance; likeness = cosine.

WHAT HE DOES (about 5 minutes; his phone's music on as usual, 2 ft left of the board)
  1. Twelve times V says "Line N. Say: <a short line>". He says it, normal voice.
  2. "Stay quiet for forty seconds": music only.
  3. He stays quiet while V says four lines, and while a second synthetic voice says
     three lines through the same speaker.

WHAT IS COMPARED: his voiceprint is the mean of his first six lines (as V would learn
it from his wakes); his last six lines, the music, V's own voice and the second voice
are each scored against it. Scores and counts only. No voice vector, voiceprint,
audio or transcript is written anywhere; words are only compared with the line he was
asked to say, to know which utterances were his.

    python voice_measure.py            # needs him at his chair, music on
    python voice_measure.py --check    # refusals only, no sound
    python voice_measure.py --self     # no microphone, no sound: the model on V's
                                       # synthetic voices only, to check the pipeline
"""
import json, os, sys, time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import audio_measure as am                                 # noqa: E402
import chair_test as ct                                    # noqa: E402

RATE = 16000
MODEL = os.path.join(os.environ["USERPROFILE"], "avi", "assistant", "models", "wespeaker",
                     "speaker-embedding.onnx")
LINES = ["Hey V, what time is it?", "Can you turn the lamp off?", "I'm going to bed soon.",
         "Hey V, look at my desk.", "What's the weather like tomorrow?",
         "Remind me about the test on Friday.", "Hey V, wake me up at seven.",
         "No, that's fine, thanks.", "Where did I leave my phone?",
         "Hey V, play something quieter.", "Yes, go ahead.", "What did you find out today?"]
ENROL = 6
OUT = {}


def say(msg):
    print(msg, flush=True)


# --- the voice vector -------------------------------------------------------------
def _mel(n_fft=512, n_mels=80, low=20.0, high=8000.0, rate=RATE):
    """Triangular filters on the mel scale, Kaldi's way (1127 ln(1 + f/700))."""
    mel = lambda f: 1127.0 * np.log(1.0 + f / 700.0)
    lo, hi = mel(low), mel(high)
    centres = np.linspace(lo, hi, n_mels + 2)
    bins = mel(np.arange(n_fft // 2 + 1) * rate / n_fft)
    fb = np.zeros((n_mels, n_fft // 2 + 1), np.float32)
    for m in range(n_mels):
        left, c, right = centres[m], centres[m + 1], centres[m + 2]
        up = (bins - left) / (c - left)
        down = (right - bins) / (right - c)
        fb[m] = np.clip(np.minimum(up, down), 0.0, None)
    return fb


MEL = _mel()
WINDOW = np.hamming(400).astype(np.float32)


def features(samples):
    """80-band log-mel features of int16-scale audio, mean-normalised: [T, 80]."""
    x = np.asarray(samples, dtype=np.float32)
    n = 1 + (len(x) - 400) // 160
    if n < 1:
        return np.zeros((0, 80), np.float32)
    idx = np.arange(400)[None, :] + 160 * np.arange(n)[:, None]
    f = x[idx]
    f = f - f.mean(axis=1, keepdims=True)                    # no DC
    f = np.concatenate([f[:, :1] * (1 - 0.97), f[:, 1:] - 0.97 * f[:, :-1]], axis=1)   # pre-emphasis
    p = np.abs(np.fft.rfft(f * WINDOW, 512)) ** 2
    e = np.log(np.maximum(p @ MEL.T, np.finfo(np.float32).eps))
    return (e - e.mean(axis=0, keepdims=True)).astype(np.float32)


class Voice:
    def __init__(self, path=MODEL):
        import onnxruntime as ort
        so = ort.SessionOptions()
        so.intra_op_num_threads = 2
        self.s = ort.InferenceSession(path, so, providers=["CPUExecutionProvider"])
        self.name = self.s.get_inputs()[0].name

    def vector(self, samples):
        f = features(samples)
        if len(f) < 50:                                       # under half a second
            return None
        v = self.s.run(None, {self.name: f[None]})[0][0]
        return v / (np.linalg.norm(v) or 1.0)


def cos(a, b):
    return float(np.dot(a, b))


# --- the analysis ---------------------------------------------------------------------
def analyse(his, music, v_own, other):
    """Each a list of voice vectors. Enrol on his first ENROL, test on the rest; find
    whether one cut-off passes >= 95% of his and <= 1% of the music."""
    if len(his) < ENROL + 2:
        return {"enough": False, "his_lines": len(his)}
    print_ = np.mean(his[:ENROL], axis=0)
    print_ = print_ / np.linalg.norm(print_)
    score = lambda vs: sorted(round(cos(print_, v), 3) for v in vs)
    s_his, s_music, s_v, s_other = score(his[ENROL:]), score(music), score(v_own), score(other)
    # Leave one out over all his lines, for a fairer view of his own spread.
    loo = []
    for i, v in enumerate(his):
        rest = [w for j, w in enumerate(his) if j != i]
        m = np.mean(rest, axis=0)
        loo.append(round(cos(m / np.linalg.norm(m), v), 3))
    best = None
    for t in np.arange(0.0, 1.0, 0.01):
        ok_his = sum(x >= t for x in loo) / len(loo)
        bad_music = (sum(x >= t for x in s_music) / len(s_music)) if s_music else 0.0
        if ok_his >= 0.95 and bad_music <= 0.01 and best is None:
            best = {"lowest_cut_off": round(float(t), 2)}
        if ok_his >= 0.95 and bad_music <= 0.01:
            best.update(highest_cut_off=round(float(t), 2), his_passed=round(ok_his, 2),
                        music_passed=round(bad_music, 3))
    if best is not None:
        # The middle of the cut-offs that work leaves the most room either way.
        best["cut_off"] = round((best["lowest_cut_off"] + best["highest_cut_off"]) / 2, 2)
        best["gap"] = round(min(loo) - (max(s_music) if s_music else 0.0), 3)
    return {"enough": True, "his_lines": len(his), "music_pieces": len(s_music),
            "his_held_out": s_his, "his_leave_one_out": sorted(loo), "music": s_music,
            "v_own_voice": s_v, "other_voice": s_other, "separable": best is not None,
            "best": best}


# --- the session -------------------------------------------------------------------------
def self_check():
    """No microphone, no sound: V's two synthetic voices, several lines each. The same
    voice should score higher with itself than with the other one."""
    ryan, amy = am.voices()
    voice = Voice()
    vs = {}
    for name, model in (("ryan", ryan), ("amy", amy)):
        vs[name] = []
        for text in LINES[:6]:
            a, rate = am.synth(model, text, 1.0)
            v = voice.vector(am.to16k(a, rate))
            if v is not None:
                vs[name].append(v)
    pr = np.mean(vs["ryan"][:3], axis=0)
    pr /= np.linalg.norm(pr)
    same = [round(cos(pr, v), 3) for v in vs["ryan"][3:]]
    other = [round(cos(pr, v), 3) for v in vs["amy"]]
    OUT["self_check"] = {"same_voice": same, "other_voice": other,
                         "same_above_other": min(same) > max(other)}
    say("self check: " + json.dumps(OUT["self_check"]))
    print("JSON " + json.dumps(OUT))
    print("RESULT: " + ("PASS" if OUT["self_check"]["same_above_other"] else "FAIL"))
    return 0 if OUT["self_check"]["same_above_other"] else 1


def run():
    from avi_bot.voice import output as output_mod
    from avi_bot.hearing import listener as listener_mod
    if "--self" in sys.argv[1:]:
        return self_check()
    ok, why, found, rs_mic, rs_spk = ct.checks()
    found["model"] = os.path.exists(MODEL)
    say("checks: " + json.dumps(found))
    if not ok or not found["model"]:
        say("NOT RUN: " + "; ".join(why + ([] if found["model"] else ["the voice model is missing"])))
        print("RESULT: NOT RUN")
        return 2
    if "--check" in sys.argv[1:]:
        print("RESULT: CHECKS PASS (nothing played)")
        return 0
    voice = Voice()
    ryan, amy = am.voices()
    tuned = am.tts_mod.Piper(model=ryan, tuning=lambda: {"speed": 1.15, "pitch": 1.0})
    v_play = output_mod.device_play(am.sd, rs_spk)
    careful = am.ear_mod.load_asr(am.ear_mod.ASR_MODEL, hint=am.ear_mod.CAREFUL_HINT)
    mic = am.TimedMic(rs_mic)
    mic.stream.start()
    time.sleep(1.0)
    mic.take()
    time.sleep(4.0)
    _, blocks = mic.take()
    seed = np.concatenate(blocks).astype(np.float32)
    OUT["background_dbfs"] = am.db(np.median(am.frames_rms(seed)))
    say(f"background: {OUT['background_dbfs']} dBFS")

    def v_says(samples, rate, listen):
        mic.take()
        t_on = time.time()
        v_play(output_mod.to_wav(samples, rate))
        t_off = time.time()
        time.sleep(listen)
        times, blocks = mic.take()
        return times, np.concatenate(blocks).astype(np.float32), t_on, t_off

    def heard(times, x, t_on, t_off, gate=True):
        """Utterances as V's ear would pass them (with the gate), or all of them (without)."""
        path = listener_mod.PATH_S if gate else 0.0
        if gate:
            utts, _ = am.gate_utterances(times, x, t_on, t_off, v_play.padded_s, path, seed=seed)
        else:
            utts, _ = am.gate_utterances(times, x, 0.0, 0.0, 0.0, 0.0, seed=seed)
        return utts

    his, music, v_own, other, unclear = [], [], [], [], 0
    a, r = tuned.synth("Hi. This is the voice test. Leave your music on. Each time, say the line "
                       "I give you, in your normal voice.")
    v_says(np.asarray(a), r, 1.0)
    for i, line in enumerate(LINES):
        a, r = tuned.synth(f"Line {i + 1}. Say: {line}")
        times, x, t_on, t_off = v_says(np.asarray(a), r, 6.0)
        got = False
        for u in heard(times, x, t_on, t_off):
            text = careful(u["audio"])
            match = am.like(text, line)[0]
            del text
            vec = voice.vector(u["audio"])
            if vec is None:
                continue
            if match >= 0.5 and not got:
                his.append(vec)
                got = True
            else:
                music.append(vec)                              # passed on, and not his line
        unclear += not got
        say(f"line {i + 1}: {'his' if got else 'not found'}; passed on so far: his {len(his)}, other {len(music)}")
        del x
    a, r = tuned.synth("Now stay quiet for forty seconds. Leave the music on.")
    times, x, t_on, t_off = v_says(np.asarray(a), r, 40.0)
    for u in heard(times, x, t_on, t_off):
        vec = voice.vector(u["audio"])
        if vec is not None:
            music.append(vec)
    start = int((t_off + 1.0 - times[0]) * RATE)
    for i in range(max(0, start), len(x) - 2 * RATE, 2 * RATE):  # plus every 2 s of it
        vec = voice.vector(x[i:i + 2 * RATE])
        if vec is not None:
            music.append(vec)
    del x
    say(f"music pieces: {len(music)}")
    # From here on, a failure must not lose his lines and the music above.
    try:
        own_and_other(tuned, amy, v_says, heard, voice, v_own, other)
    except Exception as exc:
        OUT["part_3_failed"] = repr(exc)[:200]
        say(f"part 3 failed, scoring what there is: {exc!r}")
    a, r = tuned.synth("That's the end of the voice test. Thank you.")
    v_says(np.asarray(a), r, 0.5)
    mic.stream.stop()
    mic.stream.close()
    OUT["lines_not_found"] = unclear
    OUT["result"] = analyse(his, music, v_own, other)
    del his, music, v_own, other
    OUT["playback_unchanged"] = am.endpoint("get") == found["playback"]
    say("result: " + json.dumps(OUT["result"]))
    say(f"playback devices unchanged: {OUT['playback_unchanged']}")
    print("JSON " + json.dumps(OUT))
    print("RESULT: " + ("SEPARABLE" if OUT["result"].get("separable") else "NOT SEPARABLE"))
    return 0


def own_and_other(tuned, amy, v_says, heard, voice, v_own, other):
    """Part 3: V's own voice and a second voice, from the board's speaker."""
    a, r = tuned.synth("Stay quiet while I say a few things.")
    v_says(np.asarray(a), r, 1.0)
    for line in am.LINES[:4]:
        a, r = tuned.synth(line)
        times, x, t_on, t_off = v_says(np.asarray(a), r, 1.5)
        for u in heard(times, x, t_on, t_off, gate=False):     # its own voice, coming back
            vec = voice.vector(u["audio"])
            if vec is not None:
                v_own.append(vec)
        del x
    for line in LINES[:3]:
        a, r = am.synth(amy, line, 1.0)
        # am.synth gives int16 samples; to_wav wants -1..1. Passed as they were, they were
        # clipped into a loud square wave (it hurt his ears, 2026-11-13). Scaled, and at
        # half level, below V's own voice.
        times, x, t_on, t_off = v_says(0.5 * a.astype(np.float32) / 32767.0, r, 1.5)
        for u in heard(times, x, t_on, t_off, gate=False):
            vec = voice.vector(u["audio"])
            if vec is not None:
                other.append(vec)
        del x


if __name__ == "__main__":
    sys.exit(run())

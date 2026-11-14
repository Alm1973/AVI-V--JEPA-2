"""ReSpeaker Lite measurements with synthetic speech only (2026-11-12). V stays off:
this starts no body, no mind, no arm; it opens the sound devices by itself.

What it plays (about 40 s of sound in all, at whatever volume Windows is set to):
  - V's own voice (Piper "ryan", V's speed), through the board and through the laptop;
  - a second synthetic voice standing in for a person, through the laptop speakers.
What it listens with: the board's microphone, and the laptop's own microphone array as
an outside witness that the board does not process.

PRIVACY. The microphones are real and are open for about a minute. Nothing they pick
up is written anywhere: samples live in memory, are reduced to numbers, and are
dropped. No transcript is printed or kept: recognised words are only compared with
the two known synthetic sentences and reported as a ratio. No device setting is read
for writing or changed; volumes are read if the tool for that is installed.

    python audio_measure.py            # prints numbers, then one JSON line
    python audio_measure.py aec        # the follow-up: does the board remove its own playback?

The follow-up exists because the first run could not answer that. The laptop's own
microphones cancel the laptop's own speakers, so they are no witness for sound from
there, and the board levels everything with automatic gain. So: one long passage of
V's voice through the board at three digital levels, and for each two-second stretch
how alike the played signal and the microphone's signal are (a number that does not
care about gain). A canceller that works drives that number down as it adapts.
"""
import glob, json, os, re, sys, threading, time

import numpy as np

ROOT = os.path.join(os.environ["USERPROFILE"], "avi")
sys.path[:0] = [ROOT, os.path.join(ROOT, "assistant")]
import sounddevice as sd                                    # noqa: E402
from avi_bot.hearing import ear as ear_mod                  # noqa: E402
from avi_bot.voice import tts as tts_mod                    # noqa: E402
# Every mode here leaves the playback devices as it found them; `turns` touches none.

RATE, FRAME = ear_mod.RATE, ear_mod.FRAME
V_TEXT = "This is a test of my own voice. Seven green boats sail past the old stone bridge."
P_TEXT = "Hey V, what is the capital of France? Please answer in one short sentence."
OUT = {}


def say(msg):
    print(msg, flush=True)


def db(x):
    return round(20.0 * np.log10(max(float(x), 1e-9) / 32768.0), 1)


def ratio_db(a, b):
    return round(20.0 * np.log10(max(float(a), 1e-9) / max(float(b), 1e-9)), 1)


def find(kind, names):
    """First MME device whose name has one of `names`, as V's own rule does it."""
    return ear_mod.pick_device(sd, kind, names)


def voices():
    models = [p for p in glob.glob(os.path.join(ROOT, "**", "*.onnx"), recursive=True)
              if os.path.exists(p + ".json")]
    ryan = [p for p in models if "ryan" in os.path.basename(p).lower()]
    other = sorted((p for p in models if "ryan" not in os.path.basename(p).lower()),
                   key=lambda p: "amy" not in os.path.basename(p).lower())
    return (ryan or models)[0], (other or models)[0]


def synth(model, text, speed):
    samples, rate = tts_mod.Piper(model=model, tuning=lambda: {"speed": speed, "pitch": 1.0}).synth(text)
    a = (np.clip(np.asarray(samples, dtype=np.float32), -1, 1) * 32767).astype(np.int16)
    return a, rate


def to16k(a, rate):
    t = np.linspace(0, len(a) / rate, int(len(a) * RATE / rate), endpoint=False)
    return np.interp(t, np.arange(len(a)) / rate, a.astype(np.float32))


class Mic:
    """One input device, every channel, into memory only."""

    def __init__(self, device):
        self.device = device
        self.ch = sd.query_devices(device)["max_input_channels"]
        self.blocks = []
        self.stream = sd.InputStream(device=device, samplerate=RATE, channels=self.ch,
                                     dtype="int16", blocksize=FRAME,
                                     callback=lambda d, n, t, s: self.blocks.append(d.copy()))

    def take(self):
        got, self.blocks = self.blocks, []
        return np.concatenate(got).astype(np.float32) if got else np.zeros((0, self.ch), np.float32)


def play(device, samples, rate, gain=1.0, delay=0.0):
    gain = 1.0 if gain is None else gain

    def run():
        time.sleep(delay)
        a = (samples.astype(np.float32) * gain).astype(np.int16)
        with sd.OutputStream(device=device, samplerate=rate, channels=1, dtype="int16") as s:
            s.write(np.concatenate([a, np.zeros(int(0.4 * rate), np.int16)]).reshape(-1, 1))
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def frames_rms(x):
    n = len(x) // FRAME
    return np.sqrt((x[:n * FRAME].reshape(n, FRAME) ** 2).mean(axis=1)) if n else np.zeros(0)


def align(mic, ref):
    """(lag in samples, normalised correlation at that lag) of ref inside mic."""
    n = 1 << int(np.ceil(np.log2(len(mic) + len(ref))))
    c = np.fft.irfft(np.fft.rfft(mic, n) * np.conj(np.fft.rfft(ref, n)), n)[:max(1, len(mic) - len(ref) // 2)]
    lag = int(np.argmax(np.abs(c)))
    seg = mic[lag:lag + len(ref)]
    norm = float(np.linalg.norm(seg) * np.linalg.norm(ref[:len(seg)]))
    return lag, (abs(float(c[lag])) / norm if norm else 0.0)


def measure(mic, ref, floor):
    """How much of `ref` is in one channel `mic`: level while ref is voiced, how far
    above the room's floor, how alike the waveforms and the loudness curves are."""
    if len(mic) < len(ref) // 2:
        return {"error": "too little audio"}
    lag, corr = align(mic, ref)
    seg = mic[lag:lag + len(ref)]
    r, m = frames_rms(ref[:len(seg)]), frames_rms(seg)
    voiced = r > 0.1 * r.max()
    level = float(np.sqrt((m[voiced] ** 2).mean())) if voiced.any() else 0.0
    over = float(np.sqrt(max(level ** 2 - floor ** 2, 1e-9)))       # with the room's noise taken out
    env = float(np.corrcoef(r, m)[0, 1]) if len(r) > 3 and m.std() > 0 else 0.0
    thirds = [float(np.sqrt((x ** 2).mean())) for x in np.array_split(m[voiced], 3)] if voiced.sum() >= 3 else []
    return {"lag_ms": round(1000.0 * lag / RATE), "dbfs": db(level), "over_floor_db": ratio_db(level, floor),
            "power": over, "wave_corr": round(corr, 3), "env_corr": round(env, 2),
            "thirds_dbfs": [db(x) for x in thirds], "peak_dbfs": db(np.abs(seg).max() if len(seg) else 0)}


def detect(x):
    """V's own utterance detector (no echo gate), on one channel: what it would pass on."""
    ear = ear_mod.Ear()
    out, loud = [], 0
    for i in range(0, len(x) - FRAME + 1, FRAME):
        f = x[i:i + FRAME].astype(np.int16)
        loud += ear_mod.rms(f) >= ear.threshold()
        u = ear.feed(f)
        if u is not None:
            out.append(u)
    return out, ear, loud


WORDS = re.compile(r"[a-z']+")


def like(heard, text):
    """Share of the recognised words that are in a known sentence. The words
    themselves are never printed."""
    h, t = WORDS.findall((heard or "").lower()), set(WORDS.findall(text.lower()))
    return (round(sum(w in t for w in h) / len(h), 2) if h else 0.0), len(h)


def volumes():
    try:
        from pycaw.pycaw import AudioUtilities
        out = {}
        for d in AudioUtilities.GetAllDevices():
            name = str(d.FriendlyName or "")
            if re.search("respeaker|realtek|smart sound", name, re.I) and str(d.state).endswith("Active"):
                try:
                    v = d.EndpointVolume
                    out[name] = {"volume": round(v.GetMasterVolumeLevelScalar(), 2), "muted": bool(v.GetMute())}
                except Exception:
                    pass
        return out or "none read"
    except Exception as exc:
        return f"not read ({type(exc).__name__})"


def main():
    rs_mic, rs_spk = find("input", ("respeaker",)), find("output", ("respeaker",))
    lap_mic, lap_spk = find("input", ("microphone array",)), find("output", ("speakers (realtek",))
    names = {k: (None if i is None else sd.query_devices(i)["name"]) for k, i in
             (("board mic", rs_mic), ("board speaker", rs_spk), ("witness mic", lap_mic), ("laptop speaker", lap_spk))}
    say("devices: " + json.dumps(names))
    if None in (rs_mic, rs_spk, lap_spk):
        say("FAIL: a device is missing")
        return 1
    OUT["devices"], OUT["volumes"] = names, volumes()
    say("volumes (read only): " + json.dumps(OUT["volumes"]))
    ryan, other = voices()
    v, v_rate = synth(ryan, V_TEXT, 1.15)
    p, p_rate = synth(other, P_TEXT, 1.0)
    v16, p16 = to16k(v, v_rate), to16k(p, p_rate)
    fr = frames_rms(v16)
    OUT["v_voice"] = {"model": os.path.basename(ryan), "rate": v_rate, "seconds": round(len(v) / v_rate, 1),
                      "peak_dbfs": db(np.abs(v).max()), "voiced_rms_dbfs": db(np.sqrt((fr[fr > 0.1 * fr.max()] ** 2).mean()))}
    say("V's voice as sent: " + json.dumps(OUT["v_voice"]))
    asr = ear_mod.load_asr(ear_mod.SPOT_MODEL, hint="Hey V")
    mics = {"board": Mic(rs_mic)}
    if lap_mic is not None:
        mics["witness"] = Mic(lap_mic)
    for m in mics.values():
        m.stream.start()
    time.sleep(1.0)
    for m in mics.values():
        m.take()

    def run(name, plays, seconds, refs):
        """Play, listen, reduce to numbers. refs: {label: 16 kHz reference}."""
        for m in mics.values():
            m.take()
        threads = [play(*a, **k) for a, k in plays]
        time.sleep(seconds)
        for t in threads:
            t.join(timeout=5)
        res = {}
        for mic_name, m in mics.items():
            x = m.take()
            for ch in range(x.shape[1]):
                key = f"{mic_name}{ch}"
                one = {lab: measure(x[:, ch], ref, FLOOR.get(key, 1.0)) for lab, ref in refs.items()}
                utts, ear, loud = detect(x[:, ch])
                one["detector"] = {"utterances": len(utts), "loud_frames": int(loud),
                                   "threshold": round(ear.threshold()), "clicks": ear.clicks}
                if mic_name == "board" and utts:
                    heard = " ".join(asr(u) for u in utts)
                    one["heard"] = {"like_v": like(heard, V_TEXT)[0], "like_person": like(heard, P_TEXT)[0],
                                    "words": like(heard, V_TEXT)[1],
                                    "echo_of_v": bool(ear_mod.echo_of(heard, V_TEXT)),
                                    "wake": bool(ear_mod.wake_split(heard)[0])}
                    del heard
                res[key] = one
            del x
        OUT[name] = res
        say(f"{name}: " + json.dumps(res))
        time.sleep(1.0)
        return res

    # 0. The room with nothing playing.
    FLOOR = {}
    for m in mics.values():
        m.take()
    time.sleep(4.0)
    quiet = {}
    for mic_name, m in mics.items():
        x = m.take()
        for ch in range(x.shape[1]):
            fr_ = frames_rms(x[:, ch])
            FLOOR[f"{mic_name}{ch}"] = float(np.median(fr_)) if len(fr_) else 1.0
            utts, ear, loud = detect(x[:, ch])
            quiet[f"{mic_name}{ch}"] = {"floor_rms": round(FLOOR[f"{mic_name}{ch}"], 1), "floor_dbfs": db(FLOOR[f"{mic_name}{ch}"]),
                                        "loudest_frame_dbfs": db(fr_.max() if len(fr_) else 0),
                                        "detector_threshold": round(ear.threshold()), "utterances": len(utts)}
        del x
    OUT["quiet"] = quiet
    OUT["room_was_quiet"] = all(q["utterances"] == 0 for q in quiet.values())
    say("quiet room: " + json.dumps(quiet))

    vlen, plen = len(v) / v_rate, len(p) / p_rate
    run("v_through_board_1", [((rs_spk, v, v_rate), {})], vlen + 1.5, {"v": v16})
    run("v_through_board_2", [((rs_spk, v, v_rate), {})], vlen + 1.5, {"v": v16})
    run("v_through_laptop", [((lap_spk, v, v_rate), {})], vlen + 1.5, {"v": v16})
    run("person_through_laptop", [((lap_spk, p, p_rate), {})], plen + 1.5, {"person": p16})
    run("person_12db_quieter", [((lap_spk, p, p_rate), {"gain": 0.25})], plen + 1.5, {"person": p16 * 0.25})
    run("both_at_once", [((rs_spk, v, v_rate), {}), ((lap_spk, p, p_rate), {"delay": 0.8})],
        max(vlen, plen + 0.8) + 1.5, {"v": v16, "person": p16})
    for m in mics.values():
        m.stream.stop()
        m.stream.close()

    # What the numbers say together.
    def pw(run_name, key, lab):
        return (OUT[run_name].get(key) or {}).get(lab, {}).get("power")
    s = {}
    b, w = "board0", "witness0"
    if all(pw(*a) for a in (("v_through_board_2", w, "v"), ("v_through_laptop", w, "v"),
                            ("v_through_board_2", b, "v"), ("v_through_laptop", b, "v"))):
        # The same sentence from two speakers. The witness mic says how much louder one
        # is than the other in the room; the board's mic should say the same unless the
        # board removed what it played itself.
        s["room_says_board_vs_laptop_db"] = ratio_db(pw("v_through_board_2", w, "v"), pw("v_through_laptop", w, "v"))
        s["board_mic_says_db"] = ratio_db(pw("v_through_board_2", b, "v"), pw("v_through_laptop", b, "v"))
        s["own_voice_removed_db"] = round(s["room_says_board_vs_laptop_db"] - s["board_mic_says_db"], 1)
    if pw("person_through_laptop", b, "person") and pw("person_12db_quieter", b, "person"):
        s["board_mic_drop_for_12db_quieter_db"] = ratio_db(pw("person_through_laptop", b, "person"),
                                                           pw("person_12db_quieter", b, "person"))
        if pw("person_through_laptop", w, "person") and pw("person_12db_quieter", w, "person"):
            s["witness_drop_for_12db_quieter_db"] = ratio_db(pw("person_through_laptop", w, "person"),
                                                             pw("person_12db_quieter", w, "person"))
    if pw("v_through_board_2", b, "v") and pw("person_through_laptop", b, "person"):
        s["own_voice_vs_person_at_board_mic_db"] = ratio_db(pw("v_through_board_2", b, "v"),
                                                            pw("person_through_laptop", b, "person"))
    OUT["summary"] = s
    say("summary: " + json.dumps(s))
    print("JSON " + json.dumps(OUT))
    print("RESULT: DONE")
    return 0


LONG = ("This is a longer test of my own voice, so that anything that adapts has time to. "
        "Seven green boats sail past the old stone bridge while the lamp by the window flickers. "
        "Nine quiet clocks count the minutes until the morning train leaves the valley.")


def windows(mic, ref, lag, seconds=2.0):
    """For each stretch: (normalised correlation, level dBFS) of mic against ref."""
    n, out = int(seconds * RATE), []
    for i in range(0, len(ref) - n + 1, n):
        m, r = mic[lag + i:lag + i + n], ref[i:i + n]
        if len(m) < n:
            break
        norm = float(np.linalg.norm(m) * np.linalg.norm(r))
        out.append((round(abs(float(np.dot(m, r))) / norm, 2) if norm else 0.0,
                    db(np.sqrt((m ** 2).mean()))))
    return out


def aec():
    rs_mic, rs_spk = find("input", ("respeaker",)), find("output", ("respeaker",))
    lap_mic = find("input", ("microphone array",))
    if None in (rs_mic, rs_spk, lap_mic):
        say("FAIL: a device is missing")
        return 1
    ryan, _ = voices()
    v, rate = synth(ryan, LONG, 1.15)
    v16 = to16k(v, rate)
    asr = ear_mod.load_asr(ear_mod.SPOT_MODEL, hint="Hey V")
    mics = {"board": Mic(rs_mic), "witness": Mic(lap_mic)}
    for m in mics.values():
        m.stream.start()
    time.sleep(1.0)

    def quiet(seconds, label):
        for m in mics.values():
            m.take()
        time.sleep(seconds)
        res = {}
        for name, m in mics.items():
            x = m.take()[:, 0]
            sec = [db(np.sqrt((x[i:i + RATE] ** 2).mean())) for i in range(0, len(x) - RATE + 1, RATE)]
            utts, ear, loud = detect(x)
            res[name] = {"per_second_dbfs": sec, "detector_threshold_at_end": round(ear.threshold()),
                         "utterances": len(utts)}
            del x
        OUT[label] = res
        say(f"{label}: " + json.dumps(res))

    quiet(5.0, "quiet_before")
    for gain_db in (-24, -12, 0):
        for m in mics.values():
            m.take()
        t = play(rs_spk, v, rate, gain=10 ** (gain_db / 20.0))
        time.sleep(len(v) / rate + 1.0)
        t.join(timeout=8)
        res = {}
        for name, m in mics.items():
            x = m.take()[:, 0]
            lag, corr = align(x, v16)
            w = windows(x, v16, lag)
            one = {"lag_ms": round(1000.0 * lag / RATE), "whole_corr": round(corr, 3),
                   "corr_each_2s": [c for c, _ in w], "dbfs_each_2s": [d for _, d in w],
                   "peak_dbfs": db(np.abs(x).max() if len(x) else 0)}
            if name == "board":
                utts, ear, loud = detect(x)
                heard = " ".join(asr(u) for u in utts)
                one["detector"] = {"utterances": len(utts), "loud_frames": int(loud)}
                one["heard"] = {"like_v": like(heard, LONG)[0], "words": like(heard, LONG)[1],
                                "of": len(WORDS.findall(LONG.lower())),
                                "echo_of_v": bool(ear_mod.echo_of(heard, LONG)),
                                "wake": bool(ear_mod.wake_split(heard)[0])}
                del heard
            res[name] = one
            del x
        OUT[f"v_through_board_{gain_db}db"] = res
        say(f"V through the board at {gain_db} dB: " + json.dumps(res))
        time.sleep(1.0)
    quiet(12.0, "quiet_after")
    for m in mics.values():
        m.stream.stop()
        m.stream.close()
    print("JSON " + json.dumps(OUT))
    print("RESULT: DONE")
    return 0


VOLUME_PS1 = os.path.join(os.environ["USERPROFILE"], "avi-remote", "endpoint_volume.ps1")
LAPTOP = "Speakers (Realtek"


def endpoint(*args):
    import subprocess
    out = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", VOLUME_PS1,
                          *[str(a) for a in args]], capture_output=True, text=True).stdout
    return [l.split("|") for l in out.splitlines() if "|" in l]


def outside():
    """How the board hears a voice that is not its own (his OK, 2026-11-12: the laptop
    speakers made audible for one minute, then put back exactly). The laptop speakers
    were muted, so the first run's stand-in voice made no sound. Here they are unmuted
    at the volume they already had, the stand-in is played at three digital levels and
    once over V's own voice, and mute and volume are restored whatever happens."""
    rs_mic, rs_spk = find("input", ("respeaker",)), find("output", ("respeaker",))
    lap_mic, lap_spk = find("input", ("microphone array",)), find("output", ("speakers (realtek",))
    was = [r for r in endpoint("get") if r[0].startswith(LAPTOP)]
    if None in (rs_mic, rs_spk, lap_mic, lap_spk) or len(was) != 1:
        say(f"FAIL: a device is missing, or not exactly one laptop speaker ({len(was)})")
        return 1
    vol0, mute0 = float(was[0][1]), int(was[0][2])
    say(f"laptop speakers as found: volume {vol0:.3f}, muted {mute0}")
    ryan, other = voices()
    v, v_rate = synth(ryan, V_TEXT, 1.15)
    p, p_rate = synth(other, P_TEXT, 1.0)
    v16, p16 = to16k(v, v_rate), to16k(p, p_rate)
    asr = ear_mod.load_asr(ear_mod.SPOT_MODEL, hint="Hey V")
    mics = {"board": Mic(rs_mic), "witness": Mic(lap_mic)}
    for m in mics.values():
        m.stream.start()
    time.sleep(1.0)
    for m in mics.values():
        m.take()
    time.sleep(3.0)
    floor = {}
    for name, m in mics.items():
        fr_ = frames_rms(m.take()[:, 0])
        floor[name] = float(np.median(fr_)) if len(fr_) else 1.0
    say("quiet floor dBFS: " + json.dumps({k: db(x) for k, x in floor.items()}))

    def run(label, plays, seconds, refs):
        for m in mics.values():
            m.take()
        threads = [play(*a, **k) for a, k in plays]
        time.sleep(seconds)
        for t in threads:
            t.join(timeout=8)
        time.sleep(0.6)
        res = {}
        for name, m in mics.items():
            x = m.take()[:, 0]
            one = {lab: {k: val for k, val in measure(x, ref, floor[name]).items() if k != "power"}
                   for lab, ref in refs.items()}
            fr_ = frames_rms(x)
            one["loudest_frame_dbfs"] = db(fr_.max() if len(fr_) else 0)
            if name == "board":
                utts, ear, loud = detect(x)
                heard = " ".join(asr(u) for u in utts)
                one["detector"] = {"utterances": len(utts), "loud_frames": int(loud), "threshold": round(ear.threshold())}
                one["heard"] = {"words": like(heard, P_TEXT)[1], "like_person": like(heard, P_TEXT)[0],
                                "like_v": like(heard, V_TEXT)[0], "wake": bool(ear_mod.wake_split(heard)[0]),
                                "echo_of_v": bool(ear_mod.echo_of(heard, V_TEXT))}
                del heard
            res[name] = one
            del x
        OUT[label] = res
        say(f"{label}: " + json.dumps(res))
        time.sleep(1.0)

    vlen, plen = len(v) / v_rate, len(p) / p_rate
    run("reference_v_through_board", [((rs_spk, v, v_rate), {})], vlen + 1.0, {"v": v16})
    t0 = time.time()
    try:
        say("unmuting the laptop speakers: " + json.dumps(endpoint("set", LAPTOP, vol0, 0)))
        for gain_db in (0, -12, -24):
            run(f"person_{gain_db}db", [((lap_spk, p, p_rate), {"gain": 10 ** (gain_db / 20.0)})],
                plen + 1.0, {"person": p16})
        run("person_over_v", [((rs_spk, v, v_rate), {}), ((lap_spk, p, p_rate), {"delay": 0.5})],
            max(vlen, plen + 0.5) + 1.0, {"v": v16, "person": p16})
    finally:
        back = endpoint("set", LAPTOP, vol0, mute0)
        now = [r for r in endpoint("get") if r[0].startswith(LAPTOP)]
        ok = len(now) == 1 and abs(float(now[0][1]) - vol0) < 0.005 and int(now[0][2]) == mute0
        say(f"laptop speakers put back after {time.time() - t0:.0f} s: {json.dumps(back)}; "
            f"now volume {now[0][1] if now else None}, muted {now[0][2] if now else None}; RESTORED: {ok}")
        for m in mics.values():
            m.stream.stop()
            m.stream.close()
    print("JSON " + json.dumps(OUT))
    print("RESULT: DONE")
    return 0


class TimedMic(Mic):
    """As Mic, and when each 80 ms block arrived."""

    def __init__(self, device):
        super().__init__(device)
        self.stream = sd.InputStream(device=device, samplerate=RATE, channels=self.ch, dtype="int16",
                                     blocksize=FRAME,
                                     callback=lambda d, n, t, s: self.blocks.append((time.time(), d[:, 0].copy())))

    def take(self):
        got, self.blocks = self.blocks, []
        return [t for t, _ in got], [b for _, b in got]


class Gate:
    """V's echo gate as it runs (listener.py): deaf while it plays and for the tail."""

    def __init__(self):
        self.now, self.start, self.done, self.open_at = 0.0, None, None, None

    @property
    def deaf(self):
        return self.start is not None and self.start <= self.now < (self.open_at or 1e18)

    @property
    def in_tail(self):
        return self.done is not None and self.done <= self.now < self.open_at


def rerun():
    """The three things left over (his go-ahead, 2026-11-13):
      a. the outside voice at its loudest, with a capture long enough to end the utterance;
      b. how long the board's output stays up after V stops, against V's own echo gate,
         before and after the board's canceller has adapted;
      c. the outside voice over V's voice once the canceller HAS adapted.
    The laptop speakers are left exactly as found (unmuted only if they were muted)."""
    rs_mic, rs_spk = find("input", ("respeaker",)), find("output", ("respeaker",))
    lap_mic, lap_spk = find("input", ("microphone array",)), find("output", ("speakers (realtek",))
    was = [r for r in endpoint("get") if r[0].startswith(LAPTOP)]
    if None in (rs_mic, rs_spk, lap_mic, lap_spk) or len(was) != 1:
        say(f"FAIL: a device is missing, or not exactly one laptop speaker ({len(was)})")
        return 1
    vol0, mute0 = float(was[0][1]), int(was[0][2])
    say(f"laptop speakers as found: volume {vol0:.3f}, muted {mute0}")
    ryan, other = voices()
    v, v_rate = synth(ryan, V_TEXT, 1.15)
    lng, _ = synth(ryan, LONG, 1.15)
    p, p_rate = synth(other, P_TEXT, 1.0)
    v16, lng16, p16 = to16k(v, v_rate), to16k(lng, v_rate), to16k(p, p_rate)
    asr = ear_mod.load_asr(ear_mod.SPOT_MODEL, hint="Hey V")
    board, witness = TimedMic(rs_mic), TimedMic(lap_mic)
    for m in (board, witness):
        m.stream.start()
    time.sleep(1.0)
    board.take(), witness.take()
    time.sleep(4.0)
    quiet = {}
    for name, m in (("board", board), ("witness", witness)):
        fr_ = np.array([ear_mod.rms(b) for b in m.take()[1]] or [1.0])
        quiet[name] = {"median_dbfs": db(np.median(fr_)), "share_over_-35dbfs": round(float((fr_ > 583).mean()), 2)}
    say("quiet room: " + json.dumps(quiet))
    if quiet["witness"]["share_over_-35dbfs"] > 0.3:
        say("STOPPED: something else is sounding in the room (the laptop's mics are loud with "
            "nothing of this test playing). Nothing was played and nothing changed.")
        for m in (board, witness):
            m.stream.stop()
            m.stream.close()
        print("RESULT: NOT QUIET")
        return 2

    def heard_of(samples):
        utts, ear, loud = detect(samples)
        heard = " ".join(asr(u) for u in utts)
        out = {"utterances": len(utts), "loud_frames": int(loud), "words": like(heard, P_TEXT)[1],
               "like_person": like(heard, P_TEXT)[0], "like_v": like(heard, V_TEXT)[0],
               "wake": bool(ear_mod.wake_split(heard)[0]), "echo_of_v": bool(ear_mod.echo_of(heard, V_TEXT))}
        del heard
        return out

    def v_line(label, with_person_gain=None, after=3.0):
        """V's line as V plays it (sd.play, 0.4 s of padding, wait), with V's gate timed
        as V times it; optionally the outside voice over it."""
        board.take(), witness.take()
        gate = Gate()
        other_t = play(lap_spk, p, p_rate, gain=with_person_gain, delay=0.5) if with_person_gain else None
        gate.start = time.time()
        sd.play(np.concatenate([v, np.zeros(int(0.4 * v_rate), np.int16)]), v_rate, device=rs_spk)
        sd.wait()
        gate.done = time.time()
        gate.open_at = gate.done + 0.1            # max(MIN_TAIL_S, ECHO_TAIL_S - the 0.4 s played)
        time.sleep(after)
        if other_t:
            other_t.join(timeout=8)
        times, blocks = board.take()
        witness.take()
        x = np.concatenate(blocks).astype(np.float32)
        lag, corr = align(x, v16)
        end = lag + len(v16)                       # where V's last sample is, in what the mic gave
        step = RATE // 10
        tail = [db(np.sqrt((x[i:i + step] ** 2).mean())) for i in range(end, min(len(x) - step, end + 15 * step), step)]
        ear = ear_mod.Ear(listener=gate)
        passed, after_gate = 0, []
        for t, b in zip(times, blocks):
            gate.now = t
            if t >= gate.open_at and len(after_gate) < 12:
                after_gate.append(db(ear_mod.rms(b)))
            if ear.feed(b) is not None:
                passed += 1
        res = {"corr": round(corr, 2), "gate_opened_s_after_play_call": round(gate.open_at - gate.start, 2),
               "line_s": round(len(v) / v_rate, 2), "dbfs_each_0.1s_after_v_ends": tail,
               "dbfs_each_80ms_after_gate_opens": after_gate,
               "with_gate": {"utterances_passed": passed, "starts_dropped": ear.ignored, "threshold": round(ear.threshold())},
               "without_gate": heard_of(x)}
        del x, blocks
        OUT[label] = res
        say(f"{label}: " + json.dumps(res))
        time.sleep(1.0)

    t0 = time.time()
    try:
        if mute0:
            say("unmuting the laptop speakers: " + json.dumps(endpoint("set", LAPTOP, vol0, 0)))
        # a. the loudest outside voice, with time for the utterance to end
        board.take(), witness.take()
        t = play(lap_spk, p, p_rate)
        time.sleep(len(p) / p_rate + 4.0)
        t.join(timeout=8)
        x = np.concatenate(board.take()[1]).astype(np.float32)
        witness.take()
        OUT["person_0db_long_capture"] = dict(heard_of(x), dbfs=measure(x, p16, 1.0)["dbfs"])
        say("a. outside voice at 0 dB, 4 s of capture after it: " + json.dumps(OUT["person_0db_long_capture"]))
        del x
        time.sleep(1.0)
        # b. the tail against the gate, before the canceller has adapted
        v_line("b. V alone, canceller not adapted (1)")
        v_line("b. V alone, canceller not adapted (2)")
        # 24 s of V so the canceller adapts
        board.take(), witness.take()
        for _ in range(2):
            play(rs_spk, lng, v_rate).join(timeout=30)
        x = np.concatenate(board.take()[1]).astype(np.float32)
        witness.take()
        lag, _ = align(x, np.concatenate([lng16, np.zeros(int(0.4 * RATE)), lng16]))
        w1 = [c for c, _ in windows(x, lng16, lag)]
        w2 = [c for c, _ in windows(x, lng16, lag + len(lng16) + int(0.4 * RATE))]
        OUT["adapting"] = {"alike_each_2s_first_pass": w1, "second_pass": w2}
        say("24 s of V to adapt: " + json.dumps(OUT["adapting"]))
        del x
        time.sleep(1.0)
        v_line("b. V alone, canceller adapted")
        # c. the outside voice over V, canceller adapted
        v_line("c. outside voice (-12 dB) over V, canceller adapted", with_person_gain=10 ** (-12 / 20.0), after=4.0)
        board.take(), witness.take()
        t = play(lap_spk, p, p_rate, gain=10 ** (-12 / 20.0))
        time.sleep(len(p) / p_rate + 4.0)
        t.join(timeout=8)
        x = np.concatenate(board.take()[1]).astype(np.float32)
        OUT["person_alone_after_adapting"] = heard_of(x)
        say("c. outside voice (-12 dB) alone, canceller adapted: " + json.dumps(OUT["person_alone_after_adapting"]))
        del x
    finally:
        if mute0:
            endpoint("set", LAPTOP, vol0, mute0)
        now = [r for r in endpoint("get") if r[0].startswith(LAPTOP)]
        ok = len(now) == 1 and abs(float(now[0][1]) - vol0) < 0.005 and int(now[0][2]) == mute0
        say(f"laptop speakers after {time.time() - t0:.0f} s: volume {now[0][1] if now else None}, "
            f"muted {now[0][2] if now else None}; AS FOUND: {ok}")
        for m in (board, witness):
            m.stream.stop()
            m.stream.close()
    print("JSON " + json.dumps(OUT))
    print("RESULT: DONE")
    return 0


# --- turn-taking, step 1 (his go-ahead, 2026-11-13) ---------------------------------
# `turns` is the first run. `turns2` is its follow-up: the same lines three times with
# each utterance that got through described (when, how long, whose words), and the
# canceller after reopening tested on a canceller that IS adapted at the time.
LINES = ["It's ten thirty-two.", "Okay, I'll check the clock.", "Paris is the capital of France.",
         "Yes!", "Do you want me to look?", "That's it, ready to go.", "Got it, back!",
         "Seven green boats sail past the old stone bridge."]
HIM_TEXT = "Hey V, what time is it?"
HIM_DBFS = -12.5            # an outside voice at the board's output, measured 2026-11-13
OFFSETS = [0.0, 0.1, 0.2, 0.3, 0.5, 0.8]


def sample_time(times, i):
    """When sample i of a timed capture was taken (block arrival, minus what follows it)."""
    k = min(i // FRAME, len(times) - 1)
    return times[k] - (FRAME - i % FRAME) / RATE


def gate_utterances(times, x, t_on, t_off, padded, path_s, seed=None, trace=None):
    """The deployed Listener and Ear, fed a timed capture with V's own play timings, as
    V's hearing thread would have seen it. Returns ([{first sample, handed_at, audio}],
    the listener). seed: quiet samples to learn the room's floor from first (default:
    the capture's last 2 s). trace: a list to append (time, level, threshold, deaf) to,
    one per frame, so a miss can be explained."""
    from avi_bot.hearing import listener as listener_mod
    clk = [0.0]
    lis = listener_mod.Listener(clock=lambda: clk[0], path_s=path_s)
    ear = ear_mod.Ear(lis, clock=lambda: clk[0])
    quiet = x[-2 * RATE:] if seed is None else seed
    for i in range(0, len(quiet) - FRAME + 1, FRAME):         # the room, so the floor is known
        ear.feed(np.asarray(quiet[i:i + FRAME]).astype(np.int16))
    # Only the floor is kept from that: loud music in it must not leave an utterance
    # open that the capture then finishes (it crashed the voice session, 2026-11-13).
    ear.buf, ear.loud, ear.gated = None, 0, False
    ear.pre.clear()
    on = off = False
    utts, started = [], None
    nblocks = len(x) // FRAME
    for k in range(nblocks + 12):
        t = times[k] if k < nblocks else times[-1] + (k - nblocks + 1) * FRAME / RATE
        if not on and t >= t_on:
            clk[0] = t_on
            lis.speaking(True)
            on = True
        if on and not off and t >= t_off:
            clk[0] = t_off
            lis.speaking(False, padded)
            off = True
        clk[0] = t
        f = x[k * FRAME:(k + 1) * FRAME] if k < nblocks else np.zeros(FRAME)
        was = ear.listening
        if trace is not None:
            trace.append((t, ear_mod.rms(f), ear.threshold(), lis.deaf))
        got = ear.feed(f.astype(np.int16))
        if not was and ear.listening:
            started = k - (len(ear.buf) - 1)                 # its first frame, pre-roll included
        if got is not None:
            if started is None:                               # begun before the capture
                started = max(0, k + 1 - len(got) // FRAME)
            utts.append({"first": started * FRAME, "handed_at": t, "audio": got})
    return utts, lis


def replay(times, x, t_on, t_off, padded, path_s, asr=None, him=None, said=None):
    """gate_utterances, summed up. path_s 0 is the gate before 2026-11-13.
    him: (first sample, last sample) of an outside voice mixed in, to measure."""
    utts, lis = gate_utterances(times, x, t_on, t_off, padded, path_s)
    out = {"utterances": len(utts), "gate_open_after_told_s": round(lis._speaking_until - t_off, 3)}
    if him is not None:
        mine = [u for u in utts if u["first"] < him[1] and u["first"] + len(u["audio"]) > him[0]]
        before = [u for u in utts if u["first"] + len(u["audio"]) <= him[0]]
        out["v_heard_before_him"] = len(before)
        if mine:
            u = mine[0]
            out["his_start_lost_ms"] = round(1000.0 * max(0, u["first"] - him[0]) / RATE)
            out["handed_on_after_he_stopped_s"] = round(u["handed_at"] - sample_time(times, him[1]), 2)
            if asr is not None:
                heard = asr(u["audio"])
                out.update(wake=bool(ear_mod.wake_split(heard)[0]), like_him=like(heard, HIM_TEXT)[0],
                           words=like(heard, HIM_TEXT)[1])
                del heard
        else:
            out["missed"] = True
    if said is not None:
        # Each utterance passed on: when it began against the moment the gate was told V
        # stopped, how long, and how much of it is V's own line (words compared, not kept).
        out["passed"] = []
        for u in utts:
            one = {"began_after_told_s": round(sample_time(times, u["first"]) - t_off, 2),
                   "seconds": round(len(u["audio"]) / RATE, 2)}
            if asr is not None:
                heard = asr(u["audio"])
                one.update(like_v=like(heard, said)[0], words=like(heard, said)[1],
                           echo_of_v=bool(ear_mod.echo_of(heard, said)))
                del heard
            out["passed"].append(one)
    for u in utts:
        del u["audio"]
    return out


def turns():
    """Steps 2-5 of his list: V's own final syllables against the old and new gate; a
    voice right after V finishes (mixed into the real capture in software: the
    laptop speakers stay muted, his instruction); whether that costs any time; and
    whether the board's canceller stays adapted through silence and reopened streams.
    Only the board's speaker plays. No setting is changed."""
    from avi_bot.voice import output as output_mod
    rs_mic, rs_spk = find("input", ("respeaker",)), find("output", ("respeaker",))
    lap_mic = find("input", ("microphone array",))
    if None in (rs_mic, rs_spk):
        say("FAIL: the board is missing")
        return 1
    # Which output V falls back to without the board: its own rule, read only.
    devs = list(sd.query_devices())
    fb = ear_mod.pick_device(sd, "output", tuple(n for n in ear_mod.SPEAKERS if n != "respeaker"))
    vol0 = endpoint("get")
    default_out = sd.default.device[1]
    OUT["fallback"] = {"v_picks_with_board": devs[ear_mod.pick_device(sd, "output")]["name"],
                       "v_picks_without_board": None if fb is None else devs[fb]["name"],
                       "windows_default_output": devs[default_out]["name"] if default_out is not None and default_out >= 0 else None,
                       "endpoints": vol0}
    say("output devices (read only): " + json.dumps(OUT["fallback"]))
    if lap_mic is not None:
        w = TimedMic(lap_mic)
        w.stream.start()
        time.sleep(4.0)
        lv = np.array([ear_mod.rms(b) for b in w.take()[1]] or [1.0])
        w.stream.stop()
        w.stream.close()
        OUT["room"] = {"laptop_mic_median_dbfs": db(np.median(lv)), "share_over_-35dbfs": round(float((lv > 583).mean()), 2)}
        say("room before (laptop mic, levels only): " + json.dumps(OUT["room"]))
        if OUT["room"]["share_over_-35dbfs"] > 0.3:
            say("STOPPED: the room is not quiet. Nothing was played.")
            print("RESULT: NOT QUIET")
            return 2
    ryan, other = voices()
    tuned = tts_mod.Piper(model=ryan, tuning=lambda: {"speed": 1.15, "pitch": 1.0})
    v_play = output_mod.device_play(sd, rs_spk)               # how V plays: the real function
    him, him_rate = synth(other, HIM_TEXT, 1.0)
    him16 = to16k(him, him_rate)
    fr = frames_rms(him16)
    him16 = him16 * (32768 * 10 ** (HIM_DBFS / 20.0) / np.sqrt((fr[fr > 0.1 * fr.max()] ** 2).mean()))
    asr = ear_mod.load_asr(ear_mod.SPOT_MODEL, hint="Hey V")
    mic = TimedMic(rs_mic)
    mic.stream.start()
    time.sleep(2.0)
    mic.take()

    def v_says(text, after=5.0):
        """One line exactly as V says one: on_sound(True), play, on_sound(False, 0.4)."""
        samples, rate = tuned.synth(text)
        wav = output_mod.to_wav(samples, rate)
        ref = to16k((np.clip(np.asarray(samples, np.float32), -1, 1) * 32767), rate)
        mic.take()
        t_on = time.time()
        v_play(wav)
        t_off = time.time()
        time.sleep(after)
        times, blocks = mic.take()
        return times, np.concatenate(blocks).astype(np.float32), t_on, t_off, ref

    # 2-4. Lines, twice each; then each capture with an outside voice mixed in after V.
    cases, mixes = [], []
    for rep_ in range(2):
        for n, text in enumerate(LINES):
            times, x, t_on, t_off, ref = v_says(text)
            lag, corr = align(x, ref)
            v_end = sample_time(times, lag + len(ref))
            fr_ = np.array([ear_mod.rms(x[i:i + FRAME]) for i in range(0, len(x) - FRAME + 1, FRAME)])
            loud = [k for k in range(len(fr_)) if fr_[k] >= ear_mod.MIN_SPEECH_RMS
                    and t_on <= times[k] <= v_end + 0.6]
            last_loud = times[loud[-1]] if loud else None
            row = {"line": n, "pass": rep_ + 1, "corr": round(corr, 2),
                   "v_end_after_told_s": round(v_end - t_off, 3),
                   "last_loud_after_told_s": None if last_loud is None else round(last_loud - t_off, 3)}
            for name, path in (("old", 0.0), ("new", None)):
                from avi_bot.hearing import listener as listener_mod
                r = replay(times, x, t_on, t_off, v_play.padded_s,
                           listener_mod.PATH_S if path is None else path)
                row[name] = {"utterances": r["utterances"],
                             "margin_s": None if last_loud is None else round(t_off + r["gate_open_after_told_s"] - last_loud, 3)}
            cases.append(row)
            say("line: " + json.dumps(row))
            off = OFFSETS[len(mixes) % len(OFFSETS)]
            start = lag + len(ref) + int(off * RATE)
            if start + len(him16) < len(x):
                xm = x.copy()
                xm[start:start + len(him16)] += him16
                xm = np.clip(xm, -32768, 32767)
                mix = {"offset_s": off, "line": n}
                for name, path in (("old", 0.0), ("new", None)):
                    from avi_bot.hearing import listener as listener_mod
                    mix[name] = replay(times, xm, t_on, t_off, v_play.padded_s,
                                       listener_mod.PATH_S if path is None else path, asr=asr,
                                       him=(start, start + len(him16)))
                mixes.append(mix)
                say("voice after V: " + json.dumps(mix))
                del xm
            del x
            time.sleep(0.5)
    OUT["lines"], OUT["after_v"] = cases, mixes

    # 5. The canceller: adapted, then silence, then reopened streams.
    def probe(label):
        times, x, t_on, t_off, ref = v_says(V_TEXT, after=1.5)
        lag, corr = align(x, ref)
        w = windows(x, ref, lag, 1.0)
        utts, ear, loud = detect(x)
        heard = " ".join(asr(u) for u in utts)
        res = {"alike_whole": round(corr, 2), "alike_each_1s": [c for c, _ in w],
               "dbfs_each_1s": [d for _, d in w], "like_v": like(heard, V_TEXT)[0],
               "echo_of_v": bool(ear_mod.echo_of(heard, V_TEXT))}
        del heard, x
        OUT.setdefault("canceller", {})[label] = res
        say(f"canceller, {label}: " + json.dumps(res))

    def silence(seconds):
        end = time.time() + seconds
        while time.time() < end:
            time.sleep(min(10.0, max(0.0, end - time.time())))
            mic.take()                                         # dropped, never looked at

    lng, lrate = synth(ryan, LONG, 1.15)
    for _ in range(2):
        v_play(output_mod.to_wav(lng.astype(np.float32) / 32767.0, lrate))
    probe("adapted, at once")
    for s_ in (30, 120, 300):
        silence(s_)
        probe(f"after {s_} s of silence")
    mic.stream.stop()
    mic.stream.close()
    time.sleep(2.0)
    mic = TimedMic(rs_mic)
    mic.stream.start()
    time.sleep(1.0)
    probe("mic stream closed and reopened")
    mic.stream.stop()
    mic.stream.close()
    time.sleep(60.0)                                           # no stream open at all
    mic = TimedMic(rs_mic)
    mic.stream.start()
    time.sleep(1.0)
    probe("after 60 s with no stream open (as at a body restart)")
    mic.stream.stop()
    mic.stream.close()
    after = endpoint("get")
    OUT["endpoints_unchanged"] = after == vol0
    say(f"playback devices unchanged: {after == vol0}")
    print("JSON " + json.dumps(OUT))
    print("RESULT: DONE")
    return 0


def turns2():
    from avi_bot.voice import output as output_mod
    from avi_bot.hearing import listener as listener_mod
    rs_mic, rs_spk = find("input", ("respeaker",)), find("output", ("respeaker",))
    if None in (rs_mic, rs_spk):
        say("FAIL: the board is missing")
        return 1
    vol0 = endpoint("get")
    ryan, _ = voices()
    tuned = tts_mod.Piper(model=ryan, tuning=lambda: {"speed": 1.15, "pitch": 1.0})
    v_play = output_mod.device_play(sd, rs_spk)
    asr = ear_mod.load_asr(ear_mod.SPOT_MODEL, hint="Hey V")
    state = {"mic": TimedMic(rs_mic)}
    state["mic"].stream.start()
    time.sleep(2.0)
    state["mic"].take()

    def v_says(text, after):
        samples, rate = tuned.synth(text)
        wav = output_mod.to_wav(samples, rate)
        ref = to16k((np.clip(np.asarray(samples, np.float32), -1, 1) * 32767), rate)
        state["mic"].take()
        t_on = time.time()
        v_play(wav)
        t_off = time.time()
        time.sleep(after)
        times, blocks = state["mic"].take()
        return times, np.concatenate(blocks).astype(np.float32), t_on, t_off, ref

    rows = []
    for rep_ in range(3):
        for n, text in enumerate(LINES):
            times, x, t_on, t_off, ref = v_says(text, 3.0)
            row = {"line": n, "pass": rep_ + 1}
            for name, path in (("old", 0.0), ("new", listener_mod.PATH_S)):
                r = replay(times, x, t_on, t_off, v_play.padded_s, path, asr=asr, said=text)
                row[name] = r["passed"]
            rows.append(row)
            say("line: " + json.dumps(row))
            del x
            time.sleep(0.5)
    OUT["lines"] = rows

    def probe(label):
        times, x, t_on, t_off, ref = v_says(V_TEXT, 1.5)
        lag, corr = align(x, ref)
        w = windows(x, ref, lag, 1.0)
        res = {"alike_whole": round(corr, 2), "alike_each_1s": [c for c, _ in w]}
        del x
        OUT.setdefault("canceller", {})[label] = res
        say(f"canceller, {label}: " + json.dumps(res))

    def adapt():
        lng, lrate = synth(ryan, LONG, 1.15)
        for _ in range(2):
            v_play(output_mod.to_wav(lng.astype(np.float32) / 32767.0, lrate))

    def reopen(gap):
        state["mic"].stream.stop()
        state["mic"].stream.close()
        time.sleep(gap)
        state["mic"] = TimedMic(rs_mic)
        state["mic"].stream.start()
        time.sleep(1.0)

    def silence(seconds):
        end = time.time() + seconds
        while time.time() < end:
            time.sleep(min(10.0, max(0.0, end - time.time())))
            state["mic"].take()

    adapt()
    probe("adapted, at once")
    reopen(2.0)
    probe("adapted, then the mic stream closed and reopened")
    adapt()
    probe("adapted again")
    reopen(60.0)
    probe("adapted, then 60 s with no stream open")
    adapt()
    silence(200)
    probe("adapted, then 200 s of silence")
    state["mic"].stream.stop()
    state["mic"].stream.close()
    OUT["endpoints_unchanged"] = endpoint("get") == vol0
    say(f"playback devices unchanged: {OUT['endpoints_unchanged']}")
    print("JSON " + json.dumps(OUT))
    print("RESULT: DONE")
    return 0


if __name__ == "__main__":
    sys.exit({"aec": aec, "outside": outside, "rerun": rerun, "turns": turns, "turns2": turns2}.get(
        (sys.argv[1:] or [""])[0], main)())

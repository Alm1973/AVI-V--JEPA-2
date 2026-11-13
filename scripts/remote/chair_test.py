"""The real-chair voice test (prepared 2026-11-13; run only with him at his chair).

V stays OFF: this starts no body, no mind, no arm, and refuses to run if any of V is
running. It uses only the ReSpeaker Lite (V's approved mic and speaker), plays V's own
voice (Piper "ryan", speed 1.15, V's device_play) to give him short spoken prompts, and
listens with the board's mic. Each capture is put through the deployed Listener and Ear
(the echo gate with its 0.25 s tail, the speech detector) exactly as V's hearing would,
and through V's two speech models.

THREE QUESTIONS
  1. Does V hear his normal voice from where he sits?            (parts A and B)
  2. Is he heard reliably when he answers right after V stops?   (part A)
  3. Does V keep from hearing its own playback?                   (part C)

WHAT HE DOES (about 3 minutes; V's voice tells him each time)
  Every time V says "go", he says: "Hey V, what time is it?"
  A. Four times: "Number N. Go." Straight away, normal voice.
  Q1, Q2, Q3. Twice each, quieter step by step: "a bit quieter", "quieter again",
     "very quiet now". This finds where hearing stops.
  C. "Stay quiet now", then four lines of V's own. He says nothing.
  (Version 2, 2026-11-13. Version 1 had B, a pause first, 3/3 heard, and D, quieter,
  0/2 heard with no numbers kept on why.)

PER TRY, numbers only: whether he was heard and every word right; whether V would have
woken on it with no help (V's own ear.Hearing, fresh, so "hey V" is needed) and as a
reply right after V spoke (V's own ear.Hearing after spoke()); and, heard or not, the
loudest frame after the gate opened, how many frames crossed V's speech threshold, and
the threshold itself, so a miss can be explained.

PRIVACY. His voice is real here. It stays in memory, is reduced to numbers, and is
dropped. Nothing a microphone picks up is written to disk; no transcript is printed or
kept: recognised words are only compared with the sentence he was asked to say (and
with V's own line) and reported as a share. No audio setting is read for writing or
changed: the playback devices are read before and after and must be the same.

    python chair_test.py           # needs him at his chair
    python chair_test.py --check   # the refusals only: devices, V off, settings. No sound.
"""
import json, os, sys, time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import audio_measure as am                                 # noqa: E402  (same folder)

sd, ear_mod, RATE, FRAME = am.sd, am.ear_mod, am.RATE, am.FRAME
# He always says the same sentence. V's prompts share no word with it, so a bit of V's
# own prompt coming back can never be counted as him (and is counted as V instead).
TARGET = "Hey V, what time is it?"
NUMBERS = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven"]
GO = "Number {}. Go."
WAIT = "Number {}. Count to two in your head, then go."
STEPS = [("Q1", "Number {}. A bit quieter. Go."), ("Q2", "Number {}. Quieter again. Go."),
         ("Q3", "Number {}. Very quiet now. Go.")]
LISTEN_S = 6.0
MIN_VOLUME = 0.5          # the board's speaker under this: he may not hear the prompts
OUT = {}


def say(msg):
    print(msg, flush=True)


def v_running():
    """Any of V's processes, or no off switch: then this does not run."""
    import subprocess
    cmd = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | ? { $_.ProcessId -ne "
           f"{os.getpid()} -and ($_.CommandLine -match 'dashboard|watchdog|mind.py|integrated_fake_mic') }} "
           "| % { $_.ProcessId }")
    pids = subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True).stdout.split()
    off = os.path.exists(os.path.join(os.environ["USERPROFILE"], "avi-remote", "v-off.json"))
    return pids, off


def checks():
    """(ok, findings). Everything read only."""
    f = {}
    pids, off = v_running()
    f["v_processes"], f["off_switch"] = pids, off
    rs_mic, rs_spk = am.find("input", ("respeaker",)), am.find("output", ("respeaker",))
    f["board_mic"] = None if rs_mic is None else sd.query_devices(rs_mic)["name"]
    f["board_speaker"] = None if rs_spk is None else sd.query_devices(rs_spk)["name"]
    ends = am.endpoint("get")
    f["playback"] = ends
    board = [e for e in ends if "respeaker" in e[0].lower()]
    f["board_speaker_level"] = board[0][1:] if board else None
    why = []
    if pids:
        why.append("V is running")
    if not off:
        why.append("the off switch is not set")
    if rs_mic is None or rs_spk is None:
        why.append("the ReSpeaker Lite is not there")
    if not board or float(board[0][1]) < MIN_VOLUME or board[0][2] == "1":
        why.append("the board's speaker is muted or under half volume (not changed here)")
    return not why, why, f, rs_mic, rs_spk


def utterances_after(times, x, t_on, t_off, padded, seed, trace=None):
    """V's hearing on this capture, with the gate as deployed (listener.PATH_S)."""
    from avi_bot.hearing import listener as listener_mod
    return am.gate_utterances(times, x, t_on, t_off, padded, listener_mod.PATH_S, seed=seed, trace=trace)


def hearing_says(audio, began, t_off, spot, careful):
    """What V's own Hearing makes of one utterance: (cold, after V spoke). Cold is a
    fresh Hearing (nobody in view, no window open): "hey V" is needed. After is a
    Hearing told V just finished speaking. Kinds only; the words are dropped."""
    clk = [began]
    cold = ear_mod.Hearing(spot, careful, clock=lambda: clk[0]).hear(audio, began)
    after = ear_mod.Hearing(spot, careful, clock=lambda: clk[0])
    clk[0] = t_off
    after.spoke()
    clk[0] = began
    warm = after.hear(audio, began)
    return (cold[0] if cold else None), (warm[0] if warm else None)


def window(trace, t_from, t_to):
    """The frames V's ear could have used: after the gate opened, before the end."""
    w = [(lv, th) for t, lv, th, deaf in trace if t_from <= t <= t_to and not deaf]
    if not w:
        return {}
    lv = np.array([a for a, _ in w])
    th = np.array([b for _, b in w])
    return {"loudest_dbfs": am.db(lv.max()), "frames_over_threshold": int((lv >= th).sum()),
            "threshold_dbfs": am.db(np.median(th)), "frames": len(w)}


def score(utts, times, t_off, target, said, spot, careful):
    """Numbers only, per utterance: when it began (from when V's gate was told it
    stopped), how long, how loud, and how its words compare with what he was asked to
    say and with V's own line."""
    out = []
    for u in utts:
        a = u["audio"].astype(np.float32)
        quick = spot(u["audio"][:int(ear_mod.SPOT_S * RATE)]) if spot else ""
        full = careful(u["audio"]) if careful else ""
        cold, warm = hearing_says(u["audio"], am.sample_time(times, u["first"]), t_off, spot, careful)
        out.append({"began_after_v_s": round(am.sample_time(times, u["first"]) - t_off, 2),
                    "seconds": round(len(a) / RATE, 2), "dbfs": am.db(np.sqrt((a ** 2).mean())),
                    "wake_quick": bool(ear_mod.wake_split(quick)[0]),
                    "wake_careful": bool(ear_mod.wake_split(full)[0]),
                    "like_target": am.like(full, target)[0], "words": am.like(full, target)[1],
                    "like_v_line": am.like(full, said)[0], "echo_of_v": bool(ear_mod.echo_of(full, said)),
                    "v_cold": cold, "v_after_speaking": warm})
        del quick, full, a
    return out


def run():
    from avi_bot.voice import output as output_mod
    ok, why, found, rs_mic, rs_spk = checks()
    OUT["checks"] = found
    say("checks: " + json.dumps(found))
    if not ok:
        say("NOT RUN: " + "; ".join(why))
        print("RESULT: NOT RUN")
        return 2
    work = "--work" in sys.argv[1:]
    OUT["mode"] = "work" if work else "quiet room"
    if "--check" in sys.argv[1:]:
        print("RESULT: CHECKS PASS (nothing played)")
        return 0
    ryan, _ = am.voices()
    tuned = am.tts_mod.Piper(model=ryan, tuning=lambda: {"speed": 1.15, "pitch": 1.0})
    v_play = output_mod.device_play(sd, rs_spk)
    spot = ear_mod.load_asr(ear_mod.SPOT_MODEL, hint="Hey V")
    careful = ear_mod.load_asr(ear_mod.ASR_MODEL, hint=ear_mod.CAREFUL_HINT)
    mic = am.TimedMic(rs_mic)
    mic.stream.start()
    time.sleep(1.0)
    mic.take()
    time.sleep(5.0)
    _, blocks = mic.take()
    seed = np.concatenate(blocks).astype(np.float32)
    lv = am.frames_rms(seed)
    OUT["quiet_room"] = {"median_dbfs": am.db(np.median(lv)), "loudest_dbfs": am.db(lv.max())}
    say("quiet room: " + json.dumps(OUT["quiet_room"]))

    def v_says(text, listen):
        samples, rate = tuned.synth(text)
        wav = output_mod.to_wav(samples, rate)
        mic.take()
        t_on = time.time()
        v_play(wav)
        t_off = time.time()
        time.sleep(listen)
        times, blocks = mic.take()
        return times, np.concatenate(blocks).astype(np.float32), t_on, t_off

    def trial(part, prompt, target, listen=LISTEN_S):
        times, x, t_on, t_off = v_says(prompt, listen)
        trace = []
        utts, lis = utterances_after(times, x, t_on, t_off, v_play.padded_s, seed, trace)
        rows = score(utts, times, t_off, target or TARGET, prompt, spot, careful)
        his = [r for r in rows if target and r["like_target"] >= 0.6 and r["like_v_line"] < 0.6]
        res = {"part": part, "gate_open_after_v_s": round(lis._speaking_until - t_off, 2),
               "utterances": rows, "heard_him": bool(his),
               "wake": any(r["wake_quick"] and r["wake_careful"] for r in his),
               "v_cold_command": any(r["v_cold"] == "command" for r in his),
               "v_after_speaking_heard": any(r["v_after_speaking"] in ("followup", "command") for r in his),
               "levels": window(trace, lis._speaking_until, times[-1]),
               "v_heard": sum(r["echo_of_v"] or r["like_v_line"] >= 0.6 for r in rows)}
        del x
        OUT.setdefault("trials", []).append(res)
        say(json.dumps(res))
        return res

    n = iter(NUMBERS + ["twelve", "thirteen", "fourteen"])
    if work:
        # The room as it is when he works: fan and music left on (2026-11-13). What was
        # already measured in a quiet room (the quieter steps) is not repeated.
        v_says("Hi. This is the hearing test, with the room as it usually is. Every time I "
               "say go, say: hey V, what time is it. In your normal voice.", 1.0)
        for _ in range(4):
            trial("A", GO.format(next(n)), TARGET)
        for _ in range(2):
            trial("B", WAIT.format(next(n)), TARGET, listen=LISTEN_S + 2.0)
        trial("N", "Now stay quiet for half a minute. Leave the fan and the music on.",
              None, listen=30.0)
        v_says("Now please stay quiet while I say a few things.", 2.0)
        for line in am.LINES[:4]:
            trial("C", line, None, listen=3.0)
    else:
        v_says("Hi. This is the hearing test. Every time I say go, say: hey V, what time is it. "
               "Straight after I finish. The first ones in your normal voice.", 1.0)
        for _ in range(4):
            trial("A", GO.format(next(n)), TARGET)
        v_says("Now each one a little quieter than the last.", 1.0)
        for part, prompt in STEPS:
            for _ in range(2):
                trial(part, prompt.format(next(n)), TARGET)
        v_says("Now please stay quiet while I say a few things.", 2.0)
        for line in am.LINES[:4]:
            trial("C", line, None, listen=3.0)
    v_says("That's the end of the test. Thank you.", 0.5)
    mic.stream.stop()
    mic.stream.close()

    T = OUT["trials"]
    part = lambda p: [t for t in T if t["part"] == p]
    def count(p, key):
        got = part(p)
        return f"{sum(bool(t[key]) for t in got)}/{len(got)}"
    OUT["summary"] = {p: {"heard": count(p, "heard_him"), "v_would_wake_cold": count(p, "v_cold_command"),
                          "v_hears_it_as_a_reply": count(p, "v_after_speaking_heard"),
                          "loudest_dbfs": [t["levels"].get("loudest_dbfs") for t in part(p)],
                          "frames_over_threshold": [t["levels"].get("frames_over_threshold") for t in part(p)],
                          "threshold_dbfs": [t["levels"].get("threshold_dbfs") for t in part(p)]}
                      for p in (("A", "B") if work else ("A", "Q1", "Q2", "Q3"))}

    def not_his(rows, target):
        return [r for r in rows if not target or r["like_target"] < 0.6 or r["like_v_line"] >= 0.6]
    # False detections: anything passed on that was not his sentence, and what V's own
    # Hearing would have made of it (a wake or command with nobody in view; a reply
    # inside the window after V spoke). Words are never shown.
    others = [r for t in T for r in not_his(t["utterances"], t["part"] in ("A", "B", "Q1", "Q2", "Q3"))]
    OUT["summary"]["false"] = {
        "passed_on": len(others),
        "v_would_act_cold": sum(r["v_cold"] in ("command", "wake", "stop") for r in others),
        "v_would_take_as_reply": sum(r["v_after_speaking"] in ("followup", "command", "stop") for r in others),
        "levels_dbfs": sorted(r["dbfs"] for r in others)}
    if work:
        N = part("N")[0]
        OUT["summary"]["N_30s_background"] = {
            "passed_on": len(N["utterances"]),
            "v_would_act_cold": sum(r["v_cold"] in ("command", "wake", "stop") for r in N["utterances"]),
            "v_would_take_as_reply": sum(r["v_after_speaking"] in ("followup", "command", "stop") for r in N["utterances"]),
            "levels": N["levels"]}
    OUT["summary"]["C_v_heard_its_own_words"] = sum(t["v_heard"] for t in part("C"))
    OUT["summary"]["C_sounds_passed_on"] = sum(len(t["utterances"]) for t in part("C"))
    after = am.endpoint("get")
    OUT["playback_unchanged"] = after == found["playback"]
    say("summary: " + json.dumps(OUT["summary"]))
    say(f"playback devices unchanged: {OUT['playback_unchanged']}")
    print("JSON " + json.dumps(OUT))
    print("RESULT: DONE")
    return 0


if __name__ == "__main__":
    sys.exit(run())

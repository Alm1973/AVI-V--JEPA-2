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
SHORT = "Number {}. Just the name. Go."
PASS = "Number {}. Walk past me now. Go."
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


SESSION = None     # --wake: one Hearing kept for the whole run, as V keeps one


def session(spot, careful, voices=None, his_face=None):
    """Two of V's Hearings that last the whole run: "cold" is never told V spoke (nobody
    in view, so "hey V" is needed) and learns his level from his wakes, as V does;
    "reply" is told V spoke before each try and uses the level "cold" learned. With
    `voices` (--room), both use the voice match, with a voiceprint kept in memory only."""
    clk = [0.0]
    kw = {"voice_id": voices, "his_face": his_face} if voices is not None else {}
    out = {"clk": clk, "voices": voices,
           "cold": ear_mod.Hearing(spot, careful, clock=lambda: clk[0], **kw),
           "reply": ear_mod.Hearing(spot, careful, clock=lambda: clk[0], **kw)}
    # V has one Hearing; here two hear every utterance. Only "cold" may teach the
    # voiceprint, or each wake would be learned twice.
    out["reply"]._woke_by = lambda samples, now, level=None: None
    return out


def new_try(t_off):
    """Each try stands alone, as in v1-v3: no window carries over from the last one (a
    command opens V's reply window, which would make the next try a reply). His
    learned level does carry over."""
    if SESSION is not None:
        c, r = SESSION["cold"], SESSION["reply"]
        c.awake_until = c.follow_until = c.follow_cap = 0.0
        SESSION["clk"][0] = t_off
        r.awake_until = 0.0
        r.spoke()


def hearing_says(audio, began, t_off, spot, careful):
    """What V's own Hearing makes of one utterance: (cold, after V spoke, seconds the
    cold decision took). Without a session: fresh Hearings for each. Kinds only; the
    words are dropped."""
    if SESSION is not None:
        S = SESSION
        S["clk"][0] = began
        t0 = time.perf_counter()
        cold = S["cold"].hear(audio, began)
        took = time.perf_counter() - t0
        S["reply"].voice.clear()
        S["reply"].voice.extend(S["cold"].voice)
        warm = S["reply"].hear(audio, began)
        return (cold[0] if cold else None), (warm[0] if warm else None), round(took, 2)
    clk = [began]
    cold = ear_mod.Hearing(spot, careful, clock=lambda: clk[0]).hear(audio, began)
    after = ear_mod.Hearing(spot, careful, clock=lambda: clk[0])
    clk[0] = t_off
    after.spoke()
    clk[0] = began
    warm = after.hear(audio, began)
    return (cold[0] if cold else None), (warm[0] if warm else None), None


def window(trace, t_from, t_to):
    """The frames V's ear could have used: after the gate opened, before the end."""
    w = [(lv, th) for t, lv, th, deaf in trace if t_from <= t <= t_to and not deaf]
    if not w:
        return {}
    lv = np.array([a for a, _ in w])
    th = np.array([b for _, b in w])
    return {"loudest_dbfs": am.db(lv.max()), "frames_over_threshold": int((lv >= th).sum()),
            "threshold_dbfs": am.db(np.median(th)), "frames": len(w)}


def score(utts, times, t_off, target, said, spot, careful, trace=None):
    """Numbers only, per utterance: when it began (from when V's gate was told it
    stopped), how long, how loud, and how its words compare with what he was asked to
    say and with V's own line."""
    out = []
    for u in utts:
        a = u["audio"].astype(np.float32)
        quick = spot(u["audio"][:int(ear_mod.SPOT_S * RATE)]) if spot else ""
        full = careful(u["audio"]) if careful else ""
        cold, warm, took = hearing_says(u["audio"], am.sample_time(times, u["first"]), t_off, spot, careful)
        voices = SESSION.get("voices") if SESSION else None
        like_him = None
        if voices is not None:
            s_ = voices.him(voices.vector(u["audio"]))
            like_him = None if s_ is None else round(s_, 2)
        # When his speech ended: the last frame over V's threshold before it was handed on.
        ends = [t for t, lv, th, deaf in (trace or []) if lv >= th and not deaf and t <= u["handed_at"]]
        after_end = round(u["handed_at"] - ends[-1], 2) if ends else None
        out.append({"began_after_v_s": round(am.sample_time(times, u["first"]) - t_off, 2),
                    "seconds": round(len(a) / RATE, 2), "dbfs": am.db(np.sqrt((a ** 2).mean())),
                    "wake_quick": bool(ear_mod.wake_split(quick)[0]),
                    "wake_careful": bool(ear_mod.wake_split(full)[0]),
                    "like_target": am.like(full, target)[0], "words": am.like(full, target)[1],
                    "like_v_line": am.like(full, said)[0], "echo_of_v": bool(ear_mod.echo_of(full, said)),
                    "v_cold": cold, "v_after_speaking": warm, "decide_s": took, "like_his_voice": like_him,
                    "handed_on_after_speech_s": after_end})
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
    global SESSION
    room = "--room" in sys.argv[1:]
    wake = "--wake" in sys.argv[1:]
    work = "--work" in sys.argv[1:] or wake
    OUT["mode"] = "room" if room else "wake, music" if wake else "work" if work else "quiet room"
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
        new_try(t_off)
        trace = []
        utts, lis = utterances_after(times, x, t_on, t_off, v_play.padded_s, seed, trace)
        rows = score(utts, times, t_off, target or TARGET, prompt, spot, careful, trace)
        his = [r for r in rows if target and r["like_target"] >= 0.6 and r["like_v_line"] < 0.6]
        res = {"part": part, "gate_open_after_v_s": round(lis._speaking_until - t_off, 2),
               "utterances": rows, "heard_him": bool(his),
               "wake": any(r["wake_quick"] and r["wake_careful"] for r in his),
               "v_cold_command": any(r["v_cold"] in ("command", "wake") for r in his),
               "v_after_speaking_heard": any(r["v_after_speaking"] in ("followup", "command", "wake") for r in his),
               "levels": window(trace, lis._speaking_until, times[-1]),
               "v_heard": sum(r["echo_of_v"] or r["like_v_line"] >= 0.6 for r in rows)}
        del x
        OUT.setdefault("trials", []).append(res)
        say(json.dumps(res))
        return res

    n = iter(NUMBERS + ["twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
                        "eighteen", "nineteen", "twenty"])
    if room:
        # 2026-11-13: his room, not only his chair. V's hearing as deployed, with the
        # voice match (voiceprint from his chair tries, in memory only, dropped at the end).
        from avi_bot.hearing import voice_id as vid
        face = {"in_view": True}                       # at his chair: the camera's view
        voices = vid.VoiceID(vid.onnx_embed(os.path.join(os.environ["USERPROFILE"], "avi", vid.MODEL)))
        SESSION = session(spot, careful, voices, lambda: face["in_view"])
        v_says("Hi. This is the room test. Every time I say go, say: hey V, what time is it. "
               "In your normal voice. First four from your chair.", 1.0)
        # Until three of his wakes have counted (his voiceprint and his level start from
        # them, with his face in view), at least three tries and at most seven. In both
        # room tests so far only two did, so neither check ever came into play.
        tries = 0
        while tries < 3 or (SESSION["voices"].status()["wakes"] < 3 and tries < 7):
            trial("chair", GO.format(next(n)), TARGET)
            tries += 1
        OUT["chair_tries_to_learn_him"] = tries
        face["in_view"] = False
        v_says("Now go to your bed, and sit or lie there. I'll start again in fifteen seconds.", 15.0)
        for _ in range(3):
            trial("bed", GO.format(next(n)), TARGET)
        v_says("Now get up and walk slowly around the room. Keep walking while you talk.", 4.0)
        for _ in range(3):
            trial("walking", GO.format(next(n)), TARGET, listen=LISTEN_S + 1.0)
        v_says("Last two. Go to the far side of the room. When I say go, walk past me and "
               "say it as you pass.", 8.0)
        for _ in range(2):
            trial("passing", PASS.format(next(n)), TARGET, listen=LISTEN_S + 2.0)
            v_says("Back to the far side.", 6.0)
    elif wake:
        # 2026-11-13, after d82527a: the wake re-check and the quiet-reply drop, measured
        # on his voice with his phone's music on (2 ft left of the board), against v3.
        SESSION = session(spot, careful)
        v_says("Hi. This is the hearing test with your music on. Every time I say go, say: "
               "hey V, what time is it. In your normal voice.", 1.0)
        for _ in range(4):
            trial("A", GO.format(next(n)), TARGET)
        v_says("Now only my name. When I say go, say only: hey V.", 1.0)
        for _ in range(3):
            trial("S", SHORT.format(next(n)), "Hey V")
        for _ in range(2):
            trial("B", WAIT.format(next(n)), TARGET, listen=LISTEN_S + 2.0)
        trial("N", "Now stay quiet for half a minute. Leave the music on.", None, listen=30.0)
        v_says("Now please stay quiet while I say a few things.", 2.0)
        for line in am.LINES[:4]:
            trial("C", line, None, listen=3.0)
    elif work:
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
                      for p in (("chair", "bed", "walking", "passing") if room else ("A", "S", "B") if wake
                                else ("A", "B") if work else ("A", "Q1", "Q2", "Q3"))}

    def not_his(rows, target):
        return [r for r in rows if not target or r["like_target"] < 0.6 or r["like_v_line"] >= 0.6]
    # False detections: anything passed on that was not his sentence, and what V's own
    # Hearing would have made of it (a wake or command with nobody in view; a reply
    # inside the window after V spoke). Words are never shown.
    others = [r for t in T for r in not_his(t["utterances"], t["part"] in (
        "A", "S", "B", "Q1", "Q2", "Q3", "chair", "bed", "walking", "passing"))]
    OUT["summary"]["false"] = {
        "passed_on": len(others),
        "v_would_act_cold": sum(r["v_cold"] in ("command", "wake", "stop") for r in others),
        "v_would_take_as_reply": sum(r["v_after_speaking"] in ("followup", "command", "stop") for r in others),
        "levels_dbfs": sorted(r["dbfs"] for r in others)}
    if room:
        for p in ("chair", "bed", "walking", "passing"):
            OUT["summary"][p]["his_level_dbfs"] = [r["dbfs"] for t in part(p) for r in t["utterances"]
                                                   if r["like_target"] >= 0.6]
            OUT["summary"][p]["like_his_voice"] = [r["like_his_voice"] for t in part(p) for r in t["utterances"]
                                                   if r["like_target"] >= 0.6]
        c, r = SESSION["cold"], SESSION["reply"]
        OUT["summary"]["voice_match"] = {"voiceprint": SESSION["voices"].status(),
                                         "dropped_as_not_his_cold": c.not_their_voice,
                                         "dropped_as_not_his_reply": r.not_their_voice,
                                         "errors": c.voice_errors + r.voice_errors}
    if wake:
        mine = [r for t in T if t["part"] in ("A", "S", "B") for r in t["utterances"]
                if r["like_target"] >= 0.6 and r["like_v_line"] < 0.6]
        tries = [t for t in T if t["part"] in ("A", "S", "B")]
        OUT["summary"]["wake_with_music"] = {
            "cold_wakes": f"{sum(t['v_cold_command'] for t in tries)}/{len(tries)}",
            "previous_v3": "2/6",
            "missed_speech": sum(not t["heard_him"] for t in tries),
            "handed_on_after_speech_s": sorted(r["handed_on_after_speech_s"] for r in mine
                                               if r["handed_on_after_speech_s"] is not None),
            "decide_s": sorted(r["decide_s"] for r in mine if r["decide_s"] is not None)}
        c, r = SESSION["cold"], SESSION["reply"]
        OUT["summary"]["hearing_counts"] = {
            "cold": {k: getattr(c, k) for k in ("spotted", "woke", "blank", "near", "rescued",
                                                 "checked", "recovered", "too_quiet")},
            "reply_too_quiet": r.too_quiet, "voice_db": c.voice_db()}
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

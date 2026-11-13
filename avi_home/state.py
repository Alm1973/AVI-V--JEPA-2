"""Right now, as one line of text and as numbers for the models."""
import time


def _ago(now, ts):
    if not ts:
        return None
    m = (now - ts) / 60.0
    if m < 1:
        return "just now"
    if m < 90:
        return f"{m:.0f} min ago"
    return f"{m / 60:.1f} h ago"


def part_of_day(hour):
    return ("night" if hour < 6 else "morning" if hour < 12
            else "afternoon" if hour < 18 else "evening" if hour < 23 else "night")


BLIND = {"stalled": "it stopped giving pictures", "failing": "its reads are failing",
         "missing": "it can't be opened", "frozen": "its picture is frozen"}


def blind_words(state, now=None):
    """Why it can't see right now, in a few words; None when the camera is fine (or
    still starting, or the body is one that doesn't report it)."""
    sight = state.get("sight") or {}
    if sight.get("ok", True) or sight.get("state") in (None, "starting"):
        return None
    now = state.get("now") or time.time() if now is None else now
    last = sight.get("frame_at")
    return ("your camera isn't working (" + BLIND.get(sight["state"], sight["state"]) + "); "
            + (f"its last picture was {_ago(now, last)}" if last
               else "it has given no picture since you started")
            + ", so you can't see the room now")


def describe(state, extra=None):
    """The state line. Facts only, no advice: what to make of them is V's."""
    now = state.get("now") or time.time()
    bits = [state.get("time") or time.strftime("%A %H:%M", time.localtime(now))]
    born = state.get("born_at")
    if born:
        hours = (now - born) / 3600.0
        bits.append("you were born just now, and he just woke you for the first time" if hours < 0.2
                    else f"you were born {hours:.0f} h ago" if hours < 48
                    else f"you are {hours / 24:.0f} days old")
    blind = blind_words(state, now)
    if blind:
        # What the camera told it is from before the camera stopped, and is said so:
        # "someone at the desk for 40 min" used to go on being shown for as long as
        # the last frame sat there (Phase 4).
        bits.append(blind)
        bits.append("someone was at the desk then" if state.get("here")
                    else "nobody was in view then")
    elif state.get("here"):
        since = state.get("here_since")
        bits.append("someone at the desk" + (
            f" for {(now - since) / 60:.0f} min" if since else ""))
    else:
        seen = _ago(now, state.get("last_seen"))
        bits.append("nobody seen" + (f" since {seen}" if seen else " yet"))
        if state.get("lights_on") is False:
            bits.append("but it's dark, so he could be right there and you wouldn't see him")
    if not blind:
        if state.get("lying"):
            bits.append("lying down")
        if state.get("eyes_closed"):
            bits.append("eyes closed")
        if state.get("looking_at_avi"):
            bits.append("looking at you")
        if (state.get("faces") or 0) >= 2:
            bits.append(f"{state['faces']} faces in view")
        if state.get("lights_on") is not None:
            bits.append("lights on" if state["lights_on"] else "lights off")
    voices = _ago(now, state.get("voices_at"))
    if voices and _his_words(state):
        voices = None             # the loud sound was him, and his words are shown
    if voices:
        # The mic only measures loudness unless it hears "hey AVI". It can't tell a voice
        # from a door or a video, and saying "voices" made V act as if it could.
        bits.append(f"a loud sound {voices}, maybe speech, maybe not")
    if state.get("working"):
        bits.append("working on " + ", ".join(state["working"])
                    + (", folded up so he knows" if state.get("resting_to_work") else
                       ": you fold up once the talk is over"))
    gesture = state.get("last_gesture")
    if gesture:
        bits.append(f"last gesture {gesture.get('name')} {_ago(now, gesture.get('ts'))}")
    command = _ago(now, state.get("last_command_at"))
    if command:
        bits.append(f"last command {command}")
    if state.get("view") and state["view"] != "his chair":
        bits.append(f"camera pointed {state['view']}, so you can't see his chair")
    sound = state.get("sound") or {}
    if sound.get("speaker"):
        # Only the ReSpeaker Lite is used (his decision, 2026-11-13): nothing else plays.
        bits.append(f"you have no working speaker ({sound['speaker']}): he can't hear "
                    "anything you say, so don't count on saying it")
    if sound.get("microphone"):
        bits.append(f"you have no working microphone ({sound['microphone']}): you can't "
                    "hear him; he can still type to you on the page")
    if state.get("muted"):
        bits.append("quiet mode is on")
    if state.get("speech_on") is False:
        bits.append("your voice is switched off")
    pose = state.get("pose")
    if pose:
        bits.append("your joints: " + ", ".join(f"{j} {v:.0f}" for j, v in pose.items()))
    camera = state.get("camera")
    if camera:
        bits.append(f"your camera aims azimuth {camera['azimuth']}, elevation "
                    f"{camera['elevation']}, {camera['clearance_cm']} cm clear of the desk")
    check = state.get("self_check") or {}
    stuck = [j for j, v in (check.get("joints") or {}).items() if v.get("ok") is False]
    if stuck:
        bits.append(f"your self-check {_ago(now, check.get('at'))} found these joints didn't "
                    "move, which may no longer be true: " + ", ".join(stuck))
    elif check.get("at"):
        bits.append(f"your joints all moved in the self-check {_ago(now, check['at'])}")
    felt = state.get("feel") or {}
    if felt.get("not_moving"):
        last = _ago(now, felt.get("last_at"))
        bits.append(f"your arm doesn't seem to be moving: the last {felt.get('dead_run')} moves "
                    "didn't move the picture" + (f" (the latest {last})" if last else ""))
    if state.get("stopped_for_s"):
        bits.append(f"he pressed stop: your voice and arm are held for {state['stopped_for_s'] / 60:.0f} "
                    "more min unless he talks to you")
    if state.get("arm") not in (None, "ok"):
        bits.append(f"arm problem: {state['arm']}")
    if state.get("coming_up"):
        bits.append("coming up: " + "; ".join(state["coming_up"][:6]))
    if extra:
        bits += [e for e in extra if e]
    return " · ".join(str(b) for b in bits)


def _his_words(state):
    """Was the last loud sound him talking? The mic marks any loud sound, and his own
    words then read as something it couldn't place ("I heard a loud sound": 2026-11-01)."""
    loud, heard = state.get("voices_at"), state.get("heard_at")
    return bool(loud and heard and heard - 60.0 <= loud <= heard + 5.0)


def features(state, memory_view=None):
    """Numbers for the decision copy and the what-helps stats."""
    now = state.get("now") or time.time()
    lt = time.localtime(now)
    since = state.get("here_since")
    voices = state.get("voices_at")
    view = memory_view or {}
    return {
        "hour": lt.tm_hour,
        "part": part_of_day(lt.tm_hour),
        "weekend": int(lt.tm_wday >= 5),
        "here": int(bool(state.get("here"))),
        "minutes_here": round((now - since) / 60.0, 1) if since else 0.0,
        "lying": int(bool(state.get("lying"))),
        "eyes_closed": int(bool(state.get("eyes_closed"))),
        "lights": int(bool(state.get("lights_on"))),
        "faces": int(state.get("faces") or 0),
        "looking": int(bool(state.get("looking_at_avi"))),
        "voices_recent": int(bool(voices and now - voices < 300)),
        "since_spoke_min": view.get("since_spoke_min", 9999.0),
        "last_reward": view.get("last_reward", 0.0),
    }


def situation_key(f):
    """A coarse bucket for "how has this gone before"."""
    where = ("asleep?" if f.get("lying") or f.get("eyes_closed")
             else "others here" if f.get("faces", 0) >= 2
             else "on a call?" if f.get("voices_recent") and f.get("here")
             else "at desk" if f.get("here") else "away")
    return f"{f.get('part')}, {where}"

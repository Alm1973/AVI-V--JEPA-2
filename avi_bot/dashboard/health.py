"""Is every part of AVI actually running? One answer per part.

Two silent failures in one day motivated this: latent recording switched off
by every restart, and base_yaw going limp mid-survey with nothing in the log.
Each check reports ok / stale / off with the evidence, so "is it learning?"
has an answer that does not depend on reading logs.
"""

import time

# A loop that has not produced anything for this long is not running.
PRESENCE_STALE_S = 120          # samples every 20 s
LATENT_STALE_S = 120            # one latent every 15 s


def wait_until(fn, minutes, what, note=print, every_s=20.0,
               clock=time.time, sleep=time.sleep):
    """fn()'s first truthy result, retried for `minutes`; else None.

    The 08:10 start quit on the first try: no Tailscale address yet on Oct
    14 and 15, COM5 not there on other days, and that was the whole day gone.
    Exceptions count as "not yet"; the last one is said when it gives up.
    """
    end = clock() + minutes * 60.0
    last, said = None, False
    while True:
        try:
            got = fn()
            if got:
                return got
            last = None
        except Exception as exc:
            last = exc
        if clock() >= end:
            note(f"gave up waiting for {what} after {minutes:g} min"
                 + (f": {last!r}" if last else ""))
            return None
        if not said:
            note(f"waiting up to {minutes:g} min for {what}"
                 + (f": {last!r}" if last else ""))
            said = True
        sleep(every_s)


def check(now, presence_last_ts=None, latents_on=False, latent_last_ts=None,
          latent_error=None, brain_error=None, brain_started=False,
          scan_every_min=0.0, last_scan_ts=None, ends_in_s=None,
          voice=None, arm_link=None, selfcheck=None, hearing=None):
    out = {}
    if presence_last_ts is None:
        out["presence"] = {"state": "stale", "why": "no looks recorded"}
    else:
        age = now - presence_last_ts
        out["presence"] = {"state": "ok" if age < PRESENCE_STALE_S
                           else "stale", "last_look_s": round(age)}
    if not latents_on:
        out["latents"] = {"state": "off"}
    elif latent_error:
        out["latents"] = {"state": "broken", "why": latent_error}
    elif latent_last_ts is None or now - latent_last_ts > LATENT_STALE_S:
        out["latents"] = {"state": "stale",
                          "last_s": None if latent_last_ts is None
                          else round(now - latent_last_ts)}
    else:
        out["latents"] = {"state": "ok",
                          "last_s": round(now - latent_last_ts)}
    if brain_error:
        out["brain"] = {"state": "broken", "why": brain_error}
    else:
        out["brain"] = {"state": "ok" if brain_started else "idle"}
    out["desk_scans"] = {
        "state": "on" if scan_every_min else "off",
        "every_min": scan_every_min or 0,
        "last_s": None if last_scan_ts is None else round(now - last_scan_ts)}
    if arm_link is not None:
        # The serial link to the Arduino. Without it here, a dropped USB
        # cable left health saying "all running" over a dead arm.
        out["arm"] = ({"state": "ok"} if arm_link == "ok"
                      else {"state": "broken", "why": str(arm_link)[:160]})
    if voice is not None:
        # Speaker.status(). "silent" is the fallback when Piper fails: it
        # "speaks" without a sound, so it counts as broken, not quiet.
        if not voice.get("on"):
            out["voice"] = {"state": "off"}
        elif voice.get("error") or voice.get("backend") == "silent":
            out["voice"] = {"state": "broken",
                            "why": voice.get("error")
                            or "fell back to the silent voice"}
        else:
            out["voice"] = {"state": "ok", "said": voice.get("said", 0),
                            "backend": voice.get("backend")}
    if hearing is not None:
        # The ReSpeaker loop (server.hear_loop): off when unplugged or
        # switched off, broken when the mic or a model failed to open.
        out["hearing"] = dict(hearing)
    if selfcheck is not None:
        # The daily self-check (perception/selfmodel.py): a joint that no
        # longer moves the picture is broken until a later check says not.
        stuck = [j for j, v in (selfcheck.get("joints") or {}).items()
                 if v.get("ok") is False]
        out["joints"] = ({"state": "broken", "why": "not moving: "
                          + ", ".join(stuck), "day": selfcheck.get("day")}
                         if stuck else {"state": "ok",
                                        "day": selfcheck.get("day")})
    if ends_in_s is not None:
        out["dashboard"] = {"state": "ok", "ends_in_min":
                            round(ends_in_s / 60.0)}
    bad = [k for k, v in out.items() if v["state"] in ("stale", "broken")]
    out["summary"] = "all running" if not bad else "check: " + ", ".join(bad)
    return out

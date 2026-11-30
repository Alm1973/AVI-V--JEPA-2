"""Is every part of V actually running? One answer per part.

Two silent failures in one day motivated this: latent recording switched off
by every restart, and base_yaw going limp mid-survey with nothing in the log.
Each check reports ok / stale / off with the evidence, so "is it learning?"
has an answer that does not depend on reading logs.
"""

import json
import os
import shutil
import time
from pathlib import Path

# A loop that has not produced anything for this long is not running.
PRESENCE_STALE_S = 120          # samples every 20 s
LATENT_STALE_S = 120            # one latent every 15 s
# Resources (plan.md 7.2, 2026-11-30): thresholds, so a warning means something.
BACKUP_STALE_S = 36 * 3600      # backups are hourly; a day and a half without one is wrong
DISK_LOW_GB, DISK_BAD_GB = 10.0, 3.0
RAM_LOW_GB, RAM_BAD_GB = 2.0, 0.75


def resources(now, backups=None, disk=None, free_ram_gb=None):
    """Backup age and the last restore test, free disk and free memory, each
    ok / stale / broken with its numbers. backups: the folder the watchdog keeps them
    in; disk: a path on the drive V lives on."""
    out = {}
    if backups is not None:
        folder = Path(backups)
        shots = sorted(p for p in folder.glob("mind-*.db") if p.stem.count("-") == 2)
        status = {}
        try:
            status = json.loads((folder / "status.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        test = status.get("restore_test") or {}
        if not shots:
            out["backup"] = {"state": "stale", "why": "no backup yet"}
        else:
            age = now - shots[-1].stat().st_mtime
            out["backup"] = {"state": "ok" if age < BACKUP_STALE_S else "stale",
                             "age_h": round(age / 3600.0, 1), "last": shots[-1].name}
        if status.get("error"):
            out["backup"] = {"state": "broken", "why": str(status["error"])[:160]}
        elif test.get("ok") is False:
            out["backup"] = {"state": "broken", "why": "restore test failed: "
                             + str(test.get("error"))[:140]}
    if disk is not None:
        try:
            free = shutil.disk_usage(disk).free / 2 ** 30
            out["disk"] = {"state": "ok" if free >= DISK_LOW_GB else
                           "stale" if free >= DISK_BAD_GB else "broken", "free_gb": round(free, 1)}
        except OSError as exc:
            out["disk"] = {"state": "broken", "why": repr(exc)[:120]}
    if free_ram_gb is not None:
        out["ram"] = {"state": "ok" if free_ram_gb >= RAM_LOW_GB else
                      "stale" if free_ram_gb >= RAM_BAD_GB else "broken",
                      "free_gb": round(free_ram_gb, 1)}
    return out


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
          ends_in_s=None,
          voice=None, arm_link=None, selfcheck=None, hearing=None, extra=None):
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
    out.update(extra or {})
    bad = [k for k, v in out.items() if v["state"] in ("stale", "broken")]
    out["summary"] = "all running" if not bad else "check: " + ", ".join(bad)
    return out

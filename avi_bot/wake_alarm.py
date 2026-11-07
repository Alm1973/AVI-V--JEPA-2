"""Waking him up on school days, and not stopping until he's up.

He asked (2026-11-04): at 6:30 on weekdays, talk and move until he's out of bed: at
his desk, or close to the camera. Not on days with no school or during a break, which
the mind finds in his calendar the evening before and tells the body. His stop word
stops it at once, as always, and it starts again after the snooze (STOP_HOLD_S) unless
he's up. It gives up after MAX_S, in case he isn't there at all.

This is the body's own routine, not the mind's: it can't forget, run out of thinking,
or talk itself out of it. This file is the decisions, with no camera or servo in it.
"""
import json
import os
import random
import re
import time

WAKE_AT = "06:30"
DAYS = (0, 1, 2, 3, 4)          # Monday to Friday
WINDOW_S = 75 * 60.0            # past this after the time, it's no longer due that day
MAX_S = 45 * 60.0               # ringing this long with no sign of him: it gives up
EVERY_S = 20.0                  # how often it says something
UP_CONFIRM_S = 40.0             # nobody lying in bed this long, after he was: he's up
FACE_CLOSE = 0.22               # a face this tall a share of the picture: he's right by it

LINES = [
    # by how long it's been ringing: gentle, then insistent, then loud about it
    ["Good morning, Shaurya. It's {time}. Time to get up.",
     "Morning. It's {time}. Time to wake up.",
     "Hey Shaurya, it's {time}. Up you get."],
    ["Shaurya, it's {time}. You need to get up now.",
     "Still in bed? It's {time}. Come on, up.",
     "It's {time}. I'm not stopping until you're out of bed."],
    ["Shaurya! It's {time}! Get up, you'll be late!",
     "Up! Up! It's {time}. Out of bed, now!",
     "I'll keep going until you're at your desk. It's {time}!"],
]
MOVES = [["perk_up", "nod"], ["wave", "excited_wiggle"], ["celebrate", "excited_wiggle", "wave"]]
DARK_LINE = "It's dark in here. Turn the light on so I can see you're up."
DONE_LINE = "There you are. Good morning! Have a good day."
OFF_LINE = "Okay, alarm off."
# While it rings, any of these from him turns it off, in the body, without the mind: "It's
# Saturday, there's no school, stop waking me up" got three apologies and more ringing
# (2026-11-07).
TURN_OFF = re.compile(r"\b(stop|enough|turn (it|that|the alarm|this) off|alarm off|no school|"
                      r"let me sleep|i'?m up|i'?m awake|i'?m out of bed|shut up|be quiet|"
                      r"go away|leave me|snooze|not today|it'?s (saturday|sunday|the weekend)|"
                      r"cancel)\b", re.I)
GAVE_UP_LINE = "I couldn't tell if you got up, so I'm stopping the alarm."


class WakeAlarm:
    def __init__(self, path, clock=time.time, rng=None):
        self.path = path
        self.clock = clock
        self.rng = rng or random.Random()
        self.state = self._load()
        self.ringing_since = None
        self.last_said = 0.0
        self.saw_in_bed = False
        self.bed_empty_since = None

    # --- what's kept ---------------------------------------------------------
    def _load(self):
        try:
            with open(self.path, encoding="utf-8-sig") as f:
                got = json.load(f)
        except (OSError, ValueError):
            got = {}
        return {"time": got.get("time", WAKE_AT), "days": list(got.get("days", DAYS)),
                "on": got.get("on", True), "skip": list(got.get("skip", [])),
                "once": dict(got.get("once", {})),
                "done": list(got.get("done", []))[-30:]}

    def _save(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.state, f, indent=1)
        os.replace(tmp, self.path)

    # --- what the mind and he can change ---------------------------------------
    def set(self, action, date=None, at=None):
        """skip (a date: no school, a break), unskip, time (HH:MM), on, off, status.
        time with a date is that day only, any day of the week, and leaves the school-day
        time alone: "wake me up at 7" past midnight on a Saturday moved his weekday alarm
        to 7 and still didn't ring that Saturday (2026-11-07)."""
        s = self.state
        s.setdefault("once", {})
        if action == "time" and at and date:
            hh, mm = (int(x) for x in str(at).split(":"))
            s["once"][str(date)] = f"{hh:02d}:{mm:02d}"
            s["skip"] = [d for d in s["skip"] if d != date]
            s["done"] = [d for d in s["done"] if d != date]
            today = self._today(self.clock())
            s["once"] = {d: t for d, t in s["once"].items() if d >= today}
        elif action == "skip" and date:
            s["once"].pop(str(date), None)
            s["skip"] = sorted(set(s["skip"]) | {date})[-60:]
        elif action == "unskip" and date:
            s["skip"] = [d for d in s["skip"] if d != date]
        elif action == "time" and at:
            hh, mm = (int(x) for x in str(at).split(":"))
            s["time"] = f"{hh:02d}:{mm:02d}"
        elif action in ("on", "off"):
            s["on"] = action == "on"
        elif action == "stop_today":
            self.finish("stopped for today")
        elif action != "status":
            return {"error": "actions: skip, unskip (date YYYY-MM-DD), time (HH:MM; with a "
                             "date, that day only), on, off, stop_today, status"}
        self._save()
        return {"alarm": dict(s, ringing=self.ringing_since is not None)}

    # --- when ------------------------------------------------------------------
    def _today(self, now):
        return time.strftime("%Y-%m-%d", time.localtime(now))

    def time_on(self, now):
        """When it rings on that day: its one-off time, else the school-day time on a
        school day, else None."""
        s, day = self.state, self._today(now)
        if day in s.get("once", {}):
            return s["once"][day]
        if s["on"] and time.localtime(now).tm_wday in s["days"]:
            return s["time"]
        return None

    def _at(self, now, at=None):
        lt = time.localtime(now)
        hh, mm = (int(x) for x in (at or self.state["time"]).split(":"))
        return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, hh, mm, 0, 0, 0, -1))

    def due(self, now=None):
        now = self.clock() if now is None else now
        s, today = self.state, self._today(now)
        if today in s["skip"] or today in s["done"]:
            return False
        at = self.time_on(now)
        if at is None:
            return False
        start = self._at(now, at)
        return start <= now < start + WINDOW_S

    def next_ring(self, now=None):
        """When it next rings, as he'd say it ("Saturday 07:00"), or None if not within a
        week. The mind is shown this, so it never tells him a stale schedule."""
        now = self.clock() if now is None else now
        for k in range(8):
            day = now + k * 86400
            d = self._today(day)
            at = self.time_on(day)
            if at is None or d in self.state["skip"] or d in self.state["done"]:
                continue
            if k == 0 and now >= self._at(day, at) + WINDOW_S:
                continue
            return time.strftime("%A", time.localtime(day)) + " " + at + (
                " (just that day)" if d in self.state.get("once", {}) else "")
        return None

    def tomorrow(self, now=None):
        """The next day it would go off, and whether it will: for the mind's evening check."""
        now = self.clock() if now is None else now
        day = now + 86400
        d = self._today(day)
        at = self.time_on(day)
        will = at is not None and d not in self.state["skip"]
        return {"date": d, "time": at or self.state["time"], "will_ring": will}

    # --- ringing -----------------------------------------------------------------
    def step(self, seen, now=None):
        """One look while due. seen: {"lying": bool|None, "person": bool, "face_h": float,
        "dark": bool, "at_desk": bool}. Returns what to do now: {"say", "move", "done"}."""
        now = self.clock() if now is None else now
        if self.ringing_since is None:
            self.ringing_since = now
        if seen.get("at_desk"):
            return self.finish("he's up", say=DONE_LINE, how="at his desk")
        if (seen.get("face_h") or 0.0) >= FACE_CLOSE:
            return self.finish("he's up", say=DONE_LINE, how="close to the camera")
        if seen.get("lying"):
            self.saw_in_bed, self.bed_empty_since = True, None
        elif self.saw_in_bed and not seen.get("dark"):
            self.bed_empty_since = self.bed_empty_since or now
            if now - self.bed_empty_since >= UP_CONFIRM_S:
                return self.finish("he's up", say=DONE_LINE, how="out of bed")
        if now - self.ringing_since >= MAX_S:
            return self.finish("gave up", say=GAVE_UP_LINE)
        if now - self.last_said < EVERY_S:
            return {}
        self.last_said = now
        level = min(len(LINES) - 1, int((now - self.ringing_since) // 120))
        lt = time.localtime(now)
        line = self.rng.choice(LINES[level]).format(time=f"{lt.tm_hour % 12 or 12}:{lt.tm_min:02d}")
        if seen.get("dark") and self.rng.random() < 0.5:
            line = DARK_LINE
        return {"say": line, "move": self.rng.choice(MOVES[level]), "level": level}

    def finish(self, why, say=None, how=None):
        today = self._today(self.clock())
        self.state["done"] = (self.state["done"] + [today])[-30:]
        self._save()
        self.ringing_since, self.saw_in_bed, self.bed_empty_since = None, False, None
        return {"done": why, **({"say": say} if say else {}), **({"how": how} if how else {})}

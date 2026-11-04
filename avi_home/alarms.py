"""Alarms: a skill that starts as a background job at a set time, like wake_alarm at
6:30 to get him up. A job started the night before would be ended by any restart of
the mind on the way, so the alarm is kept in memory instead and its job starts when
the time comes.

alarms.json in its home holds alarms set from outside (his requests through Claude).
Each is taken into memory once, by id, so a later push of the same file can't set
off an alarm that already went.
"""
import json
import os
import time

FILE = "alarms.json"
LATE_S = 1800.0         # past this an alarm is history, not an alarm
FORMAT = "%Y-%m-%d %H:%M"


def when(at):
    """Seconds since the epoch, from a number or local "YYYY-MM-DD HH:MM"."""
    if isinstance(at, (int, float)):
        return float(at)
    return time.mktime(time.strptime(str(at).strip(), FORMAT))


class Alarms:
    def __init__(self, home, memory, clock=time.time):
        self.home = str(home)
        self.memory = memory
        self.clock = clock
        self._take_file()

    def _all(self):
        return list(self.memory.get("alarms", []))

    def _save(self, alarms):
        self.memory.put("alarms", alarms)

    def _take_file(self):
        try:
            with open(os.path.join(self.home, FILE), encoding="utf-8") as f:
                seeds = json.load(f)
        except (OSError, ValueError):
            return
        known = set(self.memory.get("alarms_seen", []))
        alarms = self._all()
        for a in seeds if isinstance(seeds, list) else []:
            if not isinstance(a, dict) or not a.get("id") or a["id"] in known:
                continue
            try:
                alarms.append({"id": str(a["id"]), "at": when(a["at"]),
                               "skill": str(a.get("skill") or "wake_alarm"),
                               "args": dict(a.get("args") or {})})
            except (KeyError, ValueError, TypeError):
                continue
            known.add(a["id"])
        self._save(alarms)
        self.memory.put("alarms_seen", sorted(known))

    def add(self, at, skill="wake_alarm", args=None):
        t = when(at)
        alarm = {"id": f"{skill}-{int(t)}", "at": t, "skill": skill, "args": dict(args or {})}
        self._save([a for a in self._all() if a["id"] != alarm["id"]] + [alarm])
        return alarm

    def cancel(self, alarm_id=None):
        left = [a for a in self._all() if alarm_id is not None and a["id"] != alarm_id]
        gone = len(self._all()) - len(left)
        self._save(left)
        return gone

    def take_due(self):
        """[(alarm, late?)] whose time has come, taken off the list."""
        now = self.clock()
        due = [a for a in self._all() if a["at"] <= now]
        if due:
            self._save([a for a in self._all() if a["at"] > now])
        return [(a, now - a["at"] > LATE_S) for a in due]

    def words(self):
        return [f"{a['id']}: {a['skill']} at {time.strftime(FORMAT, time.localtime(a['at']))} "
                f"{json.dumps(a['args'])[:80]}" for a in sorted(self._all(), key=lambda a: a["at"])]

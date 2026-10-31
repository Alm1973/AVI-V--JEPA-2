"""His routine, learned from what actually happened next.

For each kind of event: how often it happens at each time of the week, smoothed
and weighted toward recent days. Nobody labels anything; the next event is the
label. It has to beat "same as yesterday" on days it hasn't seen, and that
comparison is what gets plotted.
"""
import time

import numpy as np

SLOTS = 96                 # 15-minute slots in a day
KINDS = ("arrived", "left", "lights_on", "lights_off", "eyes_closed", "gesture")
HALF_LIFE_DAYS = 21.0
SMOOTH = np.array([1, 2, 4, 2, 1], dtype=float) / 10.0
DAY = 86400.0


def slot_of(ts):
    lt = time.localtime(ts)
    return (lt.tm_hour * 60 + lt.tm_min) // 15


def day_type(ts):
    return 1 if time.localtime(ts).tm_wday >= 5 else 0


def day_of(ts):
    lt = time.localtime(ts)
    return lt.tm_year * 1000 + lt.tm_yday


def _smooth(row):
    out = np.zeros(SLOTS)
    k = len(SMOOTH) // 2
    for i, w in enumerate(SMOOTH):
        out += w * np.roll(row, i - k)
    return out


class Routine:
    def __init__(self):
        self.rate = {}     # (kind, day type) -> events per day in each slot
        self.days = 0

    def fit(self, events, now=None):
        """events: [(ts, kind, detail)]."""
        now = now if now is not None else time.time()
        weights = {}
        day_weight = {0: {}, 1: {}}
        for ts, kind, _ in events:
            weight = 0.5 ** (max(0.0, now - ts) / DAY / HALF_LIFE_DAYS)
            day_weight[day_type(ts)][day_of(ts)] = weight
            if kind in KINDS:
                row = weights.setdefault((kind, day_type(ts)), np.zeros(SLOTS))
                row[slot_of(ts)] += weight
        total = {t: sum(d.values()) for t, d in day_weight.items()}
        self.days = sum(len(d) for d in day_weight.values())
        self.rate = {k: _smooth(row) / max(total[k[1]], 1e-9)
                     for k, row in weights.items()}
        return self

    def expected(self, kind, ts, minutes=60):
        """Expected number of this event in the next `minutes`."""
        row = self.rate.get((kind, day_type(ts)))
        if row is None:
            return 0.0
        start = slot_of(ts)
        n = max(1, int(round(minutes / 15.0)))
        return float(sum(row[(start + i) % SLOTS] for i in range(n)))

    def likely_slot(self, kind, ts):
        row = self.rate.get((kind, day_type(ts)))
        if row is None or row.max() <= 0:
            return None, 0.0
        return int(np.argmax(row)), float(row.max())

    def predictions(self, ts, minutes=60, at_least=0.5):
        """Events it expects soon, as words."""
        out = []
        if self.days < 3:
            return out
        for kind in KINDS:
            p = self.expected(kind, ts, minutes)
            if p >= at_least:
                out.append(f"{kind} usually happens around now "
                           f"({min(p, 1.0):.0%} in the next {minutes} min)")
        return out


def _first_each_day(events, kind):
    """{day: minutes after midnight of the first such event}."""
    out = {}
    for ts, k, _ in events:
        if k == kind:
            out.setdefault(day_of(ts), slot_of(ts) * 15)
    return out


def score(events, kind="arrived", min_days=5):
    """Hold out each day in turn, past days only. Returns (model error, "same as
    yesterday" error) in minutes, or None until there are enough days."""
    firsts = _first_each_day(events, kind)
    days = sorted(firsts)
    if len(days) < min_days:
        return None
    model, yesterday = [], []
    for i in range(3, len(days)):
        day = days[i]
        cut = [e for e in events if day_of(e[0]) < day]
        now = cut[-1][0]
        r = Routine().fit(cut, now=now)
        when = [e[0] for e in events if day_of(e[0]) == day and e[1] == kind][0]
        slot, _ = r.likely_slot(kind, when)
        if slot is None:
            continue
        truth = firsts[day]
        model.append(abs(slot * 15 - truth))
        yesterday.append(abs(firsts[days[i - 1]] - truth))
    if not model:
        return None
    return float(np.mean(model)), float(np.mean(yesterday))

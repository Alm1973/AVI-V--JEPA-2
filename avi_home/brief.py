"""What's worth telling him when he says hi: his next events and new important mail.

He asked for V to be more proactive and smarter (2026-11-07), and his conversations
showed what it did instead: 32 of its 468 lines were "What can I do for you?" or
"Anything you want me to do this evening?", three in one hour. So in its own time it
keeps a short brief from his calendar and Gmail, and when he greets it, it leads with
one thing from it he hasn't heard yet.
"""
import json
import re
import time

BRIEF_EVERY_S = 1800.0          # how often the brief is refreshed, in its own time
TOLD_FOR_S = 12 * 3600.0        # an item told (or shown to it twice) rests this long
SHOWN_MAX = 2                   # shown on this many greetings, then it rests
MAIL_QUERY = "is:unread is:important newer_than:1d -category:promotions"
GREETING = re.compile(r"^\W*(hey|hi|hello|yo|sup|what'?s up|wassup|morning|good (morning|"
                      r"afternoon|evening)|i'?m (back|home)|anything new|what'?s new|"
                      r"what'?s going on|how'?s it going)\b", re.I)


class Brief:
    def __init__(self, memory, google, clock=time.time):
        self.memory = memory
        self.google = google
        self.clock = clock

    def due(self):
        b = self.memory.get("brief", {}) or {}
        return self.clock() - b.get("ts", 0) >= BRIEF_EVERY_S and self.google.ready()

    def store(self, items):
        self.memory.put("brief", {"ts": self.clock(), "items": list(items or [])})

    def refresh(self, force=False):
        """The brief, fetched and kept now (fetch and store split for a thread)."""
        if not force and not self.due():
            return False
        self.store(self.fetch())
        return True

    def fetch(self):
        """The next two days' events and today's important unread mail: network only, no
        memory, so it can run off the mind's thread. [] when Google isn't there."""
        if not self.google.ready():
            return []
        now = self.clock()
        items = []
        events = _json(self.google.run("calendar", days=2, limit=5))
        for e in events if isinstance(events, list) else []:
            if e.get("what"):
                items.append({"key": f"event:{e.get('what')}:{e.get('start')}",
                              "text": f"{e['what']} ({_when(e.get('start'), now)})"
                                      + (f" at {e['where']}" if e.get("where") else "")})
        mail = _json(self.google.run("gmail_search", query=MAIL_QUERY, limit=3))
        for m in mail if isinstance(mail, list) else []:
            who = re.sub(r"\s*<[^>]+>", "", m.get("from") or "").strip('" ')
            items.append({"key": f"mail:{m.get('id')}",
                          "text": f"email from {who or 'someone'}: {m.get('subject') or '(no subject)'}"})
        return items

    def words(self, limit=2):
        """Up to `limit` items he hasn't heard lately, marked shown. [] when none."""
        now = self.clock()
        b = self.memory.get("brief", {}) or {}
        told = {k: v for k, v in (self.memory.get("brief_told", {}) or {}).items()
                if now - v.get("ts", 0) < TOLD_FOR_S}
        fresh = [i for i in b.get("items", [])
                 if told.get(i["key"], {}).get("n", 0) < SHOWN_MAX][:limit]
        for i in fresh:
            t = told.get(i["key"], {"n": 0, "ts": now})
            told[i["key"]] = {"n": t["n"] + 1, "ts": t.get("ts", now)}
        self.memory.put("brief_told", told)
        return [i["text"] for i in fresh]


def _json(text):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def _when(start, now):
    """"today 15:00", "tomorrow 09:00", or the date: how he'd say it."""
    if not start:
        return "soon"
    try:
        if "T" in start:
            # His calendar gives his own local time with its offset: read as local.
            t = time.mktime(time.strptime(start[:19], "%Y-%m-%dT%H:%M:%S"))
            day = time.strftime("%Y-%m-%d", time.localtime(t))
            hm = time.strftime("%H:%M", time.localtime(t))
        else:
            day, hm = start, ""
    except ValueError:
        return start
    today = time.strftime("%Y-%m-%d", time.localtime(now))
    tomorrow = time.strftime("%Y-%m-%d", time.localtime(now + 86400))
    name = "today" if day == today else "tomorrow" if day == tomorrow else day
    return f"{name} {hm}".strip()

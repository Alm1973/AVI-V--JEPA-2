"""How he reacted to what AVI did. Nobody labels anything: this is the label.

Words here are for recognising a reaction, not rules for AVI's behaviour. The
rewards are read by AVI as experience, and it decides what to make of them.
"""
import re

WINDOW_S = 90.0        # how long after an action a reaction can belong to it

THANKS = re.compile(r"\b(thanks?|thank you|good (job|boy|robot)|nice|great|awesome|"
                    r"love (it|that)|perfect|well done|cool|yes)\b", re.I)
ANNOYED = re.compile(r"\b(shut up|be quiet|stop|go away|not now|leave me|annoying|"
                     r"bad (robot|boy)|don'?t (do|say|talk|ask|bother|interrupt))\b", re.I)
# "No, I'm good" answers the question. It isn't a complaint about asking it.
DECLINED = re.compile(r"^\W*no\b|\b(no thanks|i'?m (good|fine|ok|okay)|you'?re (good|fine|ok|okay)|"
                      r"don'?t need|nothing)\b", re.I)
UNDO = re.compile(r"\b(cancel|undo|never ?mind|forget it|put it back)\b", re.I)
REWARD = {"thanks": 1.0, "thumb_up": 1.0, "replied": 0.5, "looked": 0.2,
          "ignored": -0.1, "declined": -0.1, "undone": -0.5, "annoyed": -1.0, "thumb_down": -1.0,
          "stopped": -1.0, "nobody_there": 0.0}
# The same reactions, as the mind reads them.
PLAIN = {"thanks": "he thanked you", "thumb_up": "thumbs up", "replied": "he answered",
         "looked": "he looked at you", "ignored": "he said nothing",
         "declined": "he said no", "undone": "he undid it", "annoyed": "he was annoyed",
         "thumb_down": "thumbs down", "stopped": "he stopped you",
         "nobody_there": "nobody was there"}


def read_words(text):
    if UNDO.search(text or ""):
        return "undone"
    if ANNOYED.search(text or ""):
        return "annoyed"
    if DECLINED.search(text or ""):
        return "declined"
    if THANKS.search(text or ""):
        return "thanks"
    return "replied"


def read_event(ev):
    """An event -> a reaction name, or None if it isn't one."""
    kind, detail = ev["kind"], ev.get("detail") or {}
    if kind == "stopped":
        return "stopped"
    if kind == "reply":
        return read_words(detail.get("text"))
    if kind == "command":
        # He did something else: only words about what AVI just did count.
        reaction = read_words(detail.get("text"))
        return reaction if reaction != "replied" else None
    if kind == "gesture":
        return {"Thumb_Up": "thumb_up", "Thumb_Down": "thumb_down"}.get(detail.get("name"))
    if kind == "looked_at_avi":
        return "looked"
    return None


class Outcomes:
    def __init__(self, memory, clock, window=WINDOW_S):
        self.memory = memory
        self.clock = clock
        self.window = window
        self.looked = set()       # actions he looked at, but said nothing about

    def on_event(self, ev):
        """Returns the reaction it recorded, if any."""
        reaction = read_event(ev)
        if reaction is None:
            return None
        ts = ev.get("ts") or self.clock()
        fresh = [a for a in self.memory.open_actions() if 0 <= ts - a[1] <= self.window]
        if not fresh:
            return None
        newest = fresh[-1][0]
        if reaction == "looked":
            self.looked.add(newest)   # weak: a stronger reaction may still come
            return None
        for a in fresh:
            self.memory.react(a[0], reaction, REWARD[reaction])
            self.looked.discard(a[0])
        return reaction

    def expire(self, here=True):
        """Actions nobody reacted to. Being ignored only counts if he was there."""
        now = self.clock()
        out = []
        for action_id, ts, _ in self.memory.open_actions():
            if now - ts <= self.window:
                continue
            reaction = ("looked" if action_id in self.looked
                        else "ignored" if here else "nobody_there")
            self.memory.react(action_id, reaction, REWARD[reaction])
            self.looked.discard(action_id)
            out.append(reaction)
        return out

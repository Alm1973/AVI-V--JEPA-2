import skill


class Body:
    def __init__(self, states, events=()):
        self.states, self.evs, self.said, self.moves = list(states), list(events), [], []

    def events(self, after):
        evs = [e for e in self.evs if e["seq"] > after]
        return {"events": evs, "head": max([after] + [e["seq"] for e in self.evs])}

    def say(self, text):
        self.said.append(text)
        return {"said": True}

    def tool(self, name, args=None):
        self.moves.append((name, args))
        return {"ok": True}

    def state(self):
        return self.states.pop(0) if len(self.states) > 1 else self.states[0]


t = [0.0]
lying = {"now": 0, "faces": 1, "last_seen": 0, "lying": True, "view": "elsewhere"}
up = {"now": 0, "faces": 1, "last_seen": 0, "lying": False, "view": "elsewhere"}
b = Body([lying] * 5 + [up])
out = skill.alarm(b, {"text": "get up", "watch_s": 2}, clock=lambda: t[0], sleep=lambda s: None)
assert out["why"] == "the camera saw him get up", out
assert b.said[0] == "Reminder: get up." and ("play_emotion", {"name": "shake"}) in b.moves
print("ok")

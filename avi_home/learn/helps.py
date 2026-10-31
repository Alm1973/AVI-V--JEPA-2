"""What has helped, from his reactions. Shown to the mind as experience; it
isn't a controller and it overrides nothing."""
from collections import defaultdict

from state import situation_key

MIN_TO_REPORT = 2


def table(actions):
    """{(situation, kind): {"n", "mean", "good", "bad"}} over reacted actions."""
    out = defaultdict(lambda: {"n": 0, "total": 0.0, "good": 0, "bad": 0})
    for a in actions:
        if a.get("reward") is None or a.get("reaction") == "nobody_there":
            continue
        cell = out[(situation_key(a.get("situation") or {}), a["kind"])]
        cell["n"] += 1
        cell["total"] += a["reward"]
        cell["good"] += a["reward"] > 0
        cell["bad"] += a["reward"] < 0
    return {k: {"n": v["n"], "mean": v["total"] / v["n"],
                "good": v["good"], "bad": v["bad"]} for k, v in out.items()}


def experience(actions, situation=None, limit=8):
    """Lines of what happened before, this situation first, most evidence next."""
    rows = table(actions)
    def rank(item):
        (sit, _), cell = item
        return (sit != situation, -cell["n"])
    lines = []
    for (sit, kind), cell in sorted(rows.items(), key=rank):
        if cell["n"] < MIN_TO_REPORT:
            continue
        lines.append(f"{kind} ({sit}): {cell['good']} welcomed, {cell['bad']} unwelcome, "
                     f"{cell['n'] - cell['good'] - cell['bad']} neutral, of {cell['n']}")
    return lines[:limit]


def acceptance(actions):
    """Of what got a clear reaction, how much was welcome. None until there's any."""
    good = bad = 0
    for a in actions:
        reward = a.get("reward")
        if reward is None or a.get("reaction") == "nobody_there":
            continue
        good += reward > 0
        bad += reward < 0
    return good / (good + bad) if good + bad else None

"""What AVI wants to find out next.

Not raw surprise: something random stays surprising forever, and a robot chasing
that stares at noise. What counts is learning progress: error that's falling.
Things it's getting better at come first, and what it has mastered or can't get
anywhere on fades. This is the list the Mind sees as "what you want to know".
"""


def progress(errors, recent=5):
    """How much error fell: older average minus recent average. Positive means
    it's learning this."""
    if len(errors) < recent + 1:
        return None
    old = errors[:-recent]
    return sum(old) / len(old) - sum(errors[-recent:]) / recent


def open_questions(memory, people=None, gestures=None, curves=None, limit=6):
    out = []
    names = {b["key"]: b for b in memory.beliefs(limit=500)}
    for person in people or []:
        key = "who is " + person["name"]
        if key not in names:
            out.append((3.0, f"Who is {person['name']}? You've seen this face for "
                             f"{person['frames']} frames."))
    for g in gestures or []:
        key = "what " + g["name"] + " means"
        if key not in names:
            follows = ", ".join(g["followed_by"]) or "nothing in particular"
            out.append((2.0, f"What does {g['name']} mean? Seen {g['seen']} times, "
                             f"usually followed by: {follows}."))
    for b in names.values():
        if b["confidence"] < 0.6:
            out.append((1.0 + (0.6 - b["confidence"]),
                        f"Is it true that {b['key']}: {b['value']}? "
                        f"(confidence {b['confidence']:.0%})"))
    series = {}
    for row in curves or []:
        series.setdefault(row["name"], []).append(row["value"])
    for name, values in series.items():
        p = progress(values)
        if p is not None and p > 0:
            out.append((1.5 + min(p, 1.0), f"Your {name} is improving: keep testing it."))
    out.sort(key=lambda r: -r[0])
    return [text for _, text in out[:limit]]

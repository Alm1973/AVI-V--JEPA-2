"""What V found and finished (Phase 5.6, 2026-11-13): a daily and a weekly digest, put
together in plain code from its own records, never from a model's summary of them. It
says what was found, what wasn't (negative results stay in), what was made and whether
its tests passed, and what it cost in steps and model calls (5.7).

Written to `digests/` in its home. A digest with something in it is also kept for a
good moment (deferred.py), as an offer: V decides whether he hears about it.
"""
import os
import time

DAY = 86400.0
WEEK = 7 * DAY
FOLDER = "digests"
ENDS = {"answered": "found", "unanswered": "looked, found nothing", "stopped": "stopped",
        "dropped": "dropped"}


def _q(memory, sql, args=()):
    try:
        return memory._all(sql, args)
    except Exception:              # an older memory without that table: nothing to say
        return []


def collect(memory, since, until):
    """Everything closed or made after since, up to until, from the records."""
    qs = _q(memory, "SELECT id, question, state, outcome, ended_why, steps_used, calls_used "
                    "FROM curiosities WHERE closed_at > ? AND closed_at <= ? AND state IN "
                    "('answered','unanswered','stopped','dropped') ORDER BY closed_at",
            (since, until))
    tasks = _q(memory, "SELECT id, text, state, result, ended_why, checkpoint, steps, calls FROM "
                       "tasks WHERE updated > ? AND updated <= ? AND state IN ('done','stopped') "
                       "ORDER BY updated", (since, until))
    projects = _q(memory, "SELECT id, name, title, state, result, evaluation, evals, passed FROM "
                          "projects WHERE updated > ? AND updated <= ? ORDER BY id", (since, until))
    made = {}
    for pid, path, kind, versions in _q(
            memory, "SELECT project, path, kind, versions FROM artifacts WHERE ts > ? AND ts <= ? "
                    "ORDER BY path", (since, until)):
        made.setdefault(pid, []).append(f"{path} ({kind}" + (f", v{versions}" if versions > 1 else "") + ")")
    told = _q(memory, "SELECT text FROM deferred WHERE state='shared' AND closed_at > ? AND "
                      "closed_at <= ? AND COALESCE(source, '') != 'digest'", (since, until))
    limits = _q(memory, "SELECT reason, count(*) FROM audit WHERE decision='refused' AND ts > ? AND "
                        "ts <= ? AND reason LIKE '%the day''s limit%' GROUP BY reason", (since, until))
    still = _q(memory, "SELECT count(*) FROM curiosities WHERE state IN ('open','pursuing')")
    linked = {r[0] for r in _q(memory, "SELECT task FROM curiosities WHERE task IS NOT NULL")}
    return {"question_tasks": linked, "questions": qs, "tasks": tasks, "projects": projects, "made": made, "told": told, "limits": limits,
            "still_open": still[0][0] if still else 0}


def text(got, title):
    """The digest as Markdown, and a one-line count for the offer. Empty if nothing."""
    lines = []
    if got["questions"]:
        lines.append("## Questions")
        for i, q, st, out, why, steps, calls in got["questions"]:
            cost = f" [{steps} steps, {calls or 0} model calls]" if steps else ""
            lines.append(f"- [{i}] {q} -> {ENDS.get(st, st)}" + (f": {out}" if out else "")
                         + (f" ({why})" if st in ("stopped", "dropped") and why else "") + cost)
    # A task that pursued a question is told under its question.
    work = [t for t in got["tasks"] if t[0] not in got["question_tasks"]]
    if work:
        lines.append("## Work finished or stopped")
        for i, what, st, result, why, cp, steps, calls in work:
            end = f"done: {result}" if st == "done" and result else (
                "done" if st == "done" else f"stopped ({why}); got to: {cp or '-'}")
            lines.append(f"- [{i}] {what[:160]} -> {end} [{steps} steps, {calls or 0} model calls]")
    if got["projects"]:
        lines.append("## Projects")
        for pid, name, ptitle, st, result, ev, evals, passed in got["projects"]:
            tested = f"; tests: {passed} of {evals} runs passed, last {ev}" if evals else "; not tested"
            lines.append(f"- {name}: {ptitle} ({st}{tested})" + (f": {result}" if result else ""))
            for f in got["made"].get(pid, []):
                lines.append(f"  - made {f}")
    if got.get("limits"):
        # Phase 6.4: what it couldn't do because a day's budget was used up.
        lines.append("## Limits reached")
        lines += [f"- {why.split(':')[0]} ({n} call{'s' * (n != 1)} refused)" for why, n in got["limits"]]
    if got["told"]:
        lines.append("## Told him")
        lines += [f"- {t[0][:200]}" for t in got["told"]]
    if not lines:
        return "", ""
    total_calls = sum(q[6] or 0 for q in got["questions"]) + sum(t[7] or 0 for t in work)
    lines.append(f"\nQuestions still open: {got['still_open']}. Model calls on this work: "
                 f"{total_calls}.")
    n = len(got["questions"]) + len(work) + len(got["projects"])
    found = sum(1 for q in got["questions"] if q[2] == "answered")
    short = (f"{title}: {found} question{'s' * (found != 1)} answered, "
             f"{len(got['questions']) - found} not, {len(work)} other work, "
             f"{len(got['projects'])} project{'s' * (len(got['projects']) != 1)}")
    return f"# {title}\n\n" + "\n".join(lines) + "\n", short if n else ""


def write(memory, home, now=None, deferred=None):
    """The day's digest, and the week's once a week. Returns the paths written."""
    now = time.time() if now is None else now
    folder = os.path.join(home, FOLDER)
    paths = []
    plans = [("day", now - DAY, f"Digest {time.strftime('%Y-%m-%d', time.localtime(now))}",
              f"{time.strftime('%Y-%m-%d', time.localtime(now))}.md")]
    last_week = memory.get("digest_week") or 0.0
    if now - last_week >= WEEK:
        plans.append(("week", now - WEEK, f"Week to {time.strftime('%Y-%m-%d', time.localtime(now))}",
                      f"week-{time.strftime('%Y-%m-%d', time.localtime(now))}.md"))
    offered = False
    for which, since, title, name in plans:
        body, short = text(collect(memory, max(since, memory.get(f"digest_{which}_to") or 0.0), now),
                           title)
        if which == "week":
            memory.put("digest_week", now)
        if not body:
            continue
        memory.put(f"digest_{which}_to", now)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(body)
        paths.append(path)
        if deferred is not None and short and not offered:
            # One offer: the day's, or the week's when the day had nothing.
            deferred.add(f"{short}. It's in {FOLDER}/{name} if he wants it.", 0.4, source="digest")
            offered = True
    return paths

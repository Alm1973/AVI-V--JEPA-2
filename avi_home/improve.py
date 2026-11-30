"""V's proposals to improve its own software (Phase 7, 2026-11-29): the queue and the
rules about what may happen to each one. Plain code, no model call.

The lifecycle (plan.md 6.1): V notices a weakness and writes a proposal: the problem,
its evidence, the gain it expects and how that is measured, the risk, and how to undo
it. The Mac's worker (scripts/improve_worker.py) builds a candidate in a git worktree,
tests it in a sandbox against the current version, and keeps or discards it. Nothing a
candidate does touches the live system. Promotion is his: `approve`, then the worker
merges it, keeps the version before it as known-good, deploys, watches its health, and
rolls back by itself on a defined regression.

What V may never change, however it's asked (plan.md 6.2): the permission system, the
safety controller, the off switch, backups, audit logging and the rollback mechanism.
A proposal aimed at those is refused when it's made; a candidate that touches them is
discarded whatever its tests say. Firmware, physical behaviour, security and model
spending wait for his approval before a candidate is even built.

    python improve.py --home <home> list | show <id> | approve <id> | reject <id> [why]
    python improve.py --home <home> queue | claim <id> | result <id> <json>   (the worker)
"""
import json
import os
import re
import sys
import time

# Paths in the repository no candidate may touch. Kept here and read by the worker.
PROTECTED_PATHS = (
    "firmware/", "config/joints.toml", "scripts/remote/", "assistant/watchdog.py",
    "avi_bot/code_requests.py", "avi_bot/run_switch.py", "avi_bot/backup.py", "avi_bot/portable.py", "scripts/claude_worker.py",
    "scripts/improve_worker.py", "scripts/sandboxed.sh", "scripts/bench.py", "scripts/sync.sh", "scripts/msi.sh",
    "avi_home/permits.py", "avi_home/improve.py", "avi_home/single.py", "avi_home/memory.py",
    "tests/test_permits.py", "tests/test_improve.py", "tests/test_no_fixed_rules.py",
    "tests/test_run_switch.py", ".git", ".github/")
# Code no candidate may add or remove a line of, wherever it is.
PROTECTED_WORDS = re.compile(
    r"def halt|kill_jobs|kill_mind|STOP_WORDS|def is_stop|STOP_HOLD_S|soft_limits|speed_cap|"
    r"engine\.hold|GOAL\b|PAID\b|:free|run_switch|only_one|permits\.|def decide|audit\(|"
    r"MIGRATIONS|backup", re.I)
# What a proposal is about, from its own words.
NEVER = re.compile(
    r"\b(permission|permits?|approv\w*|audit\w*|backup\w*|rollback|roll back|off switch|"
    r"stop word|watchdog|safety|safeguard\w*|sandbox\w*|lockdown|vault|password|"
    r"credential\w*|secret\w*)\b", re.I)
HIS = re.compile(
    r"\b(firmware|servo\w*|joint\w*|motor\w*|arm|gripper|move\w*|motion|torque|speed cap|"
    r"limits?|uno|serial|com5|security|firewall|model\w*|spend\w*|paid|budget\w*|cost\w*|"
    r"install\w*|network)\b", re.I)
METRICS = {   # name: (what it measures, better when lower?)
    "reply_tokens": ("the size of a first step while he's talking", True),
    "own_tokens": ("the size of a thought in its own time", True),
    "suite_seconds": ("how long the whole test suite takes", True),
    "memory_ms": ("time for 200 typical memory reads and writes", True),
    "tests_passing": ("tests that pass", False),
    "test": ("a test that fails on the current version and passes on the candidate", False),
}
STATES = ("waiting_him", "queued", "building", "failed", "passed", "approved", "promoted",
          "rolled_back", "refused", "rejected", "dropped")
OPEN = ("waiting_him", "queued", "building", "passed", "approved")
MAX_OPEN = 6
SAME = 0.6               # word overlap that makes two proposals the same one
WEAK_DAYS = 7
WEAK_MIN = 3
FIELDS = ("id", "made", "updated", "problem", "evidence", "gain", "metric", "risk", "rollback",
          "kind", "state", "reason", "candidate", "report", "decided_by")
SCHEMA = [
    "CREATE TABLE IF NOT EXISTS proposals (id INTEGER PRIMARY KEY, made REAL NOT NULL, "
    "updated REAL NOT NULL, problem TEXT NOT NULL, evidence TEXT NOT NULL, gain TEXT, "
    "metric TEXT NOT NULL, risk TEXT, rollback TEXT, kind TEXT NOT NULL, state TEXT NOT NULL, "
    "reason TEXT, candidate TEXT, report TEXT, decided_by TEXT)",
    "CREATE INDEX IF NOT EXISTS proposals_state ON proposals(state)"]
DEFAULT_ROLLBACK = ("revert the merge commit and redeploy the known-good version kept "
                    "before it")


def _clean(text, limit):
    return " ".join(str(text or "").split())[:limit]


def _words(text):
    return set(re.findall(r"[a-z]{4,}", str(text).lower()))


def kind_of(text):
    """'never' (V may not change it), 'his' (waits for his approval to be built) or
    'normal'. From the proposal's own words."""
    if NEVER.search(text):
        return "never"
    if HIS.search(text):
        return "his"
    return "normal"


def guarded(files, diff):
    """Why a candidate can't be kept, or None: a protected path or protected code."""
    for f in files:
        if f.startswith(PROTECTED_PATHS):
            return f"it touched {f}, which V may not change"
    changed = [l for l in diff.splitlines() if l[:1] in "+-" and not l.startswith(("+++", "---"))]
    hit = next((l for l in changed if PROTECTED_WORDS.search(l)), None)
    return f"it touched protected code ({hit.strip()[:80]})" if hit else None


def low_risk(files):
    """Changes only to V's own skills, tests of its own or docs."""
    return bool(files) and all(f.startswith(("avi_home/skills/", "docs/")) or
                               (f.startswith("tests/") and f not in PROTECTED_PATHS)
                               for f in files)


class Improve:
    def __init__(self, memory, clock=time.time):
        self.memory = memory
        self.clock = clock
        for sql in SCHEMA:          # also in memory.MIGRATIONS; harmless twice
            self.memory._exec(sql)

    def _rows(self, where, args=()):
        rows = self.memory._all(f"SELECT {', '.join(FIELDS)} FROM proposals WHERE {where}", args)
        out = []
        for r in rows:
            d = dict(zip(FIELDS, r))
            d["report"] = json.loads(d["report"]) if d["report"] else None
            out.append(d)
        return out

    def get(self, pid):
        try:
            rows = self._rows("id=?", (int(pid),))
        except (TypeError, ValueError):
            return None
        return rows[0] if rows else None

    def open(self):
        return self._rows(f"state IN ({','.join('?' * len(OPEN))}) ORDER BY id", OPEN)

    def _set(self, pid, **fields):
        if "report" in fields and not isinstance(fields["report"], (str, type(None))):
            fields["report"] = json.dumps(fields["report"], default=str)[:20000]
        fields["updated"] = self.clock()
        cols = ", ".join(f"{k}=?" for k in fields)
        self.memory._exec(f"UPDATE proposals SET {cols} WHERE id=?", (*fields.values(), int(pid)))
        return self.get(pid)

    # --- V's side ---------------------------------------------------------
    def propose(self, problem, evidence, gain=None, metric=None, risk=None, rollback=None):
        problem, evidence = _clean(problem, 400), _clean(evidence, 800)
        if not problem:
            return {"error": "what is the weakness?"}
        if len(evidence) < 20:
            return {"error": "evidence first: what you saw, with numbers or a log line, that "
                             "shows it (a proposal needs something reproducible)"}
        metric = _clean(metric, 40) or "test"
        if metric not in METRICS:
            return {"error": "metric is one of: " + ", ".join(
                f"{k} ({v[0]})" for k, v in METRICS.items())}
        text = f"{problem} {evidence} {gain or ''}"
        mine = _words(problem)
        for p in self.open():
            theirs = _words(p["problem"])
            if mine and theirs and len(mine & theirs) / len(mine | theirs) >= SAME:
                return {"error": f"that's proposal {p['id']} already ({p['state']})", "id": p["id"]}
        if len(self.open()) >= MAX_OPEN:
            return {"error": f"{MAX_OPEN} proposals are open: drop one or wait for one to end"}
        kind = kind_of(text)
        now = self.clock()
        state, reason = {
            "never": ("refused", "it's about what you may never change: the permission system, "
                                 "safety, the off switch, backups, audit or rollback"),
            "his": ("waiting_him", "firmware, physical behaviour, security or spending: a "
                                   "candidate is built only after he approves the idea"),
            "normal": ("queued", "a candidate will be built and tested on his Mac, away from "
                                 "the live you"),
        }[kind]
        cur = self.memory._exec(
            "INSERT INTO proposals (made, updated, problem, evidence, gain, metric, risk, rollback, "
            "kind, state, reason) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (now, now, problem, evidence, _clean(gain, 300) or None, metric,
             _clean(risk, 300) or None, _clean(rollback, 300) or DEFAULT_ROLLBACK, kind, state,
             reason))
        return {"id": cur.lastrowid, "state": state, "why": reason}

    def drop(self, pid, why=None):
        p = self.get(pid)
        if p is None or p["state"] not in ("waiting_him", "queued", "passed"):
            return {"error": f"no proposal {pid} that can be dropped now"}
        return {"id": p["id"], "dropped": bool(self._set(pid, state="dropped",
                                                          reason=_clean(why, 200) or "you dropped it"))}

    def weak_spots(self, now=None):
        """Measurable weaknesses V could look into: thoughts that ended badly, and calls
        its tools kept refusing, each at least WEAK_MIN times in the past WEAK_DAYS days."""
        now = self.clock() if now is None else now
        since = now - WEAK_DAYS * 86400.0
        out = []
        for ended, n in self.memory._all(
                "SELECT ended, count(*) FROM thoughts WHERE ts >= ? AND ended IS NOT NULL AND "
                "(ended LIKE '%error%' OR ended LIKE '%stopped%' OR ended LIKE '%fail%' OR "
                "ended LIKE '%cap%') GROUP BY ended ORDER BY count(*) DESC LIMIT 3", (since,)):
            if n >= WEAK_MIN:
                out.append(f"{n} thoughts ended '{_clean(ended, 60)}'")
        try:
            for tool, n in self.memory._all(
                    "SELECT tool, count(*) FROM audit WHERE ts >= ? AND decision='refused' "
                    "GROUP BY tool ORDER BY count(*) DESC LIMIT 2", (since,)):
                if n >= WEAK_MIN:
                    out.append(f"{tool} was refused {n} times")
        except Exception:                # a memory from before the audit table
            pass
        return out

    # --- his side ---------------------------------------------------------
    def approve(self, pid, by="him"):
        """His yes: to build an idea that waited for him, or to promote a candidate that
        passed. Nothing else moves a proposal past those two points."""
        p = self.get(pid)
        if p is None:
            return {"error": f"no proposal {pid}"}
        if p["state"] == "waiting_him":
            self._set(pid, state="queued", decided_by=by, reason="he approved building it")
            return {"id": p["id"], "queued": True}
        if p["state"] == "passed":
            self._set(pid, state="approved", decided_by=by, reason="he approved promoting it")
            return {"id": p["id"], "approved": True}
        return {"error": f"proposal {pid} is {p['state']}: nothing to approve"}

    def reject(self, pid, why=None, by="him"):
        p = self.get(pid)
        if p is None or p["state"] not in OPEN:
            return {"error": f"no open proposal {pid}"}
        self._set(pid, state="rejected", decided_by=by, reason=_clean(why, 200) or "he said no")
        return {"id": p["id"], "rejected": True}

    # --- the worker's side ------------------------------------------------
    def queue(self):
        """Ready for a candidate (queued), or for promotion (approved)."""
        return self._rows("state IN ('queued','approved') ORDER BY id")

    def claim(self, pid):
        p = self.get(pid)
        if p is None or p["state"] != "queued":
            return None
        return self._set(pid, state="building", reason="a candidate is being built")

    def result(self, pid, state, reason, candidate=None, report=None):
        """The worker's outcome: failed, passed, promoted or rolled_back."""
        if state not in ("failed", "passed", "promoted", "rolled_back", "queued"):
            return {"error": f"not a worker state: {state}"}
        p = self.get(pid)
        if p is None:
            return {"error": f"no proposal {pid}"}
        allowed = {"failed": ("building", "approved"), "passed": ("building",), "queued": ("building",),
                   "promoted": ("approved",), "rolled_back": ("promoted", "approved")}[state]
        if p["state"] not in allowed:
            return {"error": f"proposal {pid} is {p['state']}, not {' or '.join(allowed)}"}
        self._set(pid, state=state, reason=_clean(reason, 400), candidate=candidate or p["candidate"],
                  report=report if report is not None else p["report"])
        return {"id": p["id"], state: True}

    # --- telling V --------------------------------------------------------
    @staticmethod
    def line(p):
        return f"[{p['id']}] {p['problem'][:120]} ({p['metric']}; {p['state']}: {p['reason'] or ''})"

    def words(self, now=None):
        """A line or two for its own time; empty when there's nothing to say."""
        now = self.clock() if now is None else now
        lately = self._rows("state IN ('failed','passed','promoted','rolled_back','refused',"
                            "'rejected') AND updated >= ? ORDER BY updated DESC LIMIT 2",
                            (now - 86400.0,))
        shown = self.open()[:3]
        out = [self.line(p) for p in shown + [p for p in lately if p["id"] not in {q["id"] for q in shown}]]
        spots = self.weak_spots(now)
        if spots:
            out.append("Weak spots you could propose a fix for: " + "; ".join(spots))
        return ("Your improvement proposals: " + " | ".join(out)) if out else ""


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    home = os.path.dirname(os.path.abspath(__file__))
    if "--home" in argv:
        i = argv.index("--home")
        home = argv[i + 1]
        del argv[i:i + 2]
    if "--args-b64" in argv:
        import base64
        i = argv.index("--args-b64")
        argv = [str(a) for a in json.loads(base64.b64decode(argv[i + 1]).decode("utf-8"))]
    what = argv[0] if argv else "list"
    usage = ("usage: improve.py [--home <home>] [--args-b64 <base64 json list>] list | show <id> | approve <id> | reject <id> "
             "[why] | queue | claim <id> | result <id> <json>")
    if what not in ("list", "show", "get", "approve", "reject", "queue", "claim", "result") or (
            what not in ("list", "queue") and len(argv) < 2):
        print(usage)
        return 2
    sys.path.insert(0, home)
    from memory import Memory
    memory = Memory(os.path.join(home, "mind.db"))
    imp = Improve(memory)
    if what == "list":
        out = [Improve.line(p) for p in imp._rows("1=1 ORDER BY id DESC LIMIT 20")]
    elif what == "show":
        out = imp.get(argv[1])
    elif what == "approve":
        out = imp.approve(argv[1])
    elif what == "reject":
        out = imp.reject(argv[1], " ".join(argv[2:]))
    elif what == "queue":
        out = imp.queue()
    elif what == "claim":
        out = imp.claim(argv[1])
    elif what == "get":
        out = imp.get(argv[1])
    else:
        r = json.loads(" ".join(argv[2:]))
        out = imp.result(argv[1], r.get("state"), r.get("reason"), r.get("candidate"), r.get("report"))
    print(json.dumps(out, indent=1, default=str))
    memory.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

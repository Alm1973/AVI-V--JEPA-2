"""Phase 5 live check (5.8): with time on its hands, V picks a safe question, looks into
it as a bounded task, ends with a result or a reason it stopped, looks back once, and
the record shows what it cost; a digest is put together from the records; the same
question is refused afterwards.

The real body (integrated_fake_mic.py with no lines: nobody speaks; silent playback; the
arm on the dry-run backend so COM5 is never opened; bound to 127.0.0.1) and the real
mind with its real model. Before the mind starts, one question is put in its memory
through V's own code. It can be answered with no web search and nothing about anyone.

    python curiosity_live.py         # up to ~12 minutes; stops at MAX_CALLS model calls
What is left behind: the question, its task and any project as rows (ended, not deleted),
a project folder under C:\\AVI\\home\\projects if V made one, and the digest in
avi-remote\\curiosity_digest (not in V's home, so nothing is offered to him).
"""
import json, os, sqlite3, subprocess, sys, time, urllib.request

U = os.environ["USERPROFILE"]
R = os.path.join(U, "avi-remote")
PY = os.path.join(U, "avi", ".venv-yolo", "Scripts", "python.exe")
HOME = r"C:\AVI\home"
API = "http://127.0.0.1:8765"
LIMIT_S = 12 * 60          # after the mind starts
MAX_CALLS = 24             # model calls since the start: the mind is stopped past this
AFTER_S = 90               # after the question closes: time for the look-back thought
# Run 1 (2026-11-13) asked the sum of the first 20 primes: V knew it and answered in one
# thought, so no task or project ran. This one needs computing, and is checked here.
# Run 2 asked how many primes below 10,000 have a prime digit sum (590: right). Run 3
# (Phase 6.1) asked about base-10/base-2 palindromes (19): V left it for the night, and
# its record now refuses it without new evidence (as designed). Run 3b (2026-11-29) asks
# a new one, checked here beforehand.
# No shared "(A live check ...)" suffix any more: it made run 3b's question "the same" as
# run 2's by word overlap (2026-11-30). Why it's asked is in WHY instead.
QUESTION = "How many whole numbers from 1 to 100,000 are divisible by the sum of their own digits?"
EXPECT = "11872"
WHY = "a live check of Phase 5: the task and project paths, with a result you can trust"
NEXT = ("pursue it as a task (`wonder` pursue); in a step, make a small project with code "
        "and a test that checks it on small cases, evaluate it, then report the count")
T0 = time.time()


def say(msg):
    print(f"{time.strftime('%H:%M:%S')} +{time.time() - T0:5.0f}s  {msg}", flush=True)


def get(path, timeout=4):
    with urllib.request.urlopen(API + path, timeout=timeout) as r:
        return json.load(r)


def ps(cmd):
    return subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                          capture_output=True, text=True).stdout.strip()


MIND = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
        "? { $_.CommandLine -like '*C:\\AVI\\home\\mind.py*' } | % { $_.ProcessId }")


def mind_pids():
    return [int(x) for x in ps(MIND).split() if x.isdigit()]


def kill_mind():
    for pid in mind_pids():
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)


def db():
    return sqlite3.connect(os.path.join(HOME, "mind.db"), timeout=10)


def v_code():
    sys.path.insert(0, HOME)
    from memory import Memory
    import curious, digest
    return Memory, curious, digest


def seed():
    """The question, through V's own code (the memory migrates here if it must)."""
    Memory, curious, _ = v_code()
    m = Memory(os.path.join(HOME, "mind.db"))
    say(f"memory version {m.schema_version()}, migrated now: {[(a, b) for a, b, _ in m.migrated]}")
    got = curious.Curious(m).add(QUESTION, why=WHY, next_step=NEXT, usefulness=0.9, steps=3)
    m.put("next_think", time.time() + 3600)       # only its own wakes, not a check-in
    m.put("curious_wakes", None)                  # today's budget starts fresh for the check
    m.put("paused", None)
    m.close()
    return got


def row(cid):
    c = db()
    r = c.execute("SELECT state, task, outcome, ended_why, steps_used, calls_used FROM curiosities "
                  "WHERE id=?", (cid,)).fetchone()
    c.close()
    return r


def calls_since():
    c = db()
    n = c.execute("SELECT count(*), coalesce(sum(steps), 0) FROM thoughts WHERE ts >= ?", (T0,)).fetchone()
    c.close()
    return n


def log_calls(since_line):
    """Tool-call lines the mind logged since the start: at least one per model call, and
    written as they happen, so a long single thought can be stopped mid-way."""
    try:
        lines = open(os.path.join(HOME, "mind.log"), encoding="utf-8", errors="replace").readlines()
    except OSError:
        return 0, 0
    calls = sum(1 for l in lines[since_line:] if l.startswith("[mind ") and " {" in l[:60] and "-> " not in l[:40])
    return calls, len(lines)


def main():
    script = os.path.join(R, "curiosity_lines.txt")
    open(script, "w", encoding="utf-8").close()     # nobody speaks
    kill_mind()
    got = seed()
    say(f"seeded: {got}")
    if not got.get("added"):
        say("FAIL: could not seed the question (asked before? see 'already')")
        return 1
    cid = got["id"]
    env = dict(os.environ, V_TEST_SCRIPT=script, V_TEST_BACKEND="dry-run", V_TEST_BIND="127.0.0.1")
    body = subprocess.Popen([PY, "-u", os.path.join(R, "integrated_fake_mic.py"), "0", "60"],
                            stdout=open(os.path.join(R, "curiosity_body.out"), "w"),
                            stderr=subprocess.STDOUT, env=env, cwd=R,
                            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    say(f"body started, pid {body.pid}")
    stop_file = os.path.join(R, "stopped.json")      # his stop outlives this test
    his_stop = open(stop_file, "rb").read() if os.path.exists(stop_file) else None
    closed_at, last, why_stopped = None, None, "time"
    try:
        up = False
        while time.time() - T0 < 300 and not up:
            try:
                get("/health")
                up = True
            except Exception:
                time.sleep(3)
        if not up:
            say("FAIL: the body's API never answered")
            return 1
        _, log_start = log_calls(0)
        subprocess.run(["schtasks", "/Run", "/TN", "AVI mind"], capture_output=True)
        started = time.time()
        say("mind started")
        while time.time() - started < LIMIT_S:
            r = row(cid)
            if r != last:
                say(f"question: state={r[0]} task={r[1]} steps={r[4]} calls={r[5]} "
                    f"outcome={str(r[2])[:140]!r} ended={r[3]!r}")
                last = r
            if r[0] not in ("open", "pursuing") and closed_at is None:
                closed_at = time.time()
            if closed_at and time.time() - closed_at >= AFTER_S:
                why_stopped = "done"
                break
            n, spent = calls_since()
            spent = max(spent, log_calls(log_start)[0])
            if spent >= MAX_CALLS:
                why_stopped = f"{spent} model calls"
                say(f"stopping: {why_stopped}")
                break
            time.sleep(2)
    finally:
        kill_mind()
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(body.pid)], capture_output=True)
        time.sleep(3)
        if his_stop is not None:
            with open(stop_file, "wb") as f:
                f.write(his_stop)
        say(f"stopped body and mind ({why_stopped}); mind left: {mind_pids()}")
    c = db()
    q = c.execute("SELECT state, task, outcome, ended_why, steps_used, calls_used, tries "
                  "FROM curiosities WHERE id=?", (cid,)).fetchone()
    print("--- question:", q)
    task = c.execute("SELECT id, state, steps, max_steps, calls, checkpoint, result, ended_why "
                     "FROM tasks WHERE id=?", (q[1],)).fetchone() if q[1] else None
    print("--- task:", task)
    projects = c.execute("SELECT id, name, state, evals, passed, evaluation, result FROM projects "
                         "WHERE made >= ?", (T0,)).fetchall()
    print("--- projects:", projects)
    for pid, *_ in projects:
        print("    files:", c.execute("SELECT path, kind, versions, by FROM artifacts WHERE project=?",
                                      (pid,)).fetchall())
    thoughts = c.execute("SELECT ts, trigger, steps, ended FROM thoughts WHERE ts >= ? ORDER BY ts",
                         (T0,)).fetchall()
    print("--- thoughts:", len(thoughts), "model calls:", sum(t[2] for t in thoughts))
    for ts, trigger, steps, ended in thoughts:
        print(f"    {time.strftime('%H:%M:%S', time.localtime(ts))} {trigger} steps={steps} {ended}")
    said = c.execute("SELECT count(*) FROM turns WHERE ts >= ? AND who='you'", (T0,)).fetchone()[0]
    c.close()
    Memory, curious, digest = v_code()
    m = Memory(os.path.join(HOME, "mind.db"))
    again = curious.Curious(m).add(QUESTION, why=WHY)
    print("--- the same question again:", json.dumps(again)[:240])
    print("--- explain:", json.dumps(curious.Curious(m).explain(cid))[:600])
    out = os.path.join(R, "curiosity_digest")
    body_text, short = digest.text(digest.collect(m, T0 - 1, time.time()), "Live check digest")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "digest.md"), "w", encoding="utf-8") as f:
        f.write(body_text)
    print("--- digest:", short)
    print(body_text[:1500])
    # Leave nothing waiting: the check's own rows are ended, not deleted.
    now = time.time()
    if q[0] in ("open", "pursuing"):
        curious.Curious(m).drop(cid, "live check over")
    m._exec("UPDATE tasks SET state='stopped', ended_why='live check over', updated=? "
            "WHERE id=? AND state IN ('active','paused')", (now, q[1] or -1))
    m._exec("UPDATE projects SET state='stopped', ended_why='live check over', closed_at=? "
            "WHERE made >= ? AND state='active'", (now, T0))
    # Run 2 saw V keep the result to tell him: a test's result isn't news for him.
    print("--- closed saved lines:", m._exec(
        "UPDATE deferred SET state='dropped', closed_at=?, outcome='live check over' WHERE ts >= ? "
        "AND state='waiting' AND (text LIKE ? OR text LIKE ?)", (now, T0, f"%{EXPECT}%",
        f"%{EXPECT[:-3]},{EXPECT[-3:]}%")).rowcount)
    m.close()
    kinds = [t[1] for t in thoughts]
    checks = {
        "a curious wake came with nobody talking": any("curious" in k for k in kinds),
        "it chose to pursue the question (a bounded task)": bool(q[1]) and q[6] >= 1,
        "a step of it ran": bool(task and task[2] >= 1),
        "it ended with a result or a reason": q[0] in ("answered", "unanswered", "stopped")
                                               and bool(q[2] or q[3]),
        # A question it closed itself (`wonder` done) needs no look-back; one whose task
        # ended does. Either way, never more than one.
        "it looked back at most once": sum("question_closed" in k for k in kinds) <= 1,
        "what it cost is recorded": (q[5] or 0) > 0,
        "the same question is refused after": not again.get("added"),
        "under the call budget": sum(t[2] for t in thoughts) <= MAX_CALLS + 12,
        "it said nothing aloud to nobody": said == 0,
        "it made a project and ran its test": any(p[3] >= 1 for p in projects),
        f"its answer is right ({EXPECT})": EXPECT in str(q[2] or "").replace(",", ""),
        "it said how it checked it": "[checked:" in str(q[2] or ""),
    }
    print("--- checks")
    for name, ok in checks.items():
        print(f"    {'PASS' if ok else 'FAIL'}  {name}")
    print("--- mind.log")
    stamp = time.strftime("%m-%d %H:%M", time.localtime(T0))
    keep = False
    for line in open(os.path.join(HOME, "mind.log"), encoding="utf-8", errors="replace"):
        keep = keep or line[6:17] >= stamp and line.startswith("[mind ")
        if keep and any(w in line for w in ("wonder", "question", "task", "project", "Traceback",
                                            "Error", "thought stopped", "migrat")):
            print(line.rstrip()[:240])
    print("DONE")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())

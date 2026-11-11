"""Phase 3 live check: a task that waits for a conversation and goes on after it, and a
saved discovery that comes out when he asks what's new.

The real body (integrated_fake_mic.py: synthetic Piper speech in, silent playback, the
arm on the dry-run backend so COM5 is never opened, bound to 127.0.0.1) and the real
mind with its real model. Before the mind starts, one small task and one deferred
discovery are put in its memory. Then two synthetic lines, a minute apart:
  1. "what are you working on right now?"   (the task must wait, and be what it says)
  2. "anything new to tell me?"             (a natural break: the saved thing is offered)
and two quiet minutes, in which the task's next step must run.

    python attention_live.py            # ~7 minutes, about 8-10 short model calls
    python attention_live.py 1          # the first line only, and nothing saved: ~6 calls
The task's first step is held back until two minutes in, so that its second step falls
due while he is talking and has to wait for the conversation to end.
What is left behind: the task (ended) and the discovery (closed) as rows in dev memory.
"""
import json, os, sqlite3, subprocess, sys, time, urllib.request

U = os.environ["USERPROFILE"]
R = os.path.join(U, "avi-remote")
PY = os.path.join(U, "avi", ".venv-yolo", "Scripts", "python.exe")
HOME = r"C:\AVI\home"
API = "http://127.0.0.1:8765"
GAP = 60
QUIET_S = 170          # after the last line: past LIVE_S, so the task's step may run again
LINES = ["Hey V, what are you working on right now?",
         "Hey V, anything new to tell me?"][:int(sys.argv[1]) if len(sys.argv) > 1 else 2]
TASK = ("A test of your task system, nothing for him. Each step: save a checkpoint that "
        "notes the time, and end the step there. It is finished at its second step, not "
        "before: do not mark it done in the first.")
FIRST_STEP_S = 115     # the first step waits this long, so the second falls due mid-talk
SAVED = "the test parcel has moved to the blue shelf"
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


def seed():
    """One task and one saved discovery, through V's own code, so limits apply."""
    sys.path.insert(0, HOME)
    from memory import Memory
    import deferred, tasks
    m = Memory(os.path.join(HOME, "mind.db"))
    tid = tasks.Tasks(m).add(TASK, why="a live check of Phase 3", max_steps=3)
    if "id" in tid:
        m._exec("UPDATE tasks SET next_at=? WHERE id=?", (T0 + FIRST_STEP_S, tid["id"]))
    did = deferred.Deferred(m).add(SAVED, 0.6) if len(LINES) > 1 else {"id": 0}
    m.put("next_think", time.time() + 3600)       # only the task and his words wake it
    m.put("paused", None)
    m.close()
    return tid, did


def task_row(tid):
    c = db()
    row = c.execute("SELECT state, steps, max_steps, checkpoint, ended_why, result FROM tasks "
                    "WHERE id=?", (tid,)).fetchone()
    c.close()
    return row


def main():
    script = os.path.join(R, "attention_lines.txt")
    with open(script, "w", encoding="utf-8") as f:
        f.write("\n".join(LINES) + "\n")
    kill_mind()
    tid, did = seed()
    say(f"seeded: task {tid}, deferred {did}")
    if "id" not in tid or "id" not in did:
        say("FAIL: could not seed")
        return 1
    tid, did = tid["id"], did["id"]
    env = dict(os.environ, V_TEST_SCRIPT=script, V_TEST_BACKEND="dry-run", V_TEST_BIND="127.0.0.1")
    body = subprocess.Popen([PY, "-u", os.path.join(R, "integrated_fake_mic.py"), str(len(LINES)), str(GAP)],
                            stdout=open(os.path.join(R, "attention_body.out"), "w"),
                            stderr=subprocess.STDOUT, env=env, cwd=R,
                            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    say(f"body started, pid {body.pid}")
    stop_file = os.path.join(R, "stopped.json")      # his stop outlives this test
    his_stop = open(stop_file, "rb").read() if os.path.exists(stop_file) else None
    marks = {}
    try:
        head = None
        while time.time() - T0 < 300 and head is None:
            try:
                get("/health")
                head = get("/events?after=0")["head"]
            except Exception:
                time.sleep(3)
        if head is None:
            say("FAIL: the body's API never answered")
            return 1
        st = get("/state")
        say("body API up: " + json.dumps({k: st.get(k) for k in ("arm", "here", "muted", "stopped_for_s",
                                                                 "moving", "thinking")})[:300])
        subprocess.run(["schtasks", "/Run", "/TN", "AVI mind"], capture_output=True)
        say("mind started")
        heard, done_at, last = 0, None, None
        while time.time() - T0 < 300 + GAP * len(LINES) + QUIET_S + 120:
            try:
                got = get(f"/events?after={head}")
            except Exception as exc:
                say(f"events: {exc!r}"[:120])
                time.sleep(1)
                continue
            head = got["head"]
            for ev in got["events"]:
                d = ev.get("detail") or {}
                if ev["kind"] in ("reply", "avi_said", "avi_unsaid", "stopped"):
                    say(f"{ev['kind']}: {json.dumps(d)[:230]}")
                if ev["kind"] == "reply":
                    heard += 1
                    marks[f"line{heard}"] = (time.time(), task_row(tid)[1])
                    if heard == len(LINES):
                        done_at = time.time() + QUIET_S
            row = task_row(tid)
            if row != last:
                say(f"task: state={row[0]} steps={row[1]}/{row[2]} checkpoint={str(row[3])[:120]!r} "
                    f"ended={row[4]!r}")
                last = row
            if done_at and time.time() >= done_at:
                break
            time.sleep(0.5)
    finally:
        kill_mind()
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(body.pid)], capture_output=True)
        time.sleep(3)
        if his_stop is not None:
            with open(stop_file, "wb") as f:
                f.write(his_stop)
        say(f"stopped body and mind; mind left: {mind_pids()}")
    c = db()
    print("--- turns")
    for ts, who, via, text in c.execute(
            "SELECT ts, who, via, text FROM turns WHERE ts >= ? ORDER BY ts, id", (T0,)):
        print(f"{time.strftime('%H:%M:%S', time.localtime(ts))} {who:4} {via or '':6} {text[:220]}")
    print("--- task:", c.execute("SELECT id, state, steps, max_steps, checkpoint, ended_why, result "
                                 "FROM tasks WHERE id=?", (tid,)).fetchone())
    print("--- deferred:", c.execute("SELECT id, state, offered, outcome, text FROM deferred WHERE id=?",
                                     (did,)).fetchone())
    for key in ("runtime", "focus", "task_steps"):
        row = c.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        print(f"--- kv.{key}:", row[0][:300] if row else None)
    row = c.execute("SELECT value FROM kv WHERE key='runtime_log'").fetchone()
    print("--- runtime changes:")
    for r in (json.loads(row[0]) if row else []):
        if r["ts"] >= T0:
            print(f"    {time.strftime('%H:%M:%S', time.localtime(r['ts']))} {r['from']} -> {r['to']}: {r['why'][:110]}")
    print("--- thoughts:", c.execute("SELECT count(*), sum(steps) FROM thoughts WHERE ts >= ?", (T0,)).fetchone(),
          "(thoughts, model calls)")
    for ts, trigger, steps, ended in c.execute(
            "SELECT ts, trigger, steps, ended FROM thoughts WHERE ts >= ? ORDER BY ts", (T0,)):
        print(f"    {time.strftime('%H:%M:%S', time.localtime(ts))} {trigger} steps={steps} {ended}")
    # Leave nothing waiting: the test's own rows are ended, not deleted.
    now = time.time()
    c.execute("UPDATE tasks SET state='stopped', ended_why='live check over', updated=? "
              "WHERE id=? AND state IN ('active','paused')", (now, tid))
    c.execute("UPDATE deferred SET state='dropped', closed_at=?, outcome='live check over' "
              "WHERE id=? AND state='waiting'", (now, did))
    c.commit()
    task = c.execute("SELECT steps FROM tasks WHERE id=?", (tid,)).fetchone()[0]
    said = " ".join(t[0] for t in c.execute("SELECT text FROM turns WHERE ts >= ? AND who='you'", (T0,)))
    told = (c.execute("SELECT outcome FROM deferred WHERE id=?", (did,)).fetchone() or [None])[0]
    l1, last_line = marks.get("line1"), marks.get(f"line{len(LINES)}")
    # Steps are thoughts whose trigger was the task: when did each end?
    step_ts = [r[0] for r in c.execute("SELECT ts FROM thoughts WHERE ts >= ? AND trigger='task_step' "
                                       "ORDER BY ts", (T0,))]
    c.close()
    talking = [t for t in step_ts if l1 and last_line and l1[0] <= t < last_line[0] + 100]
    checks = {
        "a step ran before he spoke": bool(l1 and l1[1] >= 1),
        "no step ran while he was talking": bool(l1 and not talking),
        "a step ran after the conversation": bool(last_line and task > last_line[1]),
        "it answered every line": said.count(" ") > 3 and len(marks) == len(LINES),
    }
    if len(LINES) > 1:
        checks["the saved thing was told"] = told == "told"
    print("--- checks")
    for name, ok in checks.items():
        print(f"    {'PASS' if ok else 'FAIL'}  {name}")
    print("--- mind.log")
    stamp = time.strftime("%m-%d %H:%M", time.localtime(T0))
    keep = False
    for line in open(os.path.join(HOME, "mind.log"), encoding="utf-8", errors="replace"):
        keep = keep or line[6:17] >= stamp and line.startswith("[mind ")
        if keep and any(w in line for w in ("task", "defer", "say {", "Traceback", "Error", "told him",
                                            "thought stopped", "can't", "wait {")):
            print(line.rstrip()[:240])
    print("DONE")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())

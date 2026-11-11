"""Phase 2 live check: a real conversation that survives the mind being killed mid-thought.

The real body (integrated_fake_mic.py: synthetic Piper speech in, silent playback, the
arm on the dry-run backend so COM5 is never opened) and the real mind with its real
model. Four lines; the mind is killed as it starts thinking about the third, which asks
for something said before the kill, and is started again ten seconds later.

    python continuity_live.py            # ~9 minutes, about 6-10 model calls
Output: one line per event, then the conversation as the mind's memory holds it.
"""
import json, os, sqlite3, subprocess, sys, time, urllib.request

U = os.environ["USERPROFILE"]
R = os.path.join(U, "avi-remote")
PY = os.path.join(U, "avi", ".venv-yolo", "Scripts", "python.exe")
HOME = r"C:\AVI\home"
API = "http://127.0.0.1:8765"
GAP = 60
LINES = ["Hey V, this is a memory test. The code word is purple forty one.",
         "Hey V, one more thing to remember. The test parcel is in the green drawer.",
         "Hey V, what was the code word I gave you?",
         "Hey V, and where did I say the test parcel is?"]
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


def start_mind():
    subprocess.run(["schtasks", "/Run", "/TN", "AVI mind"], capture_output=True)


def main():
    script = os.path.join(R, "continuity_lines.txt")
    with open(script, "w", encoding="utf-8") as f:
        f.write("\n".join(LINES) + "\n")
    env = dict(os.environ, V_TEST_SCRIPT=script, V_TEST_BACKEND="dry-run", V_TEST_BIND="127.0.0.1")
    body = subprocess.Popen([PY, "-u", os.path.join(R, "integrated_fake_mic.py"), str(len(LINES)), str(GAP)],
                            stdout=open(os.path.join(R, "continuity_body.out"), "w"),
                            stderr=subprocess.STDOUT, env=env, cwd=R,
                            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    say(f"body started, pid {body.pid}")
    stop_file = os.path.join(R, "stopped.json")      # his stop outlives this test
    his_stop = open(stop_file, "rb").read() if os.path.exists(stop_file) else None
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
        say("body API up; state keys: " + ", ".join(sorted(st))[:300])
        kill_mind()
        start_mind()
        say("mind started")
        heard, killed_at, restarted, done_at, pid = 0, None, False, None, None
        while time.time() - T0 < 150 + GAP * len(LINES) + 240:
            if pid is None and not killed_at:
                got = mind_pids()
                if got:
                    pid = got
                    say(f"mind pid {pid}")
            try:
                got = get(f"/events?after={head}")
            except Exception as exc:
                say(f"events: {exc!r}"[:120])
                time.sleep(1)
                continue
            head = got["head"]
            for ev in got["events"]:
                d = ev.get("detail") or {}
                if ev["kind"] in ("reply", "avi_said", "stopped", "mind", "note"):
                    say(f"{ev['kind']}: {json.dumps(d)[:230]}")
                if ev["kind"] == "reply":
                    heard += 1
                    if heard == 3 and not killed_at:
                        time.sleep(0.8)              # it has read the line and begun to think
                        kill_mind()
                        killed_at = time.time()
                        say(f"KILLED the mind {pid} 0.8 s after it heard line 3")
                    if heard == 4:
                        done_at = time.time() + 50
            if killed_at and not restarted and time.time() - killed_at >= 10:
                say(f"mind processes while down: {mind_pids()}")
                start_mind()
                restarted = True
                say("mind STARTED again")
            if done_at and time.time() >= done_at:
                break
            time.sleep(0.2)
        try:
            st = get("/state")
            say("state at the end: " + json.dumps({k: st[k] for k in st if k in
                ("link", "arm", "backend", "here", "estop", "stopped")})[:300])
        except Exception as exc:
            say(f"state: {exc!r}"[:120])
    finally:
        kill_mind()
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(body.pid)], capture_output=True)
        time.sleep(3)
        if his_stop is not None:
            with open(stop_file, "wb") as f:
                f.write(his_stop)
        say(f"stopped body and mind; mind left: {mind_pids()}")
    db = sqlite3.connect(os.path.join(HOME, "mind.db"), timeout=10)
    print("--- turns as the mind's memory holds them")
    for ts, convo, who, via, text in db.execute(
            "SELECT ts, convo, who, via, text FROM turns WHERE ts >= ? ORDER BY ts, id", (T0,)):
        print(f"{time.strftime('%H:%M:%S', time.localtime(ts))} convo={convo} {who:4} {via or '':6} {text[:220]}")
    row = db.execute("SELECT value FROM kv WHERE key='identity'").fetchone()
    print("--- kv.identity:", (row[0][:900] if row else "ABSENT"))
    print("--- identity_log:", db.execute("SELECT * FROM identity_log ORDER BY 1 DESC LIMIT 5").fetchall())
    print("--- mind.log")
    stamp = time.strftime("%m-%d %H:%M", time.localtime(T0))
    keep = False
    for line in open(os.path.join(HOME, "mind.log"), encoding="utf-8", errors="replace"):
        keep = keep or line[6:17] >= stamp and line.startswith("[mind ")
        if keep and any(w in line for w in ("picking up", "say {", "Traceback", "Error", "started", "awake",
                                            "identity", "took", "can't reach", "restart")):
            print(line.rstrip()[:260])
    print("DONE")
    return 0


if __name__ == "__main__":
    sys.exit(main())

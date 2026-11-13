"""Phase 4 live check: the camera record and the glance on the real body, and the
mind's observation record on a COPY of its memory. Nothing moves, and no model in the
cloud is called: the mind is not started.

The body is the rig (integrated_fake_mic.py): synthetic mic, silent playback, the arm
on the dry-run backend so COM5 is never opened, bound to 127.0.0.1. It is stopped
before the rig's first synthetic line would be spoken (150 s after the mic opens).

THE CAMERA IS REAL. No frame is stored or leaves the body. This prints states,
timings and counts; what the detector named is printed as #1, #2, ... so the room's
contents stay out of the output.

    python sight_live.py        # about 2.5 minutes
Checks:
  1. the body starts with the new code and /state carries "sight";
  2. with the camera running, sight stays ok (a lit, still room is not "frozen"),
     the frame age stays small and no camera_lost is published;
  3. the glance publishes "scene" events (V_GLANCE_S=20 here) with the picture's time;
  4. `observe` through the body's tool door returns one look, taken just now;
  5. a copy of the real memory migrates to this code's version with its rows intact,
     and the scenes above, fed to the record, give maybes first and beliefs only
     after a second look.
The real mind.db is only read (a copy is taken through SQLite's backup).
"""
import json, os, sqlite3, subprocess, sys, time, urllib.request

U = os.environ["USERPROFILE"]
R = os.path.join(U, "avi-remote")
PY = os.path.join(U, "avi", ".venv-yolo", "Scripts", "python.exe")
HOME = r"C:\AVI\home"
API = "http://127.0.0.1:8765"
WATCH_S = 105          # after the API answers; the rig's first line comes at +150 s
T0 = time.time()


def say(msg):
    print(f"{time.strftime('%H:%M:%S')} +{time.time() - T0:5.0f}s  {msg}", flush=True)


def get(path, timeout=4):
    with urllib.request.urlopen(API + path, timeout=timeout) as r:
        return json.load(r)


def post(path, body, timeout=30):
    req = urllib.request.Request(API + path, json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def ps(cmd):
    return subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                          capture_output=True, text=True).stdout.strip()


MIND = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
        "? { $_.CommandLine -like '*C:\\AVI\\home\\mind.py*' } | % { $_.ProcessId }")


def mind_pids():
    return [int(x) for x in ps(MIND).split() if x.isdigit()]


def body_run():
    """Returns (checks, scenes)."""
    script = os.path.join(R, "sight_lines.txt")
    with open(script, "w", encoding="utf-8") as f:
        f.write("testing, one two three\n")          # never reached; not addressed to V
    env = dict(os.environ, V_TEST_SCRIPT=script, V_TEST_BACKEND="dry-run",
               V_TEST_BIND="127.0.0.1", V_GLANCE_S="20")
    body = subprocess.Popen([PY, "-u", os.path.join(R, "integrated_fake_mic.py"), "1", "9999"],
                            stdout=open(os.path.join(R, "sight_body.out"), "w"),
                            stderr=subprocess.STDOUT, env=env, cwd=R,
                            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    say(f"body started, pid {body.pid}")
    stop_file = os.path.join(R, "stopped.json")      # his stop outlives this test
    his_stop = open(stop_file, "rb").read() if os.path.exists(stop_file) else None
    checks, scenes, states, ages, lost, looked = {}, [], [], [], [], None
    try:
        head = None
        while time.time() - T0 < 240 and head is None:
            if body.poll() is not None:
                say(f"FAIL: the body exited with {body.returncode}")
                return {"1 body starts": False}, []
            try:
                get("/health")
                head = get("/events?after=0")["head"]
            except Exception:
                time.sleep(3)
        if head is None:
            say("FAIL: the body's API never answered")
            return {"1 body starts": False}, []
        up = time.time()
        st = get("/state")
        say("body API up; arm=" + str(st.get("arm")) + " sight=" + json.dumps(st.get("sight")))
        checks["1 body starts and /state has sight"] = isinstance(st.get("sight"), dict)
        while time.time() - up < WATCH_S:
            time.sleep(5)
            try:
                st = get("/state")
                got = get(f"/events?after={head}")
            except Exception as exc:
                say(f"poll: {exc!r}"[:120])
                continue
            head = got["head"]
            sight = st.get("sight") or {}
            states.append(sight.get("state"))
            if sight.get("frame_age_s") is not None:
                ages.append(sight["frame_age_s"])
            for ev in got["events"]:
                if ev["kind"] == "scene":
                    scenes.append(ev)
                    d = ev["detail"]
                    say(f"scene: view={d.get('view')} seen={len(d.get('seen') or [])} dark={d.get('dark')} "
                        f"light={d.get('light')} picture {ev['ts'] - d['at']:.2f}s before it was published")
                elif ev["kind"] in ("camera_lost", "camera_back"):
                    lost.append(ev["kind"])
                    say(f"{ev['kind']}: {json.dumps(ev.get('detail'))[:200]}")
            if looked is None and time.time() - up > 50:
                t = time.time()
                looked = post("/tool", {"name": "observe", "args": {}})
                d = looked.get("data") or {}
                say(f"observe: ok={looked.get('ok')} error={looked.get('error')} seen={len(d.get('seen') or [])} "
                    f"took {time.time() - t:.2f}s, picture {time.time() - d.get('at', 0):.2f}s old on return")
        say(f"sight states: {sorted(set(states))}, last fps {sight.get('fps')}, frames {sight.get('frames')}, "
            f"opens {sight.get('opens')}, repeats now {sight.get('repeats')}, "
            f"frame age max {max(ages) if ages else None}s")
        running = [s for s in states if s != "starting"]
        if running and set(running) == {"missing"}:
            # The camera is not connected. The happy path can't be checked; that this
            # is noticed and said can.
            checks["2 (camera absent) reported missing, lost said once, glance and observe refuse"] = (
                lost == ["camera_lost"] and not scenes and bool(looked) and looked.get("ok") is False
                and "new pictures" in str(looked.get("error")))
            for name in ("2 sight stays ok, never frozen or lost", "2 frame age stays under 1 s",
                         "3 the glance publishes timed scenes", "4 observe returns one look taken just now"):
                checks[name] = None
            return checks, scenes
        checks["2 sight stays ok, never frozen or lost"] = bool(running) and set(running) == {"ok"} and not lost
        checks["2 frame age stays under 1 s"] = bool(ages) and max(ages) < 1.0
        timed = [s for s in scenes if 0 <= s["ts"] - s["detail"]["at"] < 3.0 and s["detail"].get("view")]
        checks["3 the glance publishes timed scenes"] = len(scenes) >= 3 and len(timed) == len(scenes)
        checks["4 observe returns one look taken just now"] = bool(
            looked and looked.get("ok") and abs(time.time() - looked["data"]["at"]) < WATCH_S)
    finally:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(body.pid)], capture_output=True)
        time.sleep(3)
        if his_stop is not None:
            with open(stop_file, "wb") as f:
                f.write(his_stop)
        say(f"body stopped; mind processes: {mind_pids()}")
    return checks, scenes


def record_run(scenes):
    """The mind's code on a copy of its memory: migrate, then file the real scenes."""
    checks = {}
    src, copy = os.path.join(HOME, "mind.db"), os.path.join(R, "sight_check.db")
    for f in (copy, copy + "-wal", copy + "-shm", copy + ".pre-v6"):
        if os.path.exists(f):
            os.remove(f)
    a = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=10)
    b = sqlite3.connect(copy)
    a.backup(b)
    tables = [r[0] for r in a.execute("SELECT name FROM sqlite_master WHERE type='table' "
                                      "AND name NOT LIKE 'sqlite_%'")]
    before = {t: a.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in tables}
    row = a.execute("SELECT value FROM kv WHERE key='schema_version'").fetchone()
    a.close()
    b.close()
    say(f"copied the memory (version {row[0] if row else 1}, {sum(before.values())} rows in {len(tables)} tables)")
    sys.path.insert(0, HOME)
    from memory import Memory, SCHEMA_VERSION
    import observed
    m = Memory(copy)
    after = {t: m.db.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in tables if t != "kv"}
    ok = m.db.execute("PRAGMA integrity_check").fetchone()[0]
    say(f"migrated the copy: steps {[(x, y) for x, y, _ in m.migrated]}, now version {m.schema_version()}, "
        f"integrity {ok}")
    checks["5 the copy migrates with its rows intact"] = (
        m.schema_version() == SCHEMA_VERSION and ok == "ok"
        and after == {t: n for t, n in before.items() if t != "kv"})
    clock = [time.time()]
    o = observed.Observed(m, clock=lambda: clock[0])
    names, maybes_first, confirmed = {}, None, 0
    for i, ev in enumerate(scenes):
        d = ev["detail"]
        clock[0] = ev["ts"]
        out = o.scene(d, ev["ts"])
        confirmed += len(out["confirmed"])
        if i == 0:
            maybes_first = (len([c for c in o.changes(ev["ts"]) if c["state"] == "maybe"]),
                            len(o.beliefs()))
    for b_ in o.beliefs():
        names.setdefault(b_["subject"], f"#{len(names) + 1}")
    say(f"after the first look: {maybes_first[0] if maybes_first else None} maybes, "
        f"{maybes_first[1] if maybes_first else None} beliefs")
    say(f"after {len(scenes)} looks: beliefs " + ", ".join(
        f"{names[x['subject']]} at the {x['value']} ({x['looks']} looks, {x['confidence']:.2f})"
        for x in o.beliefs()) + f"; reported as changes: {confirmed}")
    rows = m._all("SELECT state, baseline, count(*) FROM env_changes GROUP BY state, baseline")
    say(f"changes by (state, first-sight-of-the-room, n): {rows}; observations kept: "
        f"{m._all('SELECT count(*) FROM observations')[0][0]}")
    checks["5 one look gives maybes and no belief; beliefs come with the second"] = bool(
        maybes_first and maybes_first[1] == 0 and (maybes_first[0] > 0) == bool(o.beliefs() or maybes_first[0])
        and all(x["looks"] >= 2 for x in o.beliefs()))
    m.close()
    for f in (copy, copy + "-wal", copy + "-shm", copy + ".pre-v6"):
        if os.path.exists(f):
            os.remove(f)
    return checks


def main():
    if mind_pids():
        say("FAIL: a mind is running; this check is for V switched off")
        return 1
    checks, scenes = ({}, []) if sys.argv[1:] == ["record"] else body_run()
    if not scenes:
        # No real looks (the camera is absent, or only the record was asked for): the
        # record is still checked on a copy of the real memory, with made-up looks.
        say("no real scenes: filing four synthetic looks instead")
        now = time.time()
        a = {"label": "thing a", "where": "centre", "x": 0.5, "y": 0.5, "conf": 0.8}
        b = {"label": "thing b", "where": "left", "x": 0.2, "y": 0.5, "conf": 0.6}
        scenes = [{"ts": now - 360 + 120 * i, "detail": {"at": now - 360 + 120 * i, "view": "seat",
                                                         "seen": [a] + ([b] if i >= 2 else []),
                                                         "dark": False}} for i in range(4)]
    checks.update(record_run(scenes))
    print("--- checks")
    for name, ok in checks.items():
        print(f"{'NOT RUN' if ok is None else 'PASS' if ok else 'FAIL'}  {name}")
    ran = [ok for ok in checks.values() if ok is not None]
    good = bool(ran) and all(ran)
    print("RESULT:", ("PASS" if len(ran) == len(checks) else "PARTIAL") if good else "FAIL",
          f"({sum(ran)} passed, {len(checks) - len(ran)} not run, {len(ran) - sum(ran)} failed)")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""The Mac's side of V editing itself: takes the code changes Shaurya asked V for out
loud, has Claude make each one in a scratch copy of the repo, tests it, keeps it,
deploys it to V, and tells V how it went (avi_bot/code_requests.py).

    python3 scripts/claude_worker.py           # keep watching, one change at a time
    python3 scripts/claude_worker.py --once    # one look, then stop

Runs on the Mac, with the Mac on and Claude Code signed in. Claude edits only the scratch
copy; this script decides what's kept. A change is thrown away when the tests fail or it
touches what V must never change: his off switch, the arm's limits, the firmware, the goal.
Nothing is pushed to GitHub.
"""
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"
POLL_S = 20.0
CLAUDE_TIMEOUT_S = 30 * 60
TOOLS = ["Read", "Edit", "Write", "Grep", "Glob", "Bash(./scripts/test.sh:*)",
         "Bash(git diff:*)", "Bash(git status:*)", "Bash(git log:*)"]
# What V must never change, even when he asks: these stay his and the body's.
PROTECTED_PATHS = ("firmware/", "config/joints.toml", "scripts/remote/", "assistant/watchdog.py",
                   "avi_bot/code_requests.py", "scripts/claude_worker.py")
PROTECTED_WORDS = re.compile(r"def halt|kill_jobs|kill_mind|STOP_WORDS|def is_stop|STOP_HOLD_S|"
                             r"soft_limits|speed_cap|engine\.hold|GOAL|PAID\b|:free")

PROMPT = """You are changing the code of V, a desk robot, because its owner Shaurya asked
for it out loud. V passed his request on. You're in a scratch copy of V's repository; read
CLAUDE.md and docs/REDESIGN.md first for how it's built.

His request: {request}
His exact words, as the robot's ear heard them: {words}

Do what he asked, as well as it can be done, then run ./scripts/test.sh and make every test
pass (add tests for what you change). If it's a bug hunt, find the real cause in the code
and logs you can read here, and fix it.

Never change: the stop word, open palm and dashboard stop (his off switch), the arm's joint
limits and speed cap, the firmware, the goal, the watchdog, model choices and spending, or
this request system. If his request would need any of those, change nothing and say so.
Don't commit, push or deploy: that's done for you after you finish.

End your reply with one line that starts with SUMMARY: and says in one or two plain
sentences what you changed, or why you changed nothing. V will say it to him out loud."""


def ps(code, timeout=60):
    enc = subprocess.run(["iconv", "-t", "UTF-16LE"], input=("$ProgressPreference='SilentlyContinue'; "
                         + code).encode(), capture_output=True).stdout
    import base64
    b64 = base64.b64encode(enc).decode()
    host = subprocess.run(["bash", "-c", "source ./common.sh && echo $MSI_HOST"], cwd=SCRIPTS,
                          capture_output=True, text=True).stdout.strip()
    out = subprocess.run(["ssh", "-o", "ConnectTimeout=12", "-o", "BatchMode=yes", host,
                          f"powershell -NoProfile -NonInteractive -OutputFormat Text "
                          f"-EncodedCommand {b64}"], capture_output=True, text=True,
                         timeout=timeout)
    return out.stdout


def body(method, path, data=None):
    """The body API on the MSI, reached through SSH: it only listens on 127.0.0.1 there."""
    payload = json.dumps(data or {}).replace("'", "''")
    if method == "GET":
        code = f"Invoke-RestMethod http://127.0.0.1:8765{path} | ConvertTo-Json -Depth 6 -Compress"
    else:
        code = (f"Invoke-RestMethod -Method Post -ContentType 'application/json' "
                f"-Body '{payload}' http://127.0.0.1:8765{path} | ConvertTo-Json -Depth 6 -Compress")
    text = ps(code).strip()
    return json.loads(text) if text.startswith(("{", "[")) else {}


def run(cmd, cwd, timeout=600):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)


def guarded(diff, files):
    """Why this change can't be kept, or None."""
    for f in files:
        if f.startswith(PROTECTED_PATHS):
            return f"it touched {f}, which V may not change"
    changed = [l for l in diff.splitlines() if l[:1] in "+-" and not l.startswith(("+++", "---"))]
    hit = next((l for l in changed if PROTECTED_WORDS.search(l)), None)
    return f"it touched protected code ({hit.strip()[:80]})" if hit else None


def do(req):
    rid = req["id"]
    wt = REPO.parent / f"avi-wt-{rid}"
    branch = f"claude/{rid}"
    shutil.rmtree(wt, ignore_errors=True)
    run(["git", "worktree", "prune"], REPO)
    got = run(["git", "worktree", "add", "-q", "-b", branch, str(wt), "HEAD"], REPO)
    if got.returncode:
        return False, f"couldn't make a scratch copy: {got.stderr.strip()[:200]}"
    try:
        for name in (".venv",):
            if (REPO / name).exists() and not (wt / name).exists():
                (wt / name).symlink_to(REPO / name)
        if (SCRIPTS / "local.env").exists():
            shutil.copy(SCRIPTS / "local.env", wt / "scripts" / "local.env")
        prompt = PROMPT.format(request=req["request"], words=" / ".join(req.get("his_words") or []))
        print(f"[{rid}] Claude is working on: {req['request'][:120]}", flush=True)
        try:
            out = run(["claude", "-p", prompt, "--allowedTools", *TOOLS], wt,
                      timeout=CLAUDE_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return False, "Claude ran out of time on it, so nothing changed."
        said = out.stdout.strip()
        m = re.findall(r"SUMMARY:\s*(.+)", said)
        summary = m[-1].strip() if m else (said[-300:] or "Claude didn't say what it did.")
        run(["git", "add", "-A"], wt)
        run(["git", "reset", "-q", "--", ".venv", "scripts/local.env"], wt)
        files = run(["git", "diff", "--cached", "--name-only"], wt).stdout.split()
        if not files:
            return True, summary
        why = guarded(run(["git", "diff", "--cached"], wt).stdout, files)
        if why:
            return False, f"I didn't keep the change: {why}."
        tests = run(["./scripts/test.sh"], wt, timeout=900)
        result = tests.stdout + tests.stderr
        if not re.search(r"^OK", result, re.M) or re.search(r"^FAILED", result, re.M):
            return False, "Claude made a change, but the tests failed, so I didn't keep it."
        msg = f"{summary[:200]}\n\nAsked for out loud through V: {req['request'][:300]}"
        if run(["git", "commit", "-q", "-m", msg], wt).returncode:
            return False, "couldn't save the change."
        merged = run(["git", "merge", "--no-edit", "-q", branch], REPO)
        if merged.returncode:
            run(["git", "merge", "--abort"], REPO)
            return False, "the change clashed with newer work, so it wasn't put in."
        if not deploy(files):
            return True, (f"{summary} It's saved, but I couldn't copy it onto V whole, so V "
                          "is still running the old version until the next copy.")
        return True, summary
    finally:
        run(["git", "worktree", "remove", "--force", str(wt)], REPO)
        run(["git", "branch", "-D", branch], REPO)


SYNCED = re.compile(r"\b0 wrong size, 0 missing\b")
SYNC_TRIES = 3


def synced(run=run):
    """Copy the code to V and check every file arrived whole. One copy cut short by a
    dropped connection left an empty file on the MSI, the body restarted on it, and V
    was deaf for seven hours (2026-11-06)."""
    for _ in range(SYNC_TRIES):
        try:
            out = run(["./sync.sh"], SCRIPTS, timeout=600)
        except subprocess.TimeoutExpired:
            continue
        if SYNCED.search(out.stdout + out.stderr):
            return True
    return False


def deploy(files, run=run):
    """Restarts nothing unless every file got there."""
    if not synced(run):
        return False
    if any(f.startswith("avi_home/") for f in files):
        run(["./mind.sh", "push"], SCRIPTS, timeout=600)
    if any(f.startswith(("avi_bot/", "assistant/", "config/")) for f in files):
        run(["./dashboard.sh", "restart"], SCRIPTS, timeout=600)
    return True


def once():
    try:
        waiting = body("GET", "/code_requests").get("waiting") or []
    except Exception as exc:
        print(f"can't reach V: {exc!r}", flush=True)
        return
    for req in waiting:
        if not (body("POST", "/code_claim", {"id": req["id"]}) or {}).get("claimed"):
            continue
        try:
            ok, summary = do(req)
        except Exception as exc:
            ok, summary = False, f"something went wrong on the Mac: {exc!r}"[:300]
        print(f"[{req['id']}] {'done' if ok else 'not done'}: {summary}", flush=True)
        for _ in range(30):            # a restart can take V's body a minute or two
            try:
                if body("POST", "/code_result", {"id": req["id"], "ok": ok,
                                                 "summary": summary}).get("recorded"):
                    break
            except Exception:
                pass
            time.sleep(10)


def main(argv):
    if "--once" in argv:
        once()
        return 0
    print("watching for changes Shaurya asks V for", flush=True)
    quiet = False
    while True:
        try:
            # Can V be reached at all? Said once per outage, not every 20 s.
            body("GET", "/code_requests")
            if quiet:
                print("V is reachable again", flush=True)
            quiet = False
        except Exception as exc:
            if not quiet:
                print(f"can't reach V: {exc!r}", flush=True)
            quiet = True
        once()
        time.sleep(POLL_S)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

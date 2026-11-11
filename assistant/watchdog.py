"""Keeps V running: starts the body at boot, restarts the mind, saves the mind's
history outside its reach, rolls back a version that keeps dying.

Runs as his account, elevated, from a task that starts at boot. See
avi_bot/body_watch.py for the decisions.
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "assistant"))
from avi_bot import backup as backup_mod              # noqa: E402
from avi_bot import birth as birth_mod                # noqa: E402
from avi_bot import run_switch                        # noqa: E402
from avi_bot.body_watch import Watch                  # noqa: E402
from avi_bot.dashboard import settings as settings_mod  # noqa: E402

REMOTE = Path(os.environ["USERPROFILE"]) / "avi-remote"
HISTORY = REMOTE / "avi-home.git"
PROD_HOME = Path(r"C:\AVI\home")
DEV_HOME = REMOTE / "avi-home-dev"
SEED = ROOT / "avi_home"
HEALTH = "http://127.0.0.1:8765/health"
EXCLUDE = ["python/", "outputs/", "*.db", "*.db-wal", "*.db-shm", "__pycache__/",
           "connectors/vault.json", "*.log"]
PERIOD_S = 15.0
SOAK_EVERY_S = 300.0
BACKUP_EVERY_S = 6 * 3600.0     # V's memory, verified, every six hours
RESTORE_TEST_EVERY_S = 86400.0  # and a restore test of the newest once a day


def log(msg):
    print(f"[watch {time.strftime('%m-%d %H:%M:%S')}] {msg}", flush=True)


def is_prod():
    return bool(settings_mod.load(settings_mod.path()).get("mind_user"))


def home():
    return PROD_HOME if is_prod() else DEV_HOME


def git(*args, check=False):
    cmd = ["git", "-c", "safe.directory=*", f"--git-dir={HISTORY}", f"--work-tree={home()}",
           "-c", "user.name=AVI body", "-c", "user.email=body@avi.local"] + list(args)
    return subprocess.run(cmd, capture_output=True, text=True, check=check)


def ensure_home():
    """The seed goes in once. After that the home is V's."""
    h = home()
    if not (h / "mind.py").exists():
        log(f"planting the seed in {h}")
        shutil.copytree(SEED, h, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__"))
    if not HISTORY.exists():
        subprocess.run(["git", "init", "--bare", str(HISTORY)], capture_output=True)
        (HISTORY / "info").mkdir(exist_ok=True)
        (HISTORY / "info" / "exclude").write_text("\n".join(EXCLUDE) + "\n")
        snapshot("seed")
        mark_good()


def snapshot(why="autosave"):
    git("add", "-A")
    r = git("commit", "-m", why)
    if r.returncode == 0:
        log(f"saved V's home: {why}")


def mark_good():
    git("tag", "-f", "last-good")
    log("this version of the mind works: marked")


def rollback():
    snapshot("before rollback")
    r = git("reset", "--hard", "last-good")
    log(f"mind kept dying: put back the last version that worked ({r.returncode})")
    try:
        req = urllib.request.Request(HEALTH.replace("/health", "/feed"),
                                     data=json.dumps({"kind": "rolled back",
                                                      "text": "its own change kept crashing it"}).encode(),
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=5).close()
    except OSError:
        pass


def end_stuck_mind():
    """Its task won't start again while a stuck one is still running."""
    import psutil
    for p in psutil.process_iter(["cmdline"]):
        try:
            line = " ".join(p.info["cmdline"] or [])
            if "mind.py" in line and str(PROD_HOME) in line:
                p.kill()
                log("ended a mind that had stopped answering")
        except psutil.Error:
            pass


def start_mind():
    if is_prod():
        end_stuck_mind()
        subprocess.run(["schtasks", "/Run", "/TN", "AVI mind"], capture_output=True)
        log("started the mind (its own account)")
        return
    python = Path(os.environ["USERPROFILE"]) / "avi-desk" / ".conda312" / "python.exe"
    out = open(REMOTE / "AVI_mind.log", "a")
    subprocess.Popen([str(python), "-u", str(DEV_HOME / "mind.py"), "--home", str(DEV_HOME)],
                     stdout=out, stderr=subprocess.STDOUT, cwd=str(DEV_HOME),
                     creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
    log("started the mind (dev, in this account)")


def start_body():
    subprocess.run(["schtasks", "/Run", "/TN", "AVI dashboard"], capture_output=True)
    log("the body wasn't answering: started the dashboard")


def look():
    try:
        with urllib.request.urlopen(HEALTH, timeout=5) as r:
            mind = json.load(r)["mind"]
        return True, mind["alive"], mind["enabled"]
    except (OSError, ValueError, KeyError):
        return False, False, True


ACTIONS = {"start_body": start_body, "snapshot": snapshot, "mark_good": mark_good,
           "rollback": rollback, "start_mind": start_mind}


def save_memory_day():
    """A copy of what V knows, once a day. The four-week proof compares what the same
    model does with day 1's memory and with week 4's, and day 1 only happens once."""
    src, folder = home() / "mind.db", REMOTE / "mind-days"
    out = folder / f"{time.strftime('%Y-%m-%d')}-{birth_mod.profile()}.db"
    if out.exists() or not src.exists():
        return
    folder.mkdir(exist_ok=True)
    with sqlite3.connect(src) as a, sqlite3.connect(out) as b:
        a.backup(b)
    log(f"kept today's memory: {out.name}")


def back_up(state, now=None):
    """Snapshot mind.db when due, verify it, prune old ones, and once a day prove the
    newest restores. Results go to the log and to backups/status.json for /health."""
    now = time.time() if now is None else now
    src, folder = home() / "mind.db", REMOTE / "backups"
    status = {"checked": now}
    if now - state.get("backup", 0.0) >= BACKUP_EVERY_S and src.exists():
        state["backup"] = now
        try:
            m = backup_mod.snapshot(src, folder)
            removed = backup_mod.prune(folder, "mind")
            status.update(last=m["file"], rows=sum(m["rows"].values()), pruned=len(removed))
            log(f"backed up V's memory: {m['file']} ({status['rows']} rows, verified)")
        except backup_mod.BackupError as exc:
            status["error"] = str(exc)
            log(f"BACKUP FAILED: {exc}")
    if now - state.get("restore", 0.0) >= RESTORE_TEST_EVERY_S:
        newest = backup_mod.latest(folder, "mind")
        if newest is not None:
            state["restore"] = now
            try:
                status["restore_test"] = backup_mod.restore_test(newest)
                log(f"restore test passed: {newest.name}")
            except backup_mod.BackupError as exc:
                status["restore_test"] = {"ok": False, "error": str(exc)}
                log(f"RESTORE TEST FAILED: {exc}")
    if len(status) > 1:
        folder.mkdir(exist_ok=True)
        (folder / "status.json").write_text(json.dumps(status), encoding="utf-8")


def soak_row():
    """One line for the long test: is everything up, and is anything growing?"""
    import psutil
    row = {"ts": time.time(), "body": False, "mind": False, "mb": {}, "threads": {}}
    try:
        row["body"], row["mind"], row["enabled"] = look()
        with urllib.request.urlopen(HEALTH.replace("/health", "/budget"), timeout=5) as r:
            budget = json.load(r)
        row["thoughts_left"], row["used_today"] = budget["thoughts_left"], budget["used_today"]
    except (OSError, ValueError, KeyError):
        pass
    for p in psutil.process_iter(["name", "cmdline", "memory_info"]):
        try:
            line = " ".join(p.info["cmdline"] or [])
            for name, word in (("body", "dashboard"), ("mind", "mind.py")):
                if word in line and p.info["memory_info"]:
                    # Windows trims rss when idle, which would hide a leak.
                    used = getattr(p.info["memory_info"], "private", p.info["memory_info"].rss)
                    row["mb"][name] = max(row["mb"].get(name, 0), round(used / 1e6))
                    row["threads"][name] = max(row["threads"].get(name, 0), p.num_threads())
        except (psutil.Error, TypeError):
            pass
    return row


def main():
    refused = run_switch.refusal("the watchdog")
    if refused:                     # at boot too: it would start the body and the mind
        log(refused)
        return 0
    if not run_switch.only_one("watchdog"):
        log("another watchdog is already running: not starting a second")
        return 0
    log("watching")
    ensure_home()
    watch = Watch(settle_s=60.0)
    last_soak = 0.0
    backups = {}
    while True:
        try:
            if run_switch.off() is not None:
                log("V was switched off: the watchdog is stopping")
                return 0
            for action in watch.step(*look()):
                ACTIONS[action]()
            if time.time() - last_soak >= SOAK_EVERY_S:
                last_soak = time.time()
                with open(REMOTE / "soak.jsonl", "a") as f:
                    f.write(json.dumps(soak_row()) + "\n")
                save_memory_day()
                back_up(backups)
        except Exception as exc:
            log(f"error (continuing): {exc!r}")
        time.sleep(PERIOD_S)


if __name__ == "__main__":
    sys.exit(main())

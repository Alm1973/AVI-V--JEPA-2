"""Whether V may start, and that only one of each part of it runs (2026-11-11).

Two things went wrong at start-up before this:
- V has boot triggers ("AVI dashboard", "AVI watchdog"). While it was meant to be off,
  Windows Update restarted the machine twice and the real body came up, real microphone
  and serial port included. Opening the port resets the Uno, and powered servos stir.
- Nothing stopped a second body, watchdog or mind from starting beside one already
  running outside its scheduled task (a test rig, a manual run).

The off switch is a file, avi-remote/v-off.json, written by `scripts/msi.sh off` and
removed by `scripts/msi.sh on`. While it exists the two boot-started entry points
(assistant/dashboard.py and assistant/watchdog.py) say so in their log and exit at
once, before any model, camera, microphone or port is touched. Test rigs call the
body's main() directly and are not affected: they are started on purpose.

The lock is one file per part, held for the life of the process and released by the
operating system when it dies, however it dies.
"""
import json
import os
import sys
import time

_HELD = {}


def remote():
    return os.path.join(os.environ.get("USERPROFILE") or os.path.expanduser("~"), "avi-remote")


def flag_path():
    return os.environ.get("V_OFF_FLAG") or os.path.join(remote(), "v-off.json")


def off():
    """The off switch's contents if V is switched off, else None. A flag that can't be
    read still means off: when in doubt, it doesn't start."""
    path = flag_path()
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def turn_off(why=""):
    os.makedirs(os.path.dirname(flag_path()), exist_ok=True)
    with open(flag_path(), "w", encoding="utf-8") as f:
        json.dump({"at": time.time(), "why": str(why)[:200]}, f)
    return off()


def turn_on():
    was = off()
    if was is not None:
        os.remove(flag_path())
    return was


def refusal(part):
    """The line to log, if this part must not start because V is switched off."""
    flag = off()
    if flag is None:
        return None
    when = (time.strftime("%Y-%m-%d %H:%M", time.localtime(flag["at"]))
            if isinstance(flag.get("at"), (int, float)) else "an unknown time")
    return (f"V is switched off (since {when}: {flag.get('why') or 'no reason given'}), so "
            f"{part} is not starting. `scripts/msi.sh on` allows it again.")


def only_one(name, folder=None):
    """Take the lock for `name`. True if this process holds it now; False if another
    live process does. If the lock file itself can't be opened, True: a broken lock
    must not keep V from ever starting."""
    if name in _HELD:
        return True
    folder = folder or os.path.join(remote(), "locks")
    try:
        os.makedirs(folder, exist_ok=True)
        fd = os.open(os.path.join(folder, name + ".lock"), os.O_RDWR | os.O_CREAT)
    except OSError:
        return True
    try:
        if sys.platform == "win32":
            import msvcrt
            # Far past the end of the (empty) file, so anything that reads the file,
            # like the home's git snapshot, never meets the locked byte.
            os.lseek(fd, 1 << 30, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return False
    _HELD[name] = fd
    return True

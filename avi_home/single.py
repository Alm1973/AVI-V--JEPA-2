"""Only one mind per home (2026-11-11). A second mind on the same memory would answer
him twice and write over the first one's state. The lock is a file held for the life of
the process; the operating system lets go of it when the process dies, however it dies.
The same idea as the body's avi_bot/run_switch.py, kept here because V's home imports
nothing from the body."""
import os
import sys

_HELD = {}


def only_one(name, folder):
    """True if this process holds the lock for `name` now; False if another live
    process does. If the lock file can't be opened at all, True: a broken lock must
    not keep V from ever starting."""
    if name in _HELD:
        return True
    try:
        os.makedirs(folder, exist_ok=True)
        fd = os.open(os.path.join(folder, name + ".lock"), os.O_RDWR | os.O_CREAT)
    except OSError:
        return True
    try:
        if sys.platform == "win32":
            import msvcrt
            # Far past the end of the (empty) file: a reader never meets the locked byte.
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


def device_path():
    """This machine's identity file (Phase 8), beside the body's files, not in V's home:
    the home moves between machines, the device file doesn't."""
    return os.environ.get("V_DEVICE") or os.path.join(
        os.environ.get("USERPROFILE") or os.path.expanduser("~"), "avi-remote", "device.json")


def lease_ok(memory, path=None):
    """(True, None) if this machine may run V; else (False, why). Only one machine holds
    the lease (avi_bot/portable.py take_over). No device file or no lease yet: as
    before, it runs. An unreadable device file doesn't stop it either."""
    import json
    path = path or device_path()
    held = memory.get("lease")
    if not held or not os.path.exists(path):
        return True, None
    try:
        with open(path, encoding="utf-8-sig") as f:
            me = json.load(f)
    except (OSError, ValueError):
        return True, None
    if held.get("device") == me.get("id"):
        return True, None
    return False, (f"this copy of V is a standby: {held.get('name') or held.get('device')} holds "
                   f"the lease (generation {held.get('generation')}). `python -m avi_bot.portable "
                   "take-over <home>` moves it here.")

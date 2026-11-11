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

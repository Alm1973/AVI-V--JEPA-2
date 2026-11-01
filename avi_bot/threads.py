"""How many threads the body has, and what they are, as numbers only.

AVI runs for months in one process. A thread that is started for a request or a
sound and never ends shows up here as a count that only goes up, which is how a
leak is told from the models' own worker threads.
"""
import re
import threading

# Python names an unnamed thread "Thread-12 (target)".
_UNNAMED = re.compile(r"^Thread-\d+(?: \((.*)\))?$")
_NUMBERED = re.compile(r"[-_ ]?\d+$")


def label(thread):
    """What to group a thread under: its name, or its target if it has none,
    without the counter that makes every name different."""
    name = thread.name or ""
    m = _UNNAMED.match(name)
    if m:
        name = m.group(1) or getattr(getattr(thread, "_target", None),
                                     "__name__", "") or "unnamed"
    return _NUMBERED.sub("", name) or "unnamed"


def os_threads():
    """The process's own thread count, which includes the models' native
    workers that Python never sees. None if it can't be read."""
    try:
        import psutil
        return psutil.Process().num_threads()
    except Exception:
        return None


def counts(threads=None, native=os_threads):
    """{"python": n, "os": n or None, "by_name": {label: n}}."""
    threads = threading.enumerate() if threads is None else list(threads)
    by_name = {}
    for t in threads:
        key = label(t)
        by_name[key] = by_name.get(key, 0) + 1
    return {"python": len(threads), "os": native(),
            "by_name": dict(sorted(by_name.items()))}

"""V's runtime state (Phase 3, 2026-11-11): idle, active, conversation, degraded, paused,
and what each allows. Plain code, no model call.

  paused        he pressed stop, or paused it here. Only his words and urgent events get
                a thought. Tasks, plans, what it saved and who it is all stay as they are.
  degraded      something it needs is short: the models, today's thinking, the body,
                memory. It still answers him; background work waits.
  conversation  he is talking with it. That holds its attention; background work waits.
  active        it has work of its own going (a task, a job).
  idle          none of the above.

Scheduling is resource-aware: background work (a task step) runs only when he isn't
talking to it, nothing it needs is short, and the arm isn't moving. This bounds V's own
background model calls. It is not a limit on speaking: what V says in a thought it does
have is V's call.

He can look at or change the pause without touching anything else:
  python runtime.py --home <home> status | pause [why] | resume
"""
import json
import os
import sys
import time

STATES = ("idle", "active", "conversation", "degraded", "paused")
TASK_RESERVE = 15           # thoughts kept back for him: below this, no background work
RAM_LOW_GB = 1.0            # free memory under this: no background work
LOG_KEEP = 30
ALWAYS = ("reply", "urgent", "housekeeping")      # allowed in every state


def free_ram_gb():
    """Free physical memory in GB, or None where it can't be told cheaply."""
    try:
        if sys.platform == "win32":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in (
                        "total", "avail", "total_page", "avail_page", "total_virtual",
                        "avail_virtual", "avail_extended")]
            st = Status()
            st.length = ctypes.sizeof(Status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return st.avail / 2 ** 30
            return None
        return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 2 ** 30
    except (AttributeError, ValueError, OSError):
        return None


class Runtime:
    def __init__(self, memory, clock=time.time, free_ram=free_ram_gb):
        self.memory = memory
        self.clock = clock
        self.free_ram = free_ram

    # --- his pause ----------------------------------------------------------
    def pause(self, why="", by="him"):
        self.memory.put("paused", {"at": self.clock(), "why": str(why)[:200], "by": by})
        return self.memory.get("paused")

    def resume(self):
        was = self.memory.get("paused")
        self.memory.put("paused", None)
        return was

    def paused(self):
        return self.memory.get("paused")

    # --- what is short ------------------------------------------------------
    def limits(self, state, body_ok=True, models_out_s=0.0):
        """What it's short of, as [{"what": words, "blocks": bool}]. `blocks` means
        background work waits for it."""
        out = []
        if not body_ok:
            out.append({"what": "your body isn't answering", "blocks": True})
        if models_out_s > 0:
            out.append({"what": f"the models are out for about {models_out_s:.0f} s more", "blocks": True})
        left = (state.get("thinking") or {}).get("thoughts_left")
        if left is not None and left <= TASK_RESERVE:
            out.append({"what": f"thinking is nearly out for today ({left} thoughts left, kept for him)",
                        "blocks": True})
        ram = self.free_ram() if self.free_ram else None
        if ram is not None and ram < RAM_LOW_GB:
            out.append({"what": f"memory is tight ({ram:.1f} GB free)", "blocks": True})
        if state.get("arm") not in (None, "ok"):
            out.append({"what": f"arm: {state['arm']}", "blocks": False})
        sight = state.get("sight") or {}
        if not sight.get("ok", True) and sight.get("state") not in (None, "starting"):
            # Perception is degraded (Phase 4): said, and it doesn't stop its own work.
            out.append({"what": f"you can't see: the camera is {sight['state']}", "blocks": False})
        return out

    # --- the state ----------------------------------------------------------
    def assess(self, state, interaction, working=None, body_ok=True, models_out_s=0.0, now=None):
        """The state now, why, and what's short. A change of state is kept (with the
        last LOG_KEEP changes), so it can be looked at from outside and after a restart."""
        now = self.clock() if now is None else now
        limits = self.limits(state, body_ok, models_out_s)
        flag = self.paused()
        if flag or state.get("stopped_for_s"):
            name = "paused"
            why = ("he pressed stop" if state.get("stopped_for_s") else
                   "paused" + (f": {flag['why']}" if flag.get("why") else ""))
        elif limits:
            name, why = "degraded", "; ".join(l["what"] for l in limits)
        elif interaction == "talking":
            name, why = "conversation", "he's talking with you"
        elif working:
            name, why = "active", str(working)
        else:
            name, why = "idle", "nothing of your own is going"
        was = self.memory.get("runtime") or {}
        since = was.get("since", now) if was.get("state") == name else now
        if was.get("state") != name:
            log = (self.memory.get("runtime_log") or []) + [
                {"ts": now, "from": was.get("state"), "to": name, "why": why[:160]}]
            self.memory.put("runtime_log", log[-LOG_KEEP:])
        if was.get("state") != name or was.get("why") != why:
            self.memory.put("runtime", {"state": name, "since": since, "why": why})
        return {"state": name, "why": why, "since": since, "limits": limits,
                "interaction": interaction, "moving": bool(state.get("moving"))}

    @staticmethod
    def may(work, status):
        """Is this kind of work allowed now? (allowed, why not). work is one of: reply,
        urgent, housekeeping (always); event, checkin (not while paused); task
        (background work: only when nothing is short, he isn't talking, the arm is still)."""
        if work in ALWAYS:
            return True, None
        if status["state"] == "paused":
            return False, status["why"]
        if work != "task":
            return True, None
        blocking = [l["what"] for l in status["limits"] if l["blocks"]]
        if blocking:
            return False, "; ".join(blocking)
        if status["interaction"] == "talking":
            return False, "he's talking with you"
        if status.get("moving"):
            return False, "your arm is moving"
        return True, None

    @staticmethod
    def words(status, now):
        mins = max(0.0, (now - status.get("since", now)) / 60.0)
        return (f"Your state: {status['state']}" + (f" for {mins:.0f} min" if mins >= 1 else "")
                + f" ({status['why']})."
                + (" Your own check-ins and background work wait until it lifts; his words "
                   "still reach you." if status["state"] == "paused" else
                   " Background work waits; you still answer him."
                   if any(l["blocks"] for l in status["limits"]) else ""))


def report(memory, clock=time.time):
    """Everything he might want to look at, without waking V or changing anything."""
    now = clock()
    out = {"runtime": memory.get("runtime"), "paused": memory.get("paused"),
           "focus": memory.get("focus"), "changes": (memory.get("runtime_log") or [])[-5:],
           "next_think_in_min": round(((memory.get("next_think") or now) - now) / 60.0, 1)}
    try:                                        # Phase 6.4: the day's use of each budget
        import permits
        out["today"] = permits.Gate(memory, ".", clock).usage()
    except Exception:                           # a memory from before the audit table
        out["today"] = None
    for table in ("tasks", "deferred"):
        try:
            where = "state IN ('active','paused')" if table == "tasks" else "state='waiting'"
            out[table] = [list(r) for r in memory._all(
                f"SELECT id, state, text FROM {table} WHERE {where} ORDER BY id")]
        except Exception:                       # a memory from before that table
            out[table] = None
    return out


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    home = os.path.dirname(os.path.abspath(__file__))
    if "--home" in argv:
        i = argv.index("--home")
        home = argv[i + 1]
        del argv[i:i + 2]
    what = argv[0] if argv else "status"
    if what not in ("status", "pause", "resume", "approvals", "approve", "deny", "audit"):
        print("usage: runtime.py [--home <home>] status | pause [why] | resume | approvals | "
              "approve <id> | deny <id> | audit [n]")
        return 2
    from memory import Memory
    import permits
    memory = Memory(os.path.join(home, "mind.db"))
    if what in ("approvals", "approve", "deny", "audit"):
        # Phase 6.2: what V drafted for him, and his answer. An approval runs once.
        if what == "approvals":
            out = permits.listing(memory)
        elif what == "audit":
            out = permits.recent(memory, int(argv[1]) if len(argv) > 1 else 30)
        elif len(argv) < 2 or not argv[1].isdigit():
            print(f"usage: runtime.py {what} <id>   (ids: runtime.py approvals)")
            memory.close()
            return 2
        else:
            out = permits.decide(memory, int(argv[1]), what == "approve")
        print(json.dumps(out, indent=1, default=str) if not isinstance(out, str) else out)
        memory.close()
        return 0
    rt = Runtime(memory)
    if what == "pause":
        rt.pause(" ".join(argv[1:]))
    elif what == "resume":
        rt.resume()
    print(json.dumps(report(memory), indent=1, default=str))
    memory.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

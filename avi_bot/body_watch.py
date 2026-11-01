"""The watchdog's decisions: bring the mind back, undo what broke it.

The mind may change anything in its home, including its own code. So something
outside it has to be able to start it again and, if it keeps dying, put back the
last version that worked. History is kept by the body, outside AVI's home, so a
mind that wrecks itself can't wreck the way back.

Decisions here; subprocess, git and task calls in assistant/watchdog.py.
"""
import time

RESTART_AFTER_S = 45.0     # no heartbeat this long: it isn't running
RESTARTS_BEFORE_ROLLBACK = 3
RESTART_WINDOW_S = 600.0
HEALTHY_S = 600.0          # beating this long = this version works
SNAPSHOT_EVERY_S = 300.0
BODY_DOWN_S = 180.0        # the dashboard not answering this long: start it
BODY_BACK_S = 60.0         # a restarted body hasn't heard from the mind yet


class Watch:
    def __init__(self, clock=time.time, settle_s=0.0):
        self.clock = clock
        self.settle_until = clock() + settle_s   # just started: look before acting
        self.restarts = []
        self.alive_since = None
        self.marked_good = False
        self.last_snapshot = 0.0
        self.body_down_since = None
        self.body_back_at = None

    def step(self, body_up, mind_alive, mind_enabled):
        """One look. Returns the actions to take, in order, from:
        "start_body", "snapshot", "mark_good", "rollback", "start_mind"."""
        now = self.clock()
        out = []
        if not body_up:
            if self.body_down_since is None:
                self.body_down_since = now
            if now - self.body_down_since >= BODY_DOWN_S:
                self.body_down_since = now
                out.append("start_body")
            self.restarts = []
            self.body_back_at = None
            return out
        if self.body_down_since is not None:
            self.body_back_at = now
        self.body_down_since = None
        if now - self.last_snapshot >= SNAPSHOT_EVERY_S:
            self.last_snapshot = now
            out.append("snapshot")
        if not mind_enabled:
            self.alive_since = None
            return out
        if mind_alive:
            if self.alive_since is None:
                self.alive_since = now
            if not self.marked_good and now - self.alive_since >= HEALTHY_S:
                self.marked_good = True
                self.restarts = []
                out.append("mark_good")
            return out
        self.alive_since = None
        self.marked_good = False
        if now < self.settle_until or (self.body_back_at is not None
                                       and now - self.body_back_at < BODY_BACK_S):
            return out                 # silence here isn't the mind's fault
        self.restarts = [t for t in self.restarts if now - t < RESTART_WINDOW_S]
        if self.restarts and now - self.restarts[-1] < RESTART_AFTER_S:
            return out                 # just started it; give it a moment
        if len(self.restarts) >= RESTARTS_BEFORE_ROLLBACK:
            out.append("rollback")
            self.restarts = []
        self.restarts.append(now)
        out.append("start_mind")
        return out

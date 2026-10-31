"""Focus mode: a timed session he asked for.

This used to nudge on its own, with fixed rules for when and how often. Whether
to say anything while he's focusing is now the mind's call, from what it sees and
what has worked. All that's left here is the session itself.
"""
import time


class Session:
    __slots__ = ("started", "minutes", "ended")

    def __init__(self, started, minutes=None):
        self.started = started
        self.minutes = minutes
        self.ended = None


class Focus:
    def __init__(self, clock=time.time, on_change=None):
        self.clock = clock
        # on_change("focus_start" | "focus_end"): called from start and stop,
        # so a session ended by the clock counts too.
        self.on_change = on_change
        self.session = None
        self.history = []

    # --- lifecycle -------------------------------------------------------
    def start(self, minutes=None):
        now = self.clock()
        if self.session is not None and self.session.ended is None:
            return "Already focusing.", None
        self.session = Session(now, minutes)
        self.history.append(self.session)
        self._changed("focus_start")
        return (f"Focusing for {int(minutes)}." if minutes
                else "Focusing."), None

    def stop(self):
        """End the session and summarise it. Spoken, per BUILD_SPEC 9."""
        if self.session is None or self.session.ended is not None:
            return "Not focusing.", None
        s = self.session
        s.ended = self.clock()
        total = s.ended - s.started
        self.session = None
        self._changed("focus_end")
        mins = int(total // 60)
        return f"{mins} minutes. Good one.", {"minutes": mins}

    def _changed(self, event):
        if self.on_change is not None:
            try:
                self.on_change(event)
            except Exception:
                pass                  # a mood hiccup never blocks focus

    def status(self):
        if self.session is None or self.session.ended is not None:
            return "Not focusing.", None
        s = self.session
        elapsed = int((self.clock() - s.started) // 60)
        if s.minutes:
            left = max(0, int(s.minutes) - elapsed)
            return f"{left} minutes left.", {"elapsed": elapsed, "left": left}
        return f"{elapsed} minutes in.", {"elapsed": elapsed}

    @property
    def active(self):
        return self.session is not None and self.session.ended is None


def make(focus):
    """Handlers for Registry.register."""
    return {
        "focus_start": lambda minutes=None: focus.start(minutes),
        "focus_stop": lambda: focus.stop(),
        "focus_status": lambda: focus.status(),
    }

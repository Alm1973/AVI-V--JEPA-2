"""Is the camera really giving new pictures? (Phase 4, 2026-11-11)

The grabber keeps the newest frame for everyone else. Until now nothing recorded WHEN
that frame was taken, so a camera that stopped (unplugged, busy, hung in the driver)
left the last picture in place and every look after it answered from that picture as
if it were now: "what do you see" described the room as it was minutes ago, the
senses went on saying he was at the desk, and the arm's "did the picture move" check
compared one old frame with itself.

This is the record of what the grabber actually got, and one answer to "can what the
camera shows be trusted as now". Pure Python: the grabber reports, everyone else reads.

States:
  starting  no frame yet, and it has not had long enough to give one
  ok        new frames are arriving
  stalled   it is open, but no new frame has come for STALLED_S
  failing   it is open and its reads are failing
  missing   it could not be opened
  frozen    frames arrive, all byte-for-byte the same, in a room that is not dark

A frame that is byte-for-byte the last one is never a new picture (his decision,
2026-11-12): a live sensor's noise makes every frame differ, so a repeat is the driver
handing back its buffer. It is counted, but it does not become "the newest frame", so
no one downstream can take it for a fresh look; after STALLED_S of nothing but repeats
the state is frozen, and after FROZEN_S the grabber closes the camera and opens it again.
"""
import threading
import time
import zlib

STALE_FRAME_S = 3.0     # a frame older than this is not "what the camera sees now"
STALLED_S = 5.0         # no new frame for this long: stalled
STARTING_S = 30.0       # a start may take this long (8 s warm-up, 20 s between tries)
FROZEN_S = 30.0         # nothing but repeats this long: close the camera and open it again
LOST_AFTER_S = 10.0     # not ok this long: say so, once
BACK_AFTER_S = 3.0      # ok again this long: say that too

OK, STARTING, STALLED, FAILING, MISSING, FROZEN = (
    "ok", "starting", "stalled", "failing", "missing", "frozen")
WORDS = {
    STARTING: "the camera is still starting",
    STALLED: "the camera has stopped giving new pictures",
    FAILING: "the camera is open but its reads are failing",
    MISSING: "the camera could not be opened",
    FROZEN: "the camera keeps giving the very same picture",
}


class CameraHealth:
    """What the grabber got, and when. Safe to read from any thread."""

    def __init__(self, clock=time.time):
        self.clock = clock
        self.lock = threading.Lock()
        self.started = clock()
        self.open = False
        self.opened_at = None
        self.frame_at = None         # when the newest NEW picture was taken
        self.arrived_at = None       # when the newest frame of any kind came, repeats too
        self.frames = 0
        self.repeats = 0             # frames since then that were the same bytes again
        self.read_failures = 0       # since the last good frame
        self.read_failed_at = None
        self.opens = 0
        self.open_failures = 0       # in a row
        self.error = None
        self._digest = None          # of the newest new picture
        self._recent = []            # frame times, for a rate

    # --- the grabber reports ------------------------------------------------
    def opened(self):
        with self.lock:
            self.open, self.opened_at = True, self.clock()
            self.repeats = 0             # a reopened camera gets a whole FROZEN_S to prove itself
            self.opens += 1
            self.open_failures = 0

    def open_failed(self, error):
        with self.lock:
            self.open = False
            self.open_failures += 1
            self.error = str(error)[:200]

    def closed(self):
        with self.lock:
            self.open = False

    def trouble(self, error):
        """Why the grabber gave up on an open camera (it will open it again)."""
        with self.lock:
            self.error = str(error)[:200]

    def read_failed(self):
        with self.lock:
            self.read_failures += 1
            self.read_failed_at = self.clock()

    def frame(self, jpeg=None, dark=False, at=None):
        """A frame arrived. Returns (when, fresh). `jpeg` (its bytes) tells a repeat
        from a new picture; `dark` says the room is too dark for that test to mean
        anything (a black frame encodes to the same bytes every time), and a frame
        with no bytes given is taken as new."""
        with self.lock:
            now = self.clock() if at is None else at
            self.arrived_at = now
            self.frames += 1
            self.read_failures = 0
            self.error = None
            self._recent = [t for t in self._recent if now - t < 5.0] + [now]
            digest = None if jpeg is None or dark else (len(jpeg), zlib.crc32(jpeg))
            if digest is not None and digest == self._digest:
                self.repeats += 1
                return now, False
            self._digest, self.frame_at, self.repeats = digest, now, 0
            return now, True

    def frozen_for(self, now=None):
        """Seconds it has given nothing but the same picture (0 when it isn't doing
        that), counted from the last new picture or from when it was last opened."""
        with self.lock:
            if not self.repeats or self.frame_at is None:
                return 0.0
            now = self.clock() if now is None else now
            return max(0.0, now - max(self.frame_at, self.opened_at or 0.0))

    # --- everyone else reads ------------------------------------------------
    def age(self, now=None):
        """Seconds since the newest new picture was taken; None before the first."""
        with self.lock:
            if self.frame_at is None:
                return None
            return max(0.0, (self.clock() if now is None else now) - self.frame_at)

    def status(self, now=None):
        with self.lock:
            now = self.clock() if now is None else now
            age = None if self.frame_at is None else max(0.0, now - self.frame_at)
            if age is not None and age <= STALLED_S:
                state = OK
            elif (self.repeats and self.arrived_at is not None
                  and now - self.arrived_at <= STALLED_S):
                state = FROZEN               # frames keep coming; none is a new picture
            elif self.open_failures:
                state = MISSING              # the last try to open it failed
            elif age is None and now - self.started < STARTING_S:
                state = STARTING
            elif self.read_failures:
                state = FAILING
            else:
                state = STALLED
            since = self.frame_at if self.frame_at is not None else self.started
            recent = [t for t in self._recent if now - t < 5.0]
            span = recent[-1] - recent[0] if len(recent) > 1 else 0.0
            fps = (len(recent) - 1) / span if span > 0 else 0.0
            out = {"state": state, "ok": state == OK,
                   "frame_at": self.frame_at,
                   "frame_age_s": None if age is None else round(age, 2),
                   "for_s": 0.0 if state == OK else round(max(0.0, now - since), 1),
                   "fps": round(fps, 1), "frames": self.frames, "opens": self.opens,
                   "read_failures": self.read_failures, "repeats": self.repeats}
            if self.error and state != OK:
                out["error"] = self.error
            return out


def words(status):
    """One plain line about a camera that is not ok; None when it is."""
    if not status or status.get("ok"):
        return None
    line = WORDS.get(status.get("state"), "the camera is not working")
    took = status.get("for_s") or 0.0
    if status.get("state") != STARTING and took >= 1.0:
        line += (f" ({took:.0f} s now)" if took < 90 else f" ({took / 60:.0f} min now)")
    return line


def newer_than(latest, after, stale_s=STALE_FRAME_S):
    """The sequence number a frame must be newer than to be handed out.

    Asking for "whatever is current" (after = -1) used to return the stored frame
    however old it was. When that frame is stale, only one newer than it will do, so
    the caller waits for the camera or gets nothing, and can say so."""
    if after != -1:
        return after
    age_of = getattr(latest, "age", None)
    age = age_of() if callable(age_of) else None
    if age is not None and age > stale_s:
        return latest.seq
    return after


class Watch:
    """Turns the status into two events, each said once: the camera was lost, and it
    came back. A blink shorter than LOST_AFTER_S is not a loss."""

    def __init__(self, lost_after=LOST_AFTER_S, back_after=BACK_AFTER_S):
        self.lost_after, self.back_after = lost_after, back_after
        self.bad_since = None
        self.ok_since = None
        self.lost = None            # the status it was reported lost with
        self.lost_at = None

    def update(self, status, now):
        """(kind, detail) for a transition worth telling, else None."""
        state = status.get("state")
        if state == STARTING:
            return None
        if state != OK:
            self.ok_since = None
            if self.bad_since is None:
                self.bad_since = now - float(status.get("for_s") or 0.0)
            if self.lost is None and now - self.bad_since >= self.lost_after:
                self.lost, self.lost_at = dict(status), self.bad_since
                detail = {"state": state, "for_s": round(now - self.bad_since),
                          "what": words(status)}
                if status.get("error"):
                    detail["error"] = status["error"]
                return "camera_lost", detail
            return None
        self.bad_since = None
        if self.lost is None:
            return None
        if self.ok_since is None:
            self.ok_since = now
        if now - self.ok_since >= self.back_after:
            was, since = self.lost, self.lost_at
            self.lost = self.lost_at = self.ok_since = None
            return "camera_back", {"was": was.get("state"),
                                   "blind_s": round(max(0.0, now - since))}
        return None

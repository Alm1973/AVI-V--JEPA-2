"""Where a pose actually goes: the arm, the sim, or a log line.

BUILD_SPEC 6.5. Every gesture runs through SimBackend before it is ever allowed
near SerialBackend.
"""
import logging
import threading
import time

from . import poses

log = logging.getLogger("avi.motion")

HEARTBEAT_S = 0.5      # how often the host asks the firmware "?" while sending
LINK_LOST_S = 1.5      # no status line this long: the link is down
ACK_WAIT_S = 0.5       # how long E and R wait for "E ok" / "R ok"


def parse_status(text):
    """A firmware status line -> dict, or None.

    v2: "S a0 a1 a2 a3 v2"; v3 adds "E0|E1 W0|W1" (stop latched, watchdog holding).
    The angles are what it is outputting, not measured: the servos report nothing.
    """
    parts = (text or "").strip().split()
    if len(parts) < 6 or parts[0] != "S":
        return None
    try:
        angles = dict(zip(poses.JOINTS, [float(v) for v in parts[1:5]]))
    except ValueError:
        return None
    flags = {p[0]: p[1:] == "1" for p in parts[6:] if len(p) == 2 and p[0] in "EW"}
    return {"angles": angles, "version": parts[5],
            "estop": flags.get("E"), "watchdog": flags.get("W")}


class MotionBackend:
    name = "base"

    def send(self, pose, t=None):
        raise NotImplementedError

    def home(self):
        """Ask for a slow move home. The arm does this itself, in firmware."""

    def read_state(self):
        return None

    def close(self):
        pass


class DryRunBackend(MotionBackend):
    """Logs only. Used for --dry-run and for tests that assert on commands."""
    name = "dry-run"

    def __init__(self, logger=None, every=1):
        self.log = logger or log
        self.every = every
        self.commands = []
        self._n = 0

    def send(self, pose, t=None):
        self.commands.append((t if t is not None else time.time(), dict(pose)))
        self._n += 1
        if self._n % self.every == 0:
            self.log.debug("P %s", " ".join(
                f"{pose[j]:.1f}" for j in poses.JOINTS))

    def home(self):
        self.log.info("H (home)")


class SimBackend(MotionBackend):
    """Keeps joint state so the dashboard can draw it. No hardware, no camera.

    Holds a bounded history so the dashboard can show a trace and so a test can
    assert that a 30-minute run stayed inside its limits without the memory
    growing without bound.
    """
    name = "sim"

    def __init__(self, config, history=4096):
        self.config = config
        self.state = poses.get_pose("HOME")
        self.history = []
        self._cap = history
        self.sent = 0

    def send(self, pose, t=None):
        self.state = dict(pose)
        self.sent += 1
        self.history.append((t if t is not None else time.time(), dict(pose)))
        if len(self.history) > self._cap:
            del self.history[:len(self.history) - self._cap]

    def counts(self):
        """The PWM counts the firmware would produce, for the dashboard."""
        return {j: round(self.config.deg_to_count(j, self.state[j]))
                for j in poses.JOINTS}

    def home(self):
        self.state = poses.get_pose("HOME")


class SerialBackend(MotionBackend):
    """The real arm. Speaks the firmware v2 protocol from BUILD_SPEC 6.4.

    Opening the port RESETS the Uno, so constructing this class is a physical
    event: the servos may move. It therefore does not open the port on import or
    on construction-by-default anywhere in the codebase, and CLAUDE.md says not
    to open COM5 without Shaurya's explicit go-ahead.
    """
    name = "serial"

    def __init__(self, port, config, baud=115200, open_now=False,
                 retry_s=3.0):
        self.port = port
        self.config = config
        self.baud = baud
        self.ser = None
        # A USB serial handle can go bad while the device itself is perfectly
        # fine -- a re-enumeration is enough. Measured on 2026-10-05: a write
        # raised "WriteFile failed (PermissionError(13, 'The device does not
        # recognize the command.'))" while Windows still listed "Arduino Uno
        # (COM5)" as Status OK. The caller's loop had no handler, so one
        # transient error killed it silently: the page stayed up, the firmware
        # held position exactly as its watchdog should, and nothing moved
        # again. Recovering belongs here, where every caller gets it.
        self.healthy = False
        self.last_error = None
        self.reopens = 0
        self.retry_s = float(retry_s)
        self._next_retry = 0.0
        # Reconnecting may only ever RE-open a port that was opened on purpose.
        # Without this, send() on a never-opened backend would open COM5 by
        # itself, which resets the Uno and moves the servos -- the exact
        # surprise that CLAUDE.md says must never happen without a go-ahead.
        self._was_opened = False
        # What the firmware has told us (Milestone 2): read by a thread, so a
        # 50 Hz sender never blocks on the port.
        self._lock = threading.Lock()
        self._acks = threading.Condition(self._lock)
        # One writer at a time. Two threads writing at once (his stop's E over
        # the 50 Hz P stream) broke a write with "Write timeout" on Windows; the
        # port reopened, the Uno reset and forgot the stop (bench, 2026-11-09).
        self._wlock = threading.Lock()
        self.latched = False           # we asked for the stop and haven't cleared it
        self._reader = None
        self.status = None             # last parse_status() result
        self.status_at = 0.0           # when it arrived
        self.acked = {}                # "E"/"R" -> time of its "ok"
        self.refused = 0               # "! estop" replies
        self.sent_at = 0.0             # last P that went out
        self._beat_at = 0.0
        self.lost_since = None         # when the link went quiet, None if fine
        self.on_link = None            # callback(ok: bool), set by the owner
        if open_now:
            self.open()

    def open(self):
        """Open the port. NOTE: this asserts DTR, which reboots the Uno."""
        import serial  # imported late: the Mac has no pyserial and needs none
        self.ser = serial.Serial(self.port, self.baud, timeout=0.3)
        # Opening the port asserts DTR, which reboots the Uno. The bootloader
        # waits before handing over, so 2 s was marginal: measured 3 s from
        # open to the sketch's banner.
        time.sleep(3.0)
        try:
            self.ser.reset_input_buffer()
        except Exception:
            pass
        self._was_opened = True
        self.healthy = True
        self.last_error = None
        self.status_at = time.time()      # a fresh port gets a grace period
        if self._reader is None or not self._reader.is_alive():
            self._reader = threading.Thread(target=self._read_loop, name="serial-read",
                                            daemon=True)
            self._reader.start()
        return self

    def _read_loop(self):
        """Every line the firmware sends: status, acknowledgements, refusals."""
        while self._was_opened:
            ser = self.ser
            if ser is None:
                time.sleep(0.05)
                continue
            try:
                raw = ser.readline()
            except Exception:
                time.sleep(0.05)
                continue
            if raw:
                self._got(raw.decode("ascii", "replace").strip(), time.time())

    def _got(self, text, now):
        with self._acks:
            st = parse_status(text)
            if st is not None:
                self.status, self.status_at = st, now
            elif text in ("E ok", "R ok"):
                self.acked[text[0]] = now
            elif text == "! estop":
                self.refused += 1
            self._acks.notify_all()

    def link(self, now=None):
        """The link as the host knows it. "sent" is only that a frame went out;
        "acked" is the firmware answering; nothing here is a measured position."""
        now = time.time() if now is None else now
        st = self.status or {}
        age = (now - self.status_at) if self.status_at else None
        return {"ok": bool(self.ser is not None and age is not None and age < LINK_LOST_S),
                "ack_age_s": None if age is None else round(age, 2),
                "sent_age_s": round(now - self.sent_at, 2) if self.sent_at else None,
                "estop": st.get("estop"), "watchdog": st.get("watchdog"),
                "version": st.get("version"), "output": st.get("angles"),
                "verified": False, "reopens": self.reopens, "error": self.last_error}

    def _check_link(self, now):
        ok = self.link(now)["ok"]
        if not ok and self.lost_since is None:
            self.lost_since = now
            log.error("serial link to the firmware lost (no status for %.1f s)", LINK_LOST_S)
            if self.on_link:
                self.on_link(False)
        elif ok and self.lost_since is not None:
            log.warning("serial link back after %.1f s", now - self.lost_since)
            self.lost_since = None
            if self.on_link:
                self.on_link(True)

    def _wait_ack(self, key, since, timeout=ACK_WAIT_S):
        end = time.time() + timeout
        with self._acks:
            while self.acked.get(key, 0.0) < since:
                left = end - time.time()
                if left <= 0:
                    return False
                self._acks.wait(left)
        return True

    def _write(self, line):
        with self._wlock:
            if self.ser is None:
                raise RuntimeError("serial port is not open; call open() first")
            self.ser.write((line + "\n").encode("ascii"))

    def _reopen(self):
        """Try to get the port back, no more often than retry_s.

        Refuses outright if the port has never been opened: recovering a lost
        connection is not the same thing as making one.
        """
        if not self._was_opened:
            return False
        now = time.time()
        if now < self._next_retry:
            return False
        self._next_retry = now + self.retry_s
        try:
            if self.ser is not None:
                self.ser.close()
        except Exception:
            pass
        self.ser = None
        try:
            self.open()
        except Exception as exc:
            self.last_error = f"reopen failed: {exc}"
            return False
        self.reopens += 1
        self.healthy = True
        self.last_error = None
        if self.latched:
            # Reopening reset the Uno, and a reset forgets the stop: latch it again
            # before anything else is sent.
            if not self.estop():
                self.last_error = "reopened, but the firmware did not acknowledge the stop"
        log.warning("serial port %s reopened (%d time(s) so far)",
                    self.port, self.reopens)
        return True

    def send(self, pose, t=None):
        """Send a target, surviving a port that has gone away.

        Returns True if the frame went out. A dropped frame is harmless on its
        own -- the host repeats the target continuously, and the firmware holds
        position if it hears nothing for 500 ms.
        """
        if self.ser is None and not self._reopen():
            return False
        try:
            self._write("P " + " ".join(f"{pose[j]:.1f}" for j in poses.JOINTS))
            now = time.time()
            self.sent_at = now
            if now - self._beat_at >= HEARTBEAT_S:
                self._beat_at = now
                self._write("?")
            self._check_link(now)
            self.healthy = True
            return True
        except Exception as exc:
            if self.healthy or self.last_error is None:
                log.error("serial write failed, will reconnect: %s", exc)
            self.healthy = False
            self.last_error = str(exc)
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None
            return False

    def home(self):
        self._write("H")

    def calibrate(self, channel, deg):
        """Drive one channel even if it is marked undriven (firmware `C`).

        This is how an unknown direction sign gets discovered: there is no other
        way to learn which way a joint goes than to move it a little and look.
        The firmware clamps to the joint's soft limits and only honours it for a
        few seconds.
        """
        self._write(f"C {int(channel)} {float(deg):.1f}")

    def set_speed_cap(self, deg_s):
        """Set the firmware's speed cap at runtime (firmware `V`)."""
        self._write(f"V {float(deg_s):.1f}")

    def hold(self):
        self._write("E")

    def resume(self):
        self._write("R")

    def estop(self):
        """The firmware's latched emergency stop. True once it answered "E ok"."""
        t = time.time()
        self.latched = True
        try:
            self._write("E")
        except Exception as exc:
            self.last_error = f"estop write failed: {exc}"
            return False
        return self._wait_ack("E", t)

    def clear_estop(self):
        """Clear the stop. Nothing moves until the next P. True once "R ok" came."""
        t = time.time()
        try:
            self._write("R")
        except Exception as exc:
            self.last_error = f"resume write failed: {exc}"
            return False
        if self._wait_ack("R", t):
            self.latched = False
            return True
        return False

    def read_state(self, attempts=4):
        """Ask the firmware where it is. Returns ({joint: deg}, version) or None.

        It reads several lines per attempt rather than one, because the boot
        banner and any stray output share this port: taking the first line that
        comes back would hand the caller a comment and call it a position.
        """
        if self._reader is not None and self._reader.is_alive():
            # The reader owns the port: ask, and wait for a newer status line.
            for _ in range(attempts):
                t = time.time()
                self._write("?")
                end = t + 1.0
                with self._acks:
                    while self.status_at < t and time.time() < end:
                        self._acks.wait(end - time.time())
                    if self.status_at >= t and self.status:
                        return dict(self.status["angles"]), self.status["version"]
            return None
        for _ in range(attempts):
            try:
                self.ser.reset_input_buffer()
            except Exception:
                pass
            self._write("?")
            for _ in range(6):
                raw = self.ser.readline()
                if not raw:
                    break
                st = parse_status(raw.decode("ascii", "replace"))
                if st is not None:
                    return dict(st["angles"]), st["version"]
            time.sleep(0.25)
        return None

    def close(self):
        self._was_opened = False           # ends the reader
        if self.ser is not None:
            self.ser.close()
            self.ser = None

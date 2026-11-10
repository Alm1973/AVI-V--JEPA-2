"""Milestone 2 (2026-11-09): acknowledgements, a latched firmware stop, and knowing
when the firmware stops answering. A fake port plays the v3 firmware's replies."""
import collections
import re
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from avi_bot.motion import backends as B          # noqa: E402
from avi_bot.motion import engine as engine_mod   # noqa: E402
from avi_bot.motion import poses                  # noqa: E402

FW = Path(__file__).resolve().parents[1] / "firmware" / "avi_servo_v2" / "avi_servo_v2.ino"


class FakeFirmware:
    """A serial port with the v3 firmware's E / R / ? behaviour. mute=True: a dead link."""

    def __init__(self, mute=False):
        self.mute = mute
        self.written = []
        self.out = collections.deque()
        self.estop = False
        self.cv = threading.Condition()

    def write(self, data):
        line = data.decode("ascii").strip()
        self.written.append(line)
        if self.mute:
            return len(data)
        with self.cv:
            if line == "E":
                self.estop = True
                self.out.append("E ok")
            elif line == "R":
                self.estop = False
                self.out.append("R ok")
            elif line == "?":
                self.out.append("S 90.0 80.0 90.0 90.0 v3 E%d W0" % int(self.estop))
            elif line == "H" and self.estop:
                self.out.append("! estop")
            self.cv.notify_all()
        return len(data)

    def readline(self):
        with self.cv:
            if not self.out:
                self.cv.wait(0.05)
            if self.out:
                return (self.out.popleft() + "\n").encode("ascii")
        return b""

    def close(self):
        pass


def backend(fw):
    be = B.SerialBackend("COM5", poses.load())
    be.ser, be._was_opened, be.status_at = fw, True, time.time()
    be._reader = threading.Thread(target=be._read_loop, daemon=True)
    be._reader.start()
    return be


POSE = {j: 90.0 for j in poses.JOINTS}


def until(pred, timeout=3.0):
    """Wait for the reader thread instead of guessing a sleep (the suite runs loaded)."""
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


class Status(unittest.TestCase):
    def test_v2_and_v3_lines(self):
        v2 = B.parse_status("S 90.0 80.5 90.0 91.0 v2")
        self.assertEqual(v2["version"], "v2")
        self.assertIsNone(v2["estop"])
        v3 = B.parse_status("S 90.0 80.5 90.0 91.0 v3 E1 W0")
        self.assertEqual((v3["estop"], v3["watchdog"]), (True, False))
        self.assertEqual(v3["angles"][poses.JOINTS[1]], 80.5)
        for junk in ("", "# avi_servo_v2 ready", "S 1 2 3", "E ok", "S a b c d v3"):
            self.assertIsNone(B.parse_status(junk), junk)


class Acks(unittest.TestCase):
    def tearDown(self):
        self.be._was_opened = False

    def test_estop_is_acknowledged(self):
        self.be = backend(FakeFirmware())
        self.assertTrue(self.be.estop())
        self.assertTrue(self.be.clear_estop())

    def test_a_silent_firmware_is_not_acknowledged(self):
        self.be = backend(FakeFirmware(mute=True))
        t = time.time()
        self.assertFalse(self.be.estop())
        self.assertLess(time.time() - t, B.ACK_WAIT_S + 0.3)   # bounded wait

    def test_a_refused_home_during_a_stop_is_counted(self):
        self.be = backend(FakeFirmware())
        self.be.estop()
        self.be.home()
        self.assertTrue(until(lambda: self.be.refused == 1))

    def test_read_state_goes_through_the_reader(self):
        self.be = backend(FakeFirmware())
        angles, version = self.be.read_state()
        self.assertEqual(version, "v3")


class Link(unittest.TestCase):
    def tearDown(self):
        self.be._was_opened = False

    def test_heartbeat_is_rate_limited(self):
        fw = FakeFirmware()
        self.be = backend(fw)
        for _ in range(20):
            self.be.send(POSE)
        self.assertEqual(fw.written.count("?"), 1)
        self.assertEqual(sum(1 for w in fw.written if w.startswith("P ")), 20)

    def test_link_is_ok_while_status_comes_back(self):
        self.be = backend(FakeFirmware())
        t = time.time()
        self.be.send(POSE)
        self.assertTrue(until(lambda: self.be.status_at >= t))
        ln = self.be.link()
        self.assertTrue(ln["ok"])
        self.assertFalse(ln["verified"])          # never a measured position
        self.assertEqual(ln["estop"], False)

    def test_silence_is_a_lost_link_reported_once_then_back(self):
        fw = FakeFirmware(mute=True)
        self.be = backend(fw)
        calls = []
        self.be.on_link = calls.append
        self.be.status_at = time.time() - B.LINK_LOST_S - 0.1
        self.be.send(POSE)
        self.be.send(POSE)
        self.assertEqual(calls, [False])
        self.assertFalse(self.be.link()["ok"])
        fw.mute = False
        self.be._beat_at = 0.0
        t = time.time()
        self.be.send(POSE)                        # heartbeat goes out, status returns
        self.assertTrue(until(lambda: self.be.status_at >= t))
        self.be.send(POSE)
        self.assertEqual(calls, [False, True])


class OneWriterAndReopen(unittest.TestCase):
    """Bench, 2026-11-09: his stop's E written while the 50 Hz loop wrote P broke a
    write ("Write timeout"), the port reopened, the Uno reset and forgot the stop."""

    def tearDown(self):
        self.be._was_opened = False

    def test_writes_never_overlap(self):
        fw = FakeFirmware()
        inside, overlaps = [0], []
        real = fw.write

        def slow_write(data):
            inside[0] += 1
            if inside[0] > 1:
                overlaps.append(data)
            time.sleep(0.001)
            try:
                return real(data)
            finally:
                inside[0] -= 1
        fw.write = slow_write
        self.be = backend(fw)
        stop = threading.Event()

        def stream():
            while not stop.is_set():
                self.be.send(POSE)
        t = threading.Thread(target=stream)
        t.start()
        for _ in range(20):
            self.be.estop()
            self.be.clear_estop()
        stop.set()
        t.join()
        self.assertEqual(overlaps, [])

    def test_a_reopened_port_latches_the_stop_again(self):
        fw = FakeFirmware()
        self.be = backend(fw)
        self.assertTrue(self.be.estop())
        fresh = FakeFirmware()                    # the Uno after its reset: no stop

        def reopen():
            self.be.ser, self.be.status_at = fresh, time.time()
            return self.be
        self.be.open = reopen
        self.be._next_retry = 0.0
        self.assertTrue(self.be._reopen())
        self.assertIn("E", fresh.written)
        self.assertTrue(fresh.estop)

    def test_a_cleared_stop_is_not_latched_again(self):
        self.be = backend(FakeFirmware())
        self.be.estop()
        self.be.clear_estop()
        fresh = FakeFirmware()
        self.be.open = lambda: (setattr(self.be, "ser", fresh) or self.be)
        self.be._next_retry = 0.0
        self.be._reopen()
        self.assertNotIn("E", fresh.written)


class EngineLatch(unittest.TestCase):
    class Be:
        def __init__(self, clear_ok=True):
            self.calls, self.clear_ok = [], clear_ok

        def send(self, pose, t=None):
            pass

        def estop(self):
            self.calls.append("E")
            return True

        def clear_estop(self):
            self.calls.append("R")
            return self.clear_ok

    def test_his_stop_latches_the_firmware_and_talking_clears_it_once(self):
        be = self.Be()
        e = engine_mod.MotionEngine(poses.load(), be)
        e.hold(300)
        self.assertTrue(e.estopped and e.estop_acked)
        e.release()
        e.release()
        self.assertEqual(be.calls, ["E", "R"])
        self.assertFalse(e.estopped)

    def test_an_unacknowledged_clear_keeps_the_latch(self):
        be = self.Be(clear_ok=False)
        e = engine_mod.MotionEngine(poses.load(), be)
        e.hold(300)
        e.release()
        self.assertTrue(e.estopped)

    def test_a_backend_without_a_stop_is_unchanged(self):
        e = engine_mod.MotionEngine(poses.load(), B.DryRunBackend())
        e.hold(300)
        self.assertFalse(e.estopped)
        self.assertIsNone(e.estop_acked)


class FirmwareSource(unittest.TestCase):
    """The sketch can't run here; these pin the stop's rules in its source."""
    src = FW.read_text(encoding="utf-8")

    def body(self, start, end):
        i = self.src.index(start)
        return self.src[i:self.src.index(end, i)]

    def test_p_is_ignored_while_stopped(self):
        self.assertIn("if (holding) return;", self.body("static void handleP", "haveTarget = true;"))

    def test_home_and_calibrate_cannot_clear_or_bypass_the_stop(self):
        h = self.body("case 'H':", "case 'C':")
        self.assertIn('if (holding) { Serial.println(F("! estop")); break; }', h)
        self.assertNotIn("holding = false", h)
        self.assertIn("if (holding)", self.body("case 'C':", "case 'V':"))

    def test_stop_drops_the_target_and_resume_needs_a_fresh_frame(self):
        e = self.body("case 'E':", "case 'R':")
        self.assertIn("target[j] = current[j]", e)
        self.assertIn('Serial.println(F("E ok"))', e)
        r = self.body("case 'R':", "case '?':")
        self.assertIn("haveTarget = false", r)
        self.assertIn('Serial.println(F("R ok"))', r)

    def test_status_reports_the_stop_and_the_watchdog(self):
        q = self.body("case '?':", "case 'M':")
        self.assertTrue(re.search(r'" v3 E"', q) and '" W"' in q)


if __name__ == "__main__":
    unittest.main()

"""Phase 4 (2026-11-11): a camera that stops is noticed and said, and its last frame
is never handed out as "now". All synthetic: byte strings stand in for frames."""
import time
import types
import unittest
from pathlib import Path

from avi_bot.perception import camera_health as ch
from tests.test_camera_stream import load_stream

ROOT = Path(__file__).resolve().parents[1]


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class Health(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.h = ch.CameraHealth(self.clock)

    def frames(self, n, every=0.1, start=0):
        for i in range(n):
            self.clock.t += every
            self.h.frame(b"frame-%d" % (start + i))

    def test_before_the_first_frame_it_is_starting_not_broken(self):
        self.clock.t += 5
        st = self.h.status()
        self.assertEqual(st["state"], ch.STARTING)
        self.assertFalse(st["ok"])
        self.assertIsNone(st["frame_age_s"])

    def test_a_start_that_never_gives_a_frame_is_a_fault(self):
        self.h.opened()
        self.clock.t += ch.STARTING_S + 1
        self.assertEqual(self.h.status()["state"], ch.STALLED)

    def test_frames_arriving_is_ok_with_an_age_and_a_rate(self):
        self.h.opened()
        self.frames(30)
        st = self.h.status()
        self.assertTrue(st["ok"])
        self.assertLess(st["frame_age_s"], 0.5)
        self.assertAlmostEqual(st["fps"], 10.0, delta=0.5)
        self.assertEqual(st["frame_at"], self.clock.t)

    def test_frames_stopping_is_stalled_and_says_for_how_long(self):
        self.h.opened()
        self.frames(10)
        self.clock.t += 42
        st = self.h.status()
        self.assertEqual(st["state"], ch.STALLED)
        self.assertEqual(st["frame_age_s"], 42.0)
        self.assertEqual(st["for_s"], 42.0)
        self.assertIn("42 s", ch.words(st))

    def test_reads_failing_on_an_open_camera_is_failing(self):
        self.h.opened()
        self.frames(10)
        for _ in range(40):
            self.clock.t += 0.2
            self.h.read_failed()
        st = self.h.status()
        self.assertEqual(st["state"], ch.FAILING)
        self.assertEqual(st["read_failures"], 40)

    def test_a_camera_that_cannot_be_opened_is_missing_with_the_reason(self):
        self.h.open_failed(RuntimeError("camera 0 failed to open"))
        st = self.h.status()
        self.assertEqual(st["state"], ch.MISSING)
        self.assertIn("failed to open", st["error"])
        self.assertIn("could not be opened", ch.words(st))

    def test_unplugged_while_running_goes_from_ok_to_missing(self):
        self.h.opened()
        self.frames(10)
        self.h.trouble(RuntimeError("no frames for 30 s"))
        self.h.closed()
        self.clock.t += 20
        self.h.open_failed(RuntimeError("camera 0 failed to open"))
        self.assertEqual(self.h.status()["state"], ch.MISSING)

    def test_it_recovers_and_forgets_the_error(self):
        self.h.open_failed("busy")
        self.clock.t += 20
        self.h.opened()
        self.frames(5)
        st = self.h.status()
        self.assertTrue(st["ok"])
        self.assertNotIn("error", st)
        self.assertEqual(st["opens"], 1)
        self.assertIsNone(ch.words(st))

    def test_the_very_same_bytes_again_is_not_a_new_picture(self):
        self.h.opened()
        self.frames(5)
        fresh_at = self.clock.t
        for _ in range(20):
            self.clock.t += 0.1
            at, fresh = self.h.frame(b"frame-4")          # the last one, handed back again
            self.assertFalse(fresh)
        self.assertEqual(self.h.status()["frame_at"], fresh_at)
        self.assertAlmostEqual(self.h.age(), 2.0)
        self.assertEqual(self.h.repeats, 20)

    def test_nothing_but_repeats_is_frozen_and_says_for_how_long(self):
        self.h.opened()
        self.frames(5)
        for _ in range(80):
            self.clock.t += 0.1
            self.h.frame(b"frame-4")
        st = self.h.status()
        self.assertEqual(st["state"], ch.FROZEN)
        self.assertFalse(st["ok"])
        self.assertAlmostEqual(st["for_s"], 8.0, delta=0.1)
        self.assertAlmostEqual(st["frame_age_s"], 8.0, delta=0.1)
        self.assertAlmostEqual(self.h.frozen_for(), 8.0, delta=0.1)
        self.assertIn("very same picture", ch.words(st))
        self.frames(2, start=900)                     # a new picture: it is live again
        self.assertTrue(self.h.status()["ok"])
        self.assertEqual(self.h.frozen_for(), 0.0)

    def test_one_repeat_among_new_frames_is_not_a_fault(self):
        self.h.opened()
        self.frames(5)
        self.clock.t += 0.1
        self.h.frame(b"frame-4")
        self.frames(5, start=10)
        self.assertTrue(self.h.status()["ok"])

    def test_a_dark_room_is_not_a_frozen_camera(self):
        self.h.opened()
        for _ in range(int(ch.FROZEN_S * 10) + 5):
            self.clock.t += 0.1
            at, fresh = self.h.frame(b"black", dark=True)
            self.assertTrue(fresh)
        self.assertTrue(self.h.status()["ok"])
        self.assertEqual(self.h.frozen_for(), 0.0)

    def test_a_reopened_camera_gets_a_whole_window_to_prove_itself(self):
        self.h.opened()
        self.frames(5)
        for _ in range(int(ch.FROZEN_S * 10) + 5):
            self.clock.t += 0.1
            self.h.frame(b"frame-4")
        self.assertGreaterEqual(self.h.frozen_for(), ch.FROZEN_S)
        self.h.closed()
        self.clock.t += 20
        self.h.opened()
        self.assertEqual(self.h.frozen_for(), 0.0)
        self.clock.t += 1
        self.h.frame(b"frame-4")                      # still the same picture
        self.assertAlmostEqual(self.h.frozen_for(), 1.0)
        self.assertFalse(self.h.status()["ok"])       # and still not a fresh look


class StaleFrames(unittest.TestCase):
    """The stored frame outlives the camera. Asking for "the current one" must not
    return it once it is old."""

    def setUp(self):
        self.cs = load_stream()
        self.clock = Clock()
        self.latest = self.cs.Latest(clock=self.clock)

    def test_a_frame_is_stamped_when_it_arrives(self):
        self.assertIsNone(self.latest.age())
        self.latest.put(b"a")
        self.assertEqual(self.latest.at, 1000.0)
        self.clock.t += 1.5
        self.assertEqual(self.latest.age(), 1.5)

    def test_a_fresh_frame_is_still_handed_out_at_once(self):
        self.latest.put(b"a")
        self.clock.t += 0.2
        want = ch.newer_than(self.latest, -1)
        self.assertEqual(want, -1)
        self.assertEqual(self.latest.get_after(want, timeout=0.1), (b"a", 1))

    def test_a_stale_frame_is_not_handed_out_as_now(self):
        self.latest.put(b"the room, minutes ago")
        self.clock.t += 120
        want = ch.newer_than(self.latest, -1)
        self.assertEqual(want, self.latest.seq)
        jpeg, _ = self.latest.get_after(want, timeout=0.05)
        self.assertIsNone(jpeg)

    def test_once_the_camera_is_back_the_new_frame_comes_through(self):
        self.latest.put(b"old")
        self.clock.t += 120
        want = ch.newer_than(self.latest, -1)
        self.latest.put(b"new")
        self.assertEqual(self.latest.get_after(want, timeout=0.1), (b"new", 2))

    def test_a_repeated_frame_is_dropped_not_handed_out_as_new(self):
        self.assertTrue(self.latest.put(b"a picture"))
        for _ in range(100):
            self.clock.t += 0.1
            self.assertFalse(self.latest.put(b"a picture"))
        self.assertEqual((self.latest.seq, self.latest.at), (1, 1000.0))
        self.assertAlmostEqual(self.latest.age(), 10.0)
        want = ch.newer_than(self.latest, -1)             # stale: only a newer one will do
        self.assertEqual(self.latest.get_after(want, timeout=0.05)[0], None)
        self.assertEqual(self.latest.get_after(1, timeout=0.05)[0], None)   # a waiting loop gets nothing
        self.assertTrue(self.latest.put(b"a new picture"))
        self.assertEqual(self.latest.get_after(want, timeout=0.1), (b"a new picture", 2))

    def test_asking_for_a_frame_after_a_given_one_is_unchanged(self):
        self.latest.put(b"a")
        self.clock.t += 120
        self.assertEqual(ch.newer_than(self.latest, 7), 7)

    def test_a_feed_with_no_clock_of_its_own_is_left_alone(self):
        self.assertEqual(ch.newer_than(types.SimpleNamespace(seq=3), -1), -1)


class GrabberReports(unittest.TestCase):
    def test_a_camera_that_will_not_open_is_reported_missing(self):
        cs = load_stream()
        latest = cs.Latest()

        def opener(index, dark_ok=False):
            latest.stop.set()
            raise RuntimeError("camera 0 failed to open")
        cs.open_camera, cs.REOPEN_S = opener, 0.0
        cs.grabber(latest, types.SimpleNamespace(camera=0), time.time() + 5)
        st = latest.health.status()
        self.assertEqual(st["state"], ch.MISSING)
        self.assertIn("failed to open", st["error"])

    def test_failed_reads_are_counted_and_the_give_up_reason_kept(self):
        cs = load_stream()
        latest = cs.Latest()

        class Cap:
            def release(self):
                latest.stop.set()
        cs.open_camera = lambda index, dark_ok=False: Cap()
        cs.read_fresh = lambda cap, drain=2: (False, None)
        cs.NO_FRAMES_S, cs.REOPEN_S = -1.0, 0.0
        cs.grabber(latest, types.SimpleNamespace(camera=0, fps=5, quality=80, width=0),
                   time.time() + 5)
        h = latest.health
        self.assertEqual(h.read_failures, 1)
        self.assertIn("no frames", h.error)
        self.assertFalse(h.open)

    def test_good_frames_reach_the_record(self):
        cs = load_stream()
        latest = cs.Latest()
        n = [0]

        class Frame:
            shape = (480, 640, 3)

            def __getitem__(self, key):
                return self

            def mean(self):
                return 90.0

        class Buf:
            def tobytes(self):
                return b"jpeg-%d" % n[0]

        def read(cap, drain=2):
            n[0] += 1
            if n[0] > 3:
                latest.stop.set()
            return True, Frame()
        cs.read_fresh = read
        cs.cv2.imencode = lambda ext, frame, params: (True, Buf())
        cs.grab_frames(None, latest, types.SimpleNamespace(fps=1000, quality=80, width=0),
                       time.time() + 5)
        self.assertEqual(latest.health.frames, 4)
        self.assertTrue(latest.health.status()["ok"])
        self.assertIsNotNone(latest.at)


class FrozenRecovery(unittest.TestCase):
    """Reads that "succeed" with the same picture never trip the no-frames rule, so
    the grabber has its own: close the camera and open it again."""

    class Frame:
        shape = (480, 640, 3)

        def __getitem__(self, key):
            return self

        def mean(self):
            return 90.0

    class Buf:
        def __init__(self, data):
            self.data = data

        def tobytes(self):
            return self.data

    def test_a_frozen_picture_makes_the_grabber_give_the_camera_up(self):
        cs = load_stream()
        clock = Clock()
        latest = cs.Latest(clock=clock)
        latest.health.opened()

        def read(cap, drain=2):
            clock.t += 1.0
            return True, self.Frame()
        cs.read_fresh = read
        cs.cv2.imencode = lambda ext, frame, params: (True, self.Buf(b"one picture"))
        with self.assertRaises(RuntimeError) as raised:
            cs.grab_frames(None, latest, types.SimpleNamespace(fps=1000, quality=80, width=0),
                           time.time() + 5)
        self.assertIn("frozen for", str(raised.exception))
        self.assertEqual(latest.seq, 1)                   # one picture was ever handed out
        self.assertGreaterEqual(clock.t - latest.at, ch.FROZEN_S)

    def test_the_grabber_reopens_it_and_says_why(self):
        cs = load_stream()
        latest = cs.Latest()
        opened = []

        class Cap:
            def release(self):
                pass

        def opener(index, dark_ok=False):
            opened.append(1)
            return Cap()

        def frames(cap, latest_, args, deadline):
            if len(opened) == 1:
                raise RuntimeError("the picture has been frozen for 30 s")
            latest_.stop.set()
        cs.open_camera, cs.grab_frames, cs.REOPEN_S = opener, frames, 0.0
        cs.grabber(latest, types.SimpleNamespace(camera=0), time.time() + 5)
        self.assertEqual(len(opened), 2)
        self.assertEqual(latest.health.opens, 2)
        self.assertIn("frozen", latest.health.error)

    def test_a_live_camera_is_never_reopened_for_it(self):
        cs = load_stream()
        clock = Clock()
        latest = cs.Latest(clock=clock)
        latest.health.opened()
        n = [0]

        def read(cap, drain=2):
            clock.t += 1.0
            n[0] += 1
            if n[0] > 3 * int(ch.FROZEN_S):
                latest.stop.set()
            return True, self.Frame()
        cs.read_fresh = read
        cs.cv2.imencode = lambda ext, frame, params: (True, self.Buf(b"picture %d" % n[0]))
        cs.grab_frames(None, latest, types.SimpleNamespace(fps=1000, quality=80, width=0),
                       time.time() + 5)
        self.assertEqual(latest.seq, n[0])
        self.assertTrue(latest.health.status()["ok"])


class Watching(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.h = ch.CameraHealth(self.clock)
        self.w = ch.Watch()
        self.h.opened()

    def run_for(self, seconds, frames=True, step=1.0):
        out = []
        end = self.clock.t + seconds
        while self.clock.t < end:
            self.clock.t += step
            if frames:
                self.h.frame(b"f%f" % self.clock.t)
            got = self.w.update(self.h.status(), self.clock.t)
            if got:
                out.append(got)
        return out

    def test_a_working_camera_says_nothing(self):
        self.assertEqual(self.run_for(120), [])

    def test_a_blink_is_not_a_loss(self):
        self.run_for(10)
        self.assertEqual(self.run_for(8, frames=False), [])
        self.assertEqual(self.run_for(30), [])

    def test_lost_is_said_once_and_back_once(self):
        self.run_for(10)
        lost = self.run_for(300, frames=False)
        self.assertEqual([k for k, _ in lost], ["camera_lost"])
        self.assertEqual(lost[0][1]["state"], ch.STALLED)
        self.assertIn("stopped giving new pictures", lost[0][1]["what"])
        back = self.run_for(60)
        self.assertEqual([k for k, _ in back], ["camera_back"])
        self.assertEqual(back[0][1]["was"], ch.STALLED)
        self.assertGreaterEqual(back[0][1]["blind_s"], 300)
        self.assertEqual(self.run_for(60), [])

    def test_a_slow_start_is_not_reported_as_a_loss(self):
        h, w = ch.CameraHealth(self.clock), ch.Watch()
        for _ in range(20):
            self.clock.t += 1
            self.assertIsNone(w.update(h.status(), self.clock.t))

    def test_a_frozen_picture_is_reported_lost_like_any_other(self):
        self.run_for(10)
        got = []
        for _ in range(25):
            self.clock.t += 1.0
            self.h.frame(b"the same")
            got.append(self.w.update(self.h.status(), self.clock.t))
        lost = [g for g in got if g]
        self.assertEqual([k for k, _ in lost], ["camera_lost"])
        self.assertEqual(lost[0][1]["state"], ch.FROZEN)

    def test_a_camera_missing_from_the_start_is_reported(self):
        h, w = ch.CameraHealth(self.clock), ch.Watch()
        h.open_failed("camera 0 failed to open")
        got = []
        for _ in range(30):
            self.clock.t += 1
            got += [w.update(h.status(), self.clock.t)]
        kinds = [g[0] for g in got if g]
        self.assertEqual(kinds, ["camera_lost"])
        self.assertIn("failed to open", [g for g in got if g][0][1]["error"])


class BodyWiring(unittest.TestCase):
    """server.py can't be imported here (cv2, torch), so its use of the record is
    checked in the source, like the page is."""

    def setUp(self):
        self.src = (ROOT / "avi_bot" / "dashboard" / "server.py").read_text()

    def test_the_one_frame_helper_passes_over_a_stale_frame(self):
        body = self.src.split("def _frame(latest, after=-1):")[1].split("\ndef ")[0]
        self.assertIn("camera_health_mod.newer_than(latest, after)", body)
        self.assertIn("latest.get_after(want", body)

    def test_the_mind_and_the_page_are_both_told(self):
        self.assertIn('"sight": self.sight(now),', self.src)       # the mind's state
        self.assertIn('"sight": arm.sight(),', self.src)           # the page's state
        self.assertIn('id="sight"', self.src)
        self.assertIn("target=arm.sight_loop", self.src)

    def test_a_look_with_no_new_picture_says_so(self):
        body = self.src.split("def body_look(self, question):")[1].split("\n    def ")[0]
        self.assertIn('"no new picture: "', body)


if __name__ == "__main__":
    unittest.main()
